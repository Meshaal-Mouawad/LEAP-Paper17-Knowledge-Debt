#!/usr/bin/env python3
"""P3 exact finite-plan scaffold. Research outputs require explicit --execute."""
from __future__ import annotations

import argparse
import copy
import csv
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import itertools
import json
from pathlib import Path
import sys


VERSION = "P3-scaffold-0.1"
ACTIONS = ("defer", "repair", "retire")
ORDER = {"defer": 0, "repair": 1, "retire": 2, "archived": 3}
METRICS = (
    "total_physical_effort", "owner_account", "avoided_reconstruction_effort",
    "shared_qualified_uses", "private_fallback_uses", "reconstruction_groups",
    "unmet_uses", "shared_maintenance_overdue_time", "open_shared_maintenance_scope_tasks_at_horizon",
)


def rat(value):
    if not isinstance(value, str):
        raise ValueError(f"Rational quantities must be JSON strings, got {value!r}")
    return Fraction(value)


def enc(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {str(k): enc(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [enc(v) for v in value]
    return value


def fail(condition, message):
    if not condition:
        raise ValueError(message)


def validate(config):
    """Validate schema and conservative resource bounds; never enumerate plans."""
    fail(config.get("schema_version") == "1.0", "Unsupported schema version")
    fail(config.get("quantity_status") == "synthetic_design_inputs", "Input status required")
    fail(config.get("information_regime") == "complete_announced_schedule", "Scope mismatch")
    fail(config.get("horizon_assumption") == "constructed_terminal_demand_zero_continuation_value", "Explicit terminal-demand horizon required")
    fail(isinstance(config.get("cases"), list) and config["cases"], "cases required")
    ids = set()
    validated = []
    for case in config["cases"]:
        cid = case["id"]
        fail(cid not in ids, f"Duplicate case {cid}")
        ids.add(cid)
        units = case["units"]
        fail(len(units) == len(set(units)) and units, f"{cid}: unique units required")
        fail(case["owner"] in units, f"{cid}: owner missing")
        fail(case["origin"] in ("human", "AI", "mixed"), f"{cid}: origin invalid")
        shares = case["F1_charge_shares"]
        fail(set(shares) == set(units), f"{cid}: shares must cover all units")
        fail(all(rat(x) >= 0 for x in shares.values()), f"{cid}: negative charge share")
        fail(sum(map(rat, shares.values())) == 1, f"{cid}: shares must sum to one")
        fail(set(case["charge_budgets"]) == set(units), f"{cid}: budget units differ")
        fail(set(case["physical_capacities"]) == set(units), f"{cid}: capacity units differ")
        reviewer = case["reviewer"]
        fail(reviewer["unit"] in units, f"{cid}: reviewer unit invalid")
        fail(bool(reviewer.get("competence_id")), f"{cid}: competent reviewer identifier required")
        fail(rat(reviewer["service_time"]) > 0, f"{cid}: review service time must be positive")
        last_end = None
        for slot in reviewer["calendar"]:
            fail(len(slot) == 2, f"{cid}: malformed calendar slot")
            a, b = map(rat, slot)
            fail(a < b, f"{cid}: empty reviewer slot")
            fail(last_end is None or a >= last_end, f"{cid}: overlapping/unsorted reviewer slots")
            last_end = b
        fail(set(case["routes"]) == {"Q0", "Q1"}, f"{cid}: Q0/Q1 required")
        for route in case["routes"].values():
            fail(rat(route["administrative_wait"]) >= 0, f"{cid}: negative waiting time")
            fail(rat(route["coordination_effort"]) >= 0, f"{cid}: negative coordination effort")
            fail(route["coordination_performer"] in units, f"{cid}: invalid coordinator")
        epochs = case["epochs"]
        fail(1 <= len(epochs) <= 8, f"{cid}: finite horizon must have 1–8 epochs")
        versions = set()
        last_end = None
        total_bound = Fraction(0)
        physical_bound = {u: Fraction(0) for u in units}
        for epoch in epochs:
            start, end = rat(epoch["start"]), rat(epoch["end"])
            fail(start < end, f"{cid}: invalid epoch interval")
            fail(last_end is None or start == last_end, f"{cid}: epochs must be contiguous")
            last_end = end
            version = epoch["source_version"]
            fail(version not in versions, f"{cid}: source version repeated")
            versions.add(version)
            fail(rat(epoch["repair_duration"]) >= 0, f"{cid}: negative repair time")
            fail(epoch.get("assessment_outcome") == "repair_required", f"{cid}: unsupported assessment mode")
            fail(set(epoch["active_costs"]) == {"monitoring", "assessment"}, f"{cid}: active cost components differ")
            fail(set(epoch["repair_costs"]) == {"mapping", "repair", "evidence_review"}, f"{cid}: repair cost components differ")
            for item in list(epoch["active_costs"].values()) + list(epoch["repair_costs"].values()) + [epoch["retirement_cost"]]:
                effort = rat(item["effort"])
                fail(effort >= 0, f"{cid}: negative effort")
                fail(item["performer"] in units, f"{cid}: unknown physical performer")
                total_bound += effort
                physical_bound[item["performer"]] += effort
            fail(epoch["repair_costs"]["evidence_review"]["performer"] == reviewer["unit"], f"{cid}: review performer differs from common reviewer")
            for route in case["routes"].values():
                # Sum both routes for a conservative bound; only one is charged in a plan.
                effort = rat(route["coordination_effort"])
                total_bound += effort
                physical_bound[route["coordination_performer"]] += effort
            groups = epoch["reconstruction_groups"]
            gids = set()
            for group in groups:
                key = (group["unit"], group["context_group"])
                fail(key not in gids, f"{cid}: duplicate reconstruction group {key}")
                gids.add(key)
                fail(group["unit"] in units, f"{cid}: group unit missing")
                fail(isinstance(group["shared_support"], bool), f"{cid}: shared_support must be Boolean")
                fail(group["fallback_support"] is True, f"{cid}: complete supported fallback required")
                fail(bool(group["evidence_requirement"]), f"{cid}: evidence requirement required")
                effort = rat(group["reconstruction_effort"])
                fail(effort >= 0, f"{cid}: negative reconstruction cost")
                total_bound += effort
                physical_bound[group["unit"]] += effort
            demand_ids = set()
            for demand in epoch["demands"]:
                fail(demand["id"] not in demand_ids, f"{cid}: duplicate demand id")
                demand_ids.add(demand["id"])
                fail((demand["unit"], demand["context_group"]) in gids, f"{cid}: demand lacks group")
                fail(start <= rat(demand["deadline"]) < end, f"{cid}: demand outside version window")
        # This scope intentionally has nonbinding resources. Checking a generous bound
        # prevents silently interpreting chargeback as an increase in total capacity.
        fail(rat(case["total_resource_envelope"]) >= total_bound, f"{cid}: resource envelope not guaranteed sufficient")
        for unit in units:
            fail(rat(case["charge_budgets"][unit]) >= total_bound, f"{cid}: budget not guaranteed nonbinding for {unit}")
            fail(rat(case["physical_capacities"][unit]) >= physical_bound[unit], f"{cid}: physical capacity not guaranteed sufficient for {unit}")
        validated.append({"case": cid, "epochs": len(epochs), "units": len(units), "resource_upper_bound": str(total_bound)})
    for pair in config.get("origin_invariance_pairs", []):
        fail(len(pair) == 2 and set(pair) <= ids, "Invalid origin invariance pair")
        cases = {c["id"]: c for c in config["cases"]}
        a, b = [copy.deepcopy(cases[x]) for x in pair]
        for item in (a, b):
            item.pop("id"); item.pop("origin")
        fail(a == b, "Origin pair changes fields beyond id and origin")
    for pair in config.get("diagnostic_pairs", []):
        cases = {c["id"]: c for c in config["cases"]}
        fail(pair["reference"] in cases and pair["variant"] in cases, "Unknown diagnostic case")
        a, b = [copy.deepcopy(cases[pair[k]]) for k in ("reference", "variant")]
        path = pair["only_changed_path"].split(".")
        fail(path in (["routes", "Q1", "coordination_effort"], ["routes", "Q1", "administrative_wait"]), "Invalid diagnostic path")
        for item in (a, b):
            item.pop("id")
            item[path[0]][path[1]].pop(path[2])
        fail(a == b, "Diagnostic pair changes undeclared inputs")
    return validated


def review_timing(case, epoch, route_id):
    technical_end = rat(epoch["start"]) + rat(epoch["repair_duration"])
    ready = technical_end + rat(case["routes"][route_id]["administrative_wait"])
    duration = rat(case["reviewer"]["service_time"])
    for raw_start, raw_end in case["reviewer"]["calendar"]:
        start = max(ready, rat(raw_start))
        end = start + duration
        if end <= rat(raw_end) and end < rat(epoch["end"]):
            return technical_end, start, end
    return None


def plans(case, route_id, index=0, retired=False, prefix=()):
    if index == len(case["epochs"]):
        yield prefix
        return
    if retired:
        yield from plans(case, route_id, index + 1, True, prefix + ("archived",))
        return
    for action in ACTIONS:
        if action == "repair" and review_timing(case, case["epochs"][index], route_id) is None:
            continue
        yield from plans(case, route_id, index + 1, action == "retire", prefix + (action,))


def evaluate(case, actions, factor, route_id):
    units, owner = case["units"], case["owner"]
    shares = {u: (Fraction(int(u == owner)) if factor == "F0" else rat(case["F1_charge_shares"][u])) for u in units}
    shared_charges = {u: Fraction(0) for u in units}
    private_costs = {u: Fraction(0) for u in units}
    physical_work = {u: Fraction(0) for u in units}
    categories = {}
    events = []
    metrics = {name: Fraction(0) for name in METRICS}
    retired = False
    potential_reconstruction = Fraction(0)
    previous_version = None
    epoch_summaries = []

    def event(time, event_type, **details):
        events.append({"time": time, "event": event_type, **details})

    def shared_cost(time, component, effort, performer, version):
        effort = Fraction(effort)
        charges = {u: shares[u] * effort for u in units}
        assert sum(charges.values()) == effort
        for u in units:
            shared_charges[u] += charges[u]
        physical_work[performer] += effort
        categories[component] = categories.get(component, Fraction(0)) + effort
        event(time, "shared_effort", source_version=version, component=component,
              physical_effort=effort, performer=performer, budget_charges=charges,
              shared_or_private="shared")

    for epoch_index, (epoch, action) in enumerate(zip(case["epochs"], actions)):
        start, end = rat(epoch["start"]), rat(epoch["end"])
        version = epoch["source_version"]
        event(start, "source_boundary", source_version=version, previous_source_version=previous_version,
              support_status="requires_reassessment" if not retired else "archived",
              authorization_status="none_for_new_version", pending_status="cleared",
              provenance_status="preserved", lifecycle="retired" if retired else "suspended")
        previous_version = version
        completion = None
        if not retired:
            for component, item in epoch["active_costs"].items():
                shared_cost(start, component, rat(item["effort"]), item["performer"], version)
            event(start, "assessment_conclusion", source_version=version, conclusion="repair_required")
            event(start, "lifecycle_choice", source_version=version, action=action, commissioner=owner)
        if action == "repair":
            timing = review_timing(case, epoch, route_id)
            assert timing is not None
            technical_end, review_start, completion = timing
            for component, item in epoch["repair_costs"].items():
                when = review_start if component == "evidence_review" else start
                shared_cost(when, component, rat(item["effort"]), item["performer"], version)
            route = case["routes"][route_id]
            shared_cost(start, "coordination", rat(route["coordination_effort"]), route["coordination_performer"], version)
            event(technical_end, "repair_completed", source_version=version,
                  lifecycle="updated_awaiting_review", authorization_status="pending")
            event(review_start, "substantive_review_started", source_version=version,
                  reviewer=case["reviewer"]["competence_id"], service_time=rat(case["reviewer"]["service_time"]))
            for group in epoch["reconstruction_groups"]:
                event(completion, "scoped_review_conclusion", source_version=version,
                      unit=group["unit"], context_group=group["context_group"],
                      evidence_requirement=group["evidence_requirement"],
                      support_status="supported" if group["shared_support"] else "unsupported",
                      authorization_status="authorized" if group["shared_support"] else "withheld",
                      lifecycle="active" if group["shared_support"] else "suspended",
                      availability="qualified_shared" if group["shared_support"] else "suspended")
        elif action == "retire":
            item = epoch["retirement_cost"]
            shared_cost(start, "retirement_notification", rat(item["effort"]), item["performer"], version)
            retired = True
            event(start, "retirement", source_version=version, provenance_status="archived_preserved",
                  shared_obligation="locally_closed", consumer_demand="retained")
        elif action == "archived":
            assert retired
        else:
            assert action == "defer"

        groups = {(g["unit"], g["context_group"]): g for g in epoch["reconstruction_groups"]}
        used_groups = {}
        cached = set()
        open_obligations = 0
        epoch_reconstructed = 0
        for demand in sorted(epoch["demands"], key=lambda d: (rat(d["deadline"]), d["id"])):
            key = (demand["unit"], demand["context_group"])
            group = groups[key]
            deadline = rat(demand["deadline"])
            cache_key = (key[0], key[1], version)
            if key not in used_groups:
                used_groups[key] = deadline
                potential_reconstruction += rat(group["reconstruction_effort"])
                qualified = completion is not None and group["shared_support"]
                if not retired:
                    if not qualified:
                        open_obligations += 1
                    late_until = completion if qualified else end
                    metrics["shared_maintenance_overdue_time"] += max(Fraction(0), late_until - deadline)
            can_share = completion is not None and completion <= deadline and group["shared_support"]
            if cache_key not in cached and can_share:
                metrics["shared_qualified_uses"] += 1
                event(deadline, "demand_fulfilled", demand_id=demand["id"], source_version=version,
                      unit=key[0], context_group=key[1], path="qualified_shared",
                      support_status="supported", authorization_status="authorized")
            else:
                first = cache_key not in cached
                if first:
                    cost = rat(group["reconstruction_effort"])
                    private_costs[key[0]] += cost
                    physical_work[key[0]] += cost
                    categories["private_reconstruction"] = categories.get("private_reconstruction", Fraction(0)) + cost
                    cached.add(cache_key)
                    epoch_reconstructed += 1
                    metrics["reconstruction_groups"] += 1
                    event(deadline, "private_reconstruction", source_version=version, unit=key[0],
                          context_group=key[1], physical_effort=cost, performer=key[0], payer=key[0],
                          budget_charges={u: cost if u == key[0] else Fraction(0) for u in units},
                          shared_or_private="private", support_status="supported", cache_key=list(cache_key))
                metrics["private_fallback_uses"] += 1
                event(deadline, "demand_fulfilled", demand_id=demand["id"], source_version=version,
                      unit=key[0], context_group=key[1], path="new_private_fallback" if first else "cached_private_fallback",
                      support_status="supported", authorization_status="fallback_scope_satisfied")
        # One reconstruction per group/version, including later uses after shared repair.
        assert epoch_reconstructed <= len(used_groups)
        metrics["open_shared_maintenance_scope_tasks_at_horizon"] = Fraction(open_obligations)
        scope_states = []
        residual_tasks = []
        for key, group in groups.items():
            qualified = completion is not None and group["shared_support"] and not retired
            lifecycle = "retired" if retired else "active" if qualified else "suspended"
            scope_states.append({"unit": key[0], "context_group": key[1], "source_version": version,
                "lifecycle": lifecycle,
                "availability": "qualified_shared" if qualified else lifecycle,
                "support_status": "archived" if retired else "supported" if qualified else "unsupported" if completion is not None else "requires_repair",
                "authorization_status": "authorized" if qualified else "none",
                "provenance_status": "archived_preserved" if retired else "version_history_preserved",
                "private_fallback_cached": (key[0], key[1], version) in cached})
            if not retired and not qualified and key in used_groups:
                residual_tasks.append({"unit": key[0], "context_group": key[1], "source_version": version,
                    "task": "restore_shared_scope_support_and_authorization", "due_time": used_groups[key],
                    "consumer_use_status": "fulfilled_by_supported_private_fallback"})
        assert len(residual_tasks) == open_obligations
        active_scope_count = sum(s["lifecycle"] == "active" for s in scope_states)
        record_lifecycle = "retired" if retired else "active" if active_scope_count == len(scope_states) else "partially_active" if active_scope_count else "suspended"
        epoch_summaries.append({"source_version": version, "action": action,
            "qualified_completion": completion, "shared_record_retired": retired,
            "record_lifecycle": record_lifecycle, "scope_states": scope_states,
            "residual_shared_maintenance_scope_tasks": residual_tasks,
            "open_shared_maintenance_scope_tasks": open_obligations, "private_groups_created": epoch_reconstructed})

    terminal_state = {"time": rat(case["epochs"][-1]["end"]),
        "state_convention": "end_of_final_epoch_before_any_subsequent_source_event",
        "source_version": previous_version, "record_lifecycle": record_lifecycle,
        "provenance_status": "archived_preserved" if retired else "version_history_preserved",
        "scope_states": scope_states, "residual_shared_maintenance_scope_tasks": residual_tasks,
        "unmet_consumer_uses": metrics["unmet_uses"]}

    accounts = {u: shared_charges[u] + private_costs[u] for u in units}
    total = sum(physical_work.values())
    assert sum(accounts.values()) == total
    assert sum(categories.values()) == total
    assert all(accounts[u] <= rat(case["charge_budgets"][u]) for u in units)
    assert all(physical_work[u] <= rat(case["physical_capacities"][u]) for u in units)
    assert total <= rat(case["total_resource_envelope"])
    demands = sum(len(e["demands"]) for e in case["epochs"])
    assert metrics["shared_qualified_uses"] + metrics["private_fallback_uses"] == demands
    metrics["total_physical_effort"] = total
    metrics["owner_account"] = accounts[owner]
    metrics["avoided_reconstruction_effort"] = potential_reconstruction - sum(private_costs.values())
    # Stable sort preserves event creation order at equal timestamps. Completion
    # events are emitted before deadline events, so completion at deadline qualifies.
    events.sort(key=lambda e: e["time"])
    for event_index, item in enumerate(events, start=1):
        item["event_id"] = f"event_{event_index:05d}"
    return {"plan_id": "|".join(actions), "actions": list(actions), "metrics": metrics,
            "accounts": accounts, "shared_charges": shared_charges, "private_costs": private_costs,
            "physical_work_by_performer": physical_work, "effort_by_category": categories,
            "epoch_summaries": epoch_summaries, "terminal_state": terminal_state, "events": events}


def select(all_plans, objective):
    minimum = min(p["metrics"][objective] for p in all_plans)
    optima = [p for p in all_plans if p["metrics"][objective] == minimum]
    optima.sort(key=lambda p: tuple(ORDER[a] for a in p["actions"]))
    return {"objective": objective, "minimum": minimum,
            "representative_plan_id": optima[0]["plan_id"],
            "representative_metrics": optima[0]["metrics"],
            "optimal_plan_ids": [p["plan_id"] for p in optima],
            "optimal_metric_ranges": {m: {"min": min(p["metrics"][m] for p in optima),
                                           "max": max(p["metrics"][m] for p in optima)} for m in METRICS}}


def execute_case(case):
    cells = {}
    for factor, route in itertools.product(("F0", "F1"), ("Q0", "Q1")):
        all_plans = [evaluate(case, plan, factor, route) for plan in plans(case, route)]
        local = select(all_plans, "owner_account")
        pooled = select(all_plans, "total_physical_effort")
        cells[factor + route] = {"charge_factor": factor, "route": route,
            "local": local, "same_route_pooled_reference": pooled, "plans": all_plans,
            "representative_effort_gap_to_pooled": local["representative_metrics"]["total_physical_effort"] - pooled["minimum"]}
    contrasts = {}
    signs = {"F1Q1": 1, "F1Q0": -1, "F0Q1": -1, "F0Q0": 1}
    for metric in METRICS:
        representative = sum(Fraction(sign) * cells[cell]["local"]["representative_metrics"][metric] for cell, sign in signs.items())
        lower = sum(Fraction(sign) * cells[cell]["local"]["optimal_metric_ranges"][metric]["min" if sign > 0 else "max"] for cell, sign in signs.items())
        upper = sum(Fraction(sign) * cells[cell]["local"]["optimal_metric_ranges"][metric]["max" if sign > 0 else "min"] for cell, sign in signs.items())
        direction = "positive" if lower > 0 else "negative" if upper < 0 else "zero" if lower == upper == 0 else "tie_sensitive"
        contrasts[metric] = {"representative": representative, "all_optima_lower": lower,
                             "all_optima_upper": upper, "direction": direction}
    return {"case_id": case["id"], "origin": case["origin"], "cells": cells,
            "interaction_definition": "F1Q1 - F1Q0 - F0Q1 + F0Q0", "interactions": contrasts}


def write_outputs(config, digest, output, argv):
    # Atomic directory creation protects previous evidence. No --force option.
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"scaffold_version": VERSION, "config_sha256": digest,
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "python_version": sys.version,
                "execution_timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "quantity_status": config["quantity_status"], "information_regime": config["information_regime"],
                "horizon_assumption": config["horizon_assumption"], "command_arguments": argv, "status": "execution_started"}
    (output / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    results = [execute_case(case) for case in config["cases"]]
    (output / "results.json").write_text(json.dumps(enc(results), indent=2) + "\n")
    with (output / "cell_results.csv").open("w", newline="") as f:
        fields = ["case_id", "cell", "plan_id", "optimal_plan_count", "pooled_minimum_effort", "effort_gap_to_pooled"] + list(METRICS)
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for case in results:
            for key, cell in case["cells"].items():
                local = cell["local"]
                writer.writerow(enc({"case_id": case["case_id"], "cell": key,
                    "plan_id": local["representative_plan_id"], "optimal_plan_count": len(local["optimal_plan_ids"]),
                    "pooled_minimum_effort": cell["same_route_pooled_reference"]["minimum"],
                    "effort_gap_to_pooled": cell["representative_effort_gap_to_pooled"], **local["representative_metrics"]}))
    with (output / "interaction_contrasts.csv").open("w", newline="") as f:
        fields = ["case_id", "metric", "representative", "all_optima_lower", "all_optima_upper", "direction"]
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for case in results:
            for metric, values in case["interactions"].items():
                writer.writerow(enc({"case_id": case["case_id"], "metric": metric, **values}))
    with (output / "plan_event_ledger.csv").open("w", newline="") as f:
        fields = ["case_id", "cell", "plan_id", "event_index", "event_id", "time", "event", "details_json"]
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for case in results:
            for key, cell in case["cells"].items():
                for plan in cell["plans"]:
                    for i, event in enumerate(plan["events"]):
                        detail = {k: v for k, v in event.items() if k not in ("event_id", "time", "event")}
                        writer.writerow({"case_id": case["case_id"], "cell": key, "plan_id": plan["plan_id"],
                            "event_index": i, "event_id": event["event_id"], "time": str(event["time"]), "event": event["event"],
                            "details_json": json.dumps(enc(detail), sort_keys=True)})
    manifest["status"] = "execution_complete"
    manifest["case_count"] = len(results)
    manifest["outputs"] = ["results.json", "cell_results.csv", "interaction_contrasts.csv", "plan_event_ledger.csv"]
    (output / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("scenarios.json"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--validate-only", action="store_true", help="Default: schema/resource-bound checks only")
    mode.add_argument("--execute", action="store_true", help="Explicitly execute finite research scenarios")
    parser.add_argument("--output", type=Path, help="New output directory; required with --execute")
    args = parser.parse_args(argv)
    raw = args.config.read_bytes()
    config = json.loads(raw)
    checked = validate(config)
    digest = hashlib.sha256(raw).hexdigest()
    if not args.execute:
        print(json.dumps({"status": "schema_valid", "mode": "validate_only", "config_sha256": digest,
                          "case_count": len(checked), "cases": checked, "research_outcomes_executed": False}, indent=2))
        return 0
    if args.output is None:
        parser.error("--execute requires --output pointing to a new directory")
    if args.output.exists():
        parser.error("Output directory already exists; choose a new directory to preserve prior evidence")
    write_outputs(config, digest, args.output, list(sys.argv[1:] if argv is None else argv))
    print(json.dumps({"status": "execution_complete", "output": str(args.output.resolve()), "config_sha256": digest}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, TypeError) as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        raise SystemExit(2)
