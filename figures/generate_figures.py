"""Redraw the three manuscript figures directly from the frozen replication archive."""

import argparse
import csv
from fractions import Fraction as F
import hashlib
import json
import os
from pathlib import Path

# Matplotlib's PS backend uses SOURCE_DATE_EPOCH for its DSC creation date.
os.environ["SOURCE_DATE_EPOCH"] = "0"
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, ft2font
from matplotlib.patches import Rectangle
from matplotlib.lines import Line2D


INPUTS = {
    "analysis/scenarios.json": "bbb19692c84761eaa350d91f5c2eb63405eccfa55ab5a97a7b656a4df2e02909",
    "results/P4_run01/results.json": "3e55d33b9f1c9e11cb4c77f657b6f30d05b0ad9bdc878895aecb6b682c7d6e39",
    "analysis/P4_horizon_sensitivity_config.json": "6519a677224ea5d8b4de4597bfc132d2c6181d6e54fbe45a26f0858b181f3444",
    "results/P4_horizon_run01/results.json": "054265bd8d3c25fdca51e02f87d11f2339a97d554e6bfd5658d2d98524305188",
}

# These are content measures, in PostScript points. The document uses a full
# manuscript text column (approximately 160 mm).
WIDTH = 455.0
INK = "#192b35"
MUTED = "#425761"
LINE = "#9dacb1"
GRID = "#cbd4d8"
REPAIR = "#155c72"
RETIRE = "#8a441c"
ALIGN = "#e2eff1"
DIVERGE = "#f4e5d9"
TIE = "#f4f6f6"
PHASES = (
    ("Repair", REPAIR, REPAIR, None),
    ("Wait", "#ffffff", "#667783", "////"),
    ("Review", "#bd784a", "#79431f", None),
    ("Qualified for reuse", "#dcebed", "#718d94", None),
)

plt.rcParams.update({
    "font.family": "Liberation Sans", "font.size": 9.5,
    "text.color": INK, "pdf.fonttype": 42, "ps.fonttype": 42,
    "svg.fonttype": "none", "svg.hashsalt": "figure-edition-2",
    "figure.facecolor": "white", "savefig.facecolor": "white",
    "hatch.linewidth": .48, "lines.solid_capstyle": "butt",
    "lines.dash_capstyle": "butt", "path.simplify": False,
})


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_archive(root, results_root):
    # Named distributions can ship frozen results. Code-only distributions
    # can regenerate them locally with the same authenticated content hashes.
    rerun = {
        "results/P4_run01/results.json": "base/results.json",
        "results/P4_horizon_run01/results.json": "horizon/results.json",
    }
    if results_root is None and not (root / "results/P4_run01/results.json").exists():
        results_root = root / "rerun"
    data = []
    for relative, expected in INPUTS.items():
        path = (results_root / rerun[relative]) if results_root is not None and relative in rerun else root / relative
        if digest(path) != expected:
            raise ValueError(f"Frozen input changed: {relative}")
        data.append(json.loads(path.read_text(encoding="utf-8")))
    return data


def only(records, predicate):
    matches = [record for record in records if predicate(record)]
    if len(matches) != 1:
        raise ValueError(f"Expected one matching record; found {len(matches)}")
    return matches[0]


def timeline_rows(cfg, results):
    case = only(cfg["cases"], lambda c: c["id"] == "deadline_early_owner")
    result = only(results, lambda c: c["case_id"] == case["id"])
    (epoch,) = case["epochs"]
    deadlines = {d["unit"]: F(d["deadline"]) for d in epoch["demands"]}
    groups = {g["unit"]: g for g in epoch["reconstruction_groups"]}
    owner = case["owner"]
    assert owner == "A" and set(groups) == set(deadlines) == {"A", "B", "C"}
    assert deadlines["B"] == deadlines["C"]
    rows = []
    for route in ("Q0", "Q1"):
        plan = only(result["cells"]["F1" + route]["plans"], lambda p: p["plan_id"] == "repair")
        start, end = F(epoch["start"]), F(epoch["end"])
        ready = start + F(epoch["repair_duration"])
        review = ready + F(case["routes"][route]["administrative_wait"])
        approved = review + F(case["reviewer"]["service_time"])
        benefits = {
            unit: F(g["reconstruction_effort"]) * int(g["shared_support"] and approved <= deadlines[unit] < end)
            for unit, g in groups.items()
        }
        assert any(F(a) <= review and approved <= F(b) for a, b in case["reviewer"]["calendar"])
        for event_name, expected in (("repair_completed", ready), ("substantive_review_started", review)):
            event = only(plan["events"], lambda e: e["event"] == event_name)
            assert F(event["time"]) == expected
        approved_records = [e for e in plan["events"] if e["event"] == "scoped_review_conclusion"]
        assert {e["unit"] for e in approved_records} == set(groups)
        assert all(F(e["time"]) == approved and e["authorization_status"] == "authorized" for e in approved_records)
        assert F(plan["epoch_summaries"][0]["qualified_completion"]) == approved
        for unit in groups:
            use = only(plan["events"], lambda e: e["event"] == "demand_fulfilled" and e["unit"] == unit)
            assert F(use["time"]) == deadlines[unit]
            assert (use["path"] == "qualified_shared") == bool(benefits[unit])
        assert sum(benefits.values()) == F(plan["metrics"]["avoided_reconstruction_effort"])
        assert sum(bool(v) for v in benefits.values()) == F(plan["metrics"]["shared_qualified_uses"])
        rows.append(dict(
            route=route, source_start=str(start), repair_ready=str(ready),
            review_start=str(review), approved=str(approved), version_end=str(end),
            owner_deadline=str(deadlines[owner]), other_deadline=str(deadlines["B"]),
            owner_saving=str(benefits[owner]), B_saving=str(benefits["B"]),
            C_saving=str(benefits["C"]), combined_saving=str(sum(benefits.values())),
        ))
    return rows


def horizon_rows(cfg, results):
    rows = []
    for case in cfg["cases"]:
        n = len(case["epochs"])
        result = only(results, lambda c: c["case_id"] == case["id"])["cells"]["F1Q1"]
        plans = {p["plan_id"]: p["metrics"] for p in result["plans"]}
        repair_id = "|".join(["repair"] * n)
        retire_id = "|".join(["retire"] + ["archived"] * (n - 1))
        repair, retire = plans[repair_id], plans[retire_id]
        # Recompute both complete argmin sets over every plan, including ties.
        optimum_sets = {}
        for metric, objective in (("owner_account", "local"), ("total_physical_effort", "same_route_pooled_reference")):
            minimum = min(F(p[metric]) for p in plans.values())
            ids = {i for i, p in plans.items() if F(p[metric]) == minimum}
            assert ids == set(result[objective]["optimal_plan_ids"])
            assert minimum == F(result[objective]["minimum"])
            optimum_sets[metric] = ids
        owner_opt = optimum_sets["owner_account"]
        assert owner_opt == ({repair_id, retire_id} if n == 3 else {retire_id})
        assert optimum_sets["total_physical_effort"] == {repair_id}
        rows.append(dict(
            windows=n, repair_owner_account=repair["owner_account"],
            retire_owner_account=retire["owner_account"],
            repair_total_work=repair["total_physical_effort"],
            retire_total_work=retire["total_physical_effort"],
            owner_optimal_repair=repair_id in owner_opt, owner_optimal_retirement=retire_id in owner_opt,
            pooled_minimum=result["same_route_pooled_reference"]["minimum"],
        ))
    rows.sort(key=lambda row: row["windows"])
    assert [row["windows"] for row in rows] == [3, 4, 5, 6]
    return rows


def sign_rows():
    # Each entry has categorical sign only. Zero is a single exact equality.
    signs = {-1: "negative", 0: "zero", 1: "positive"}
    actions = {-1: "repair", 0: "tie", 1: "deferral"}
    outcomes = {
        (1, -1): "Under-maintenance", (1, 0): "Owner alone prefers deferral",
        (1, 1): "Aligned deferral", (0, -1): "Organization alone prefers repair",
        (0, 0): "Both tie", (0, 1): "Organization alone prefers deferral",
        (-1, -1): "Aligned repair", (-1, 0): "Owner alone prefers repair",
        (-1, 1): "Over-maintenance",
    }
    return [dict(owner_sign=signs[o], organization_sign=signs[e],
                 owner_preference=actions[o], organization_preference=actions[e],
                 outcome=outcomes[o, e]) for o in (1, 0, -1) for e in (-1, 0, 1)]


def write_csv(path, records):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def canvas(height):
    fig = plt.figure(figsize=(WIDTH / 72, height / 72))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set(xlim=(0, WIDTH), ylim=(height, 0))
    ax.axis("off")
    return fig, ax


def label(ax, x, y, s, size=9.5, *, weight="normal", color=INK, ha="left", gid=None):
    artist = ax.text(x, y, s, ha=ha, va="center", fontsize=size, fontweight=weight,
                     color=color, linespacing=1.13, clip_on=False, zorder=6)
    if gid:
        artist.set_gid(gid)
    return artist


def line(ax, x1, y1, x2, y2, color=LINE, width=.65, dashes=None, zorder=2):
    stroke = Line2D([x1, x2], [y1, y2], color=color, linewidth=width, zorder=zorder)
    if dashes is not None:
        stroke.set_dashes(dashes)
    ax.add_line(stroke)


def box(ax, x, y, w, h, fill, edge="none", width=.5, hatch=None):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fill, edgecolor=edge,
                           linewidth=width, hatch=hatch, zorder=1))


def dot(ax, x, y, marker, color, fill, size=6):
    ax.plot(x, y, marker=marker, markeredgecolor=color, markerfacecolor=fill,
            markeredgewidth=1.25, linestyle="none", markersize=size, zorder=5)


def panel(ax, x, y, letter, heading):
    label(ax, x, y, letter, 11, weight="bold", color=REPAIR)
    label(ax, x + 15, y, heading, 11, weight="bold")


def draw_timeline(rows):
    fig, ax = canvas(190)
    x0, x1 = 76, 324
    upper = F(rows[0]["version_end"])
    at = lambda value: x0 + (x1 - x0) * float(F(value) / upper)
    panel(ax, 4, 9, "A", "Candidate repair schedule")
    panel(ax, 337, 9, "B", "Avoided work")
    line(ax, 4, 20, 324, 20)
    line(ax, 337, 20, 451, 20)
    owner_due, other_due = rows[0]["owner_deadline"], rows[0]["other_deadline"]
    for deadline, name in ((owner_due, "Owner"), (other_due, "Other two units")):
        x = at(deadline)
        label(ax, x, 33, name, 9, weight="bold", ha="center")
        label(ax, x, 45, f"due at {deadline}", 8.8, color=MUTED, ha="center")
    label(ax, 366, 39, "Owner", 9.8, weight="bold", ha="center")
    label(ax, 425, 39, "All units", 9.8, weight="bold", ha="center")
    for row, name, y in zip(rows, ("Standing", "Coordinated"), (64, 107)):
        label(ax, 4, y - 4.5, name, 10, weight="bold")
        label(ax, 4, y + 8, row["route"], 9, color=MUTED)
        stops = [row[key] for key in ("source_start", "repair_ready", "review_start", "approved", "version_end")]
        for start, end, (_, fill, edge, hatch) in zip(stops, stops[1:], PHASES):
            if F(start) < F(end):
                box(ax, at(start), y - 6, at(end) - at(start), 12, fill, edge, .6, hatch)
        for deadline in (owner_due, other_due):
            x = at(deadline)
            line(ax, x, y - 13, x, y + 9, INK, .85, (2, 1.9), zorder=4)
        approved = at(row["approved"])
        line(ax, approved, y - 7.5, approved, y + 9.5, INK, 1.8, zorder=4)
        label(ax, approved, y + 17.5, f"Approved at {row['approved']}", 8.8, weight="bold", ha="center")
        label(ax, 366, y, row["owner_saving"], 13, weight="bold", ha="center")
        label(ax, 425, y, row["combined_saving"], 13, weight="bold", ha="center")
    line(ax, 337, 85, 451, 85, GRID)
    line(ax, x0, 137, x1, 137, MUTED)
    for t in range(0, int(upper) + 1, 2):
        x = at(t)
        line(ax, x, 137, x, 140, MUTED)
        label(ax, x, 147, str(t), 8.6, color=MUTED, ha="center")
    label(ax, (x0 + x1) / 2, 159.5, "Time within the source version", 9.3, ha="center")
    label(ax, 395, 106 + 18, "Work units", 8.8, color=MUTED, ha="center")
    for x, (name, fill, edge, hatch) in zip((76, 136, 184, 244), PHASES):
        box(ax, x, 177, 12, 7, fill, edge, .6, hatch)
        label(ax, x + 16, 180.5, name, 9)
    return fig


def draw_regions(rows):
    fig, ax = canvas(194)
    edges = [100, 220, 330, 451]
    centers = [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    label(ax, (edges[0] + edges[-1]) / 2, 9, "Organization-wide work", 11.2,
          weight="bold", ha="center")
    line(ax, edges[0], 19, edges[-1], 19)
    for x, name, sign in zip(centers, ("Repair", "Tie", "Defer"), ("<", "=", ">")):
        label(ax, x, 31, name, 10.4, weight="bold", ha="center")
        label(ax, x, 44, f"ΔE {sign} 0", 9.4, color=MUTED, ha="center")
    label(ax, 5, 39, "Owner account", 10.6, weight="bold")
    bands = [(55, 93), (93, 131), (131, 169)]
    for idx, (top, bottom) in enumerate(bands):
        mid = (top + bottom) / 2
        name, sign = (("Defer", ">"), ("Tie", "="), ("Repair", "<"))[idx]
        label(ax, 5, mid - 6, name, 10.2, weight="bold")
        label(ax, 5, mid + 7, f"ΔJₒ {sign} 0", 9.4, color=MUTED)
        for j, (left, right) in enumerate(zip(edges, edges[1:])):
            row = rows[3 * idx + j]
            outcome = row["outcome"]
            any_tie = "tie" in (row["owner_preference"], row["organization_preference"])
            aligned = row["owner_preference"] == row["organization_preference"]
            fill = TIE if any_tie else (ALIGN if aligned else DIVERGE)
            box(ax, left, top, right - left, bottom - top, fill)
            outcome = outcome.replace(" alone prefers ", " alone\nprefers ")
            label(ax, centers[j], mid, outcome, 9.4 if any_tie else 10.5,
                  ha="center", weight="normal" if any_tie and not aligned else "bold")
    for y in [55, 93, 131, 169]:
        line(ax, edges[0], y, edges[-1], y, color=LINE, width=.55)
    for x in edges:
        line(ax, x, 55, x, 169, color=LINE, width=.55)
    label(ax, 5, 184, "Differences are repair minus deferral in modeled work units.", 9.3)
    return fig


def draw_horizons(rows):
    fig, ax = canvas(189)
    panel(ax, 58, 9, "A", "Owner account")
    panel(ax, 204, 9, "B", "Total physical effort")
    line(ax, 4, 21, 46, 21)
    line(ax, 58, 21, 189, 21)
    line(ax, 204, 21, 451, 21)
    label(ax, 4, 34, "Windows", 9.5, weight="bold")
    for x, name, marker, ink, fill in ((64, "Repair", "o", REPAIR, REPAIR),
                                      (134, "Retire", "s", RETIRE, "white")):
        dot(ax, x, 34, marker, ink, fill)
        label(ax, x + 8, 34, name, 9.5, weight="bold")
    label(ax, 204, 34, "Work units", 9.2, color=MUTED)
    xpos = lambda value: 207 + float(F(value)) * 1.68
    for t in (0, 40, 80, 120):
        x = xpos(t)
        line(ax, x, 47, x, 148, GRID, width=.55)
        label(ax, x, 158, str(t), 8.8, color=MUTED, ha="center")
    for row, y in zip(rows, (56, 84, 112, 140)):
        label(ax, 25, y, str(row["windows"]), 11, weight="bold", ha="center")
        for x, value, optimal in ((87, row["repair_owner_account"], row["owner_optimal_repair"]),
                                  (157, row["retire_owner_account"], row["owner_optimal_retirement"])):
            exact_tenths = F(value) * 10
            assert exact_tenths.denominator == 1
            label(ax, x, y, f"{exact_tenths.numerator // 10}.{exact_tenths.numerator % 10}", 11.7,
                  weight="bold" if optimal else "normal", ha="center")
        if row["windows"] < rows[-1]["windows"]:
            line(ax, 4, y + 14, 189, y + 14, GRID, width=.48)
        a, b = row["repair_total_work"], row["retire_total_work"]
        x_a, x_b = xpos(a), xpos(b)
        line(ax, x_a, y, x_b, y, color="#7d8f97", width=1.25)
        dot(ax, x_a, y, "o", REPAIR, REPAIR)
        dot(ax, x_b, y, "s", RETIRE, "white")
        label(ax, x_a - 6, y, a, 10, color=REPAIR, ha="right", weight="bold")
        label(ax, x_b + 6, y, b, 10, color=RETIRE, weight="bold")
    label(ax, 4, 179, "Bold owner accounts mark the minimum. Both plans tie at three windows.", 9.3)
    return fig


def bounds_check(fig):
    # Full-size text extents must stay inside the artboard (at export width).
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for ax in fig.axes:
        for artist in ax.texts:
            bb = artist.get_window_extent(renderer)
            fb = fig.bbox
            if bb.x0 < fb.x0 or bb.y0 < fb.y0 or bb.x1 > fb.x1 or bb.y1 > fb.y1:
                raise ValueError(f"Text extends beyond canvas: {artist.get_text()!r}")


def main():
    default_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root, help="Replication package root")
    parser.add_argument("--results-root", type=Path, help="Directory of regenerated base/ and horizon/ results")
    parser.add_argument("--output", type=Path, help="Defaults to ROOT/rerun/figures")
    parser.add_argument("--png-output", type=Path, help="Optional separate directory for 600 dpi PNGs")
    args = parser.parse_args()
    out = args.output or args.root / "rerun" / "figures"
    out.mkdir(parents=True, exist_ok=True)
    if args.png_output:
        args.png_output.mkdir(parents=True, exist_ok=True)
    cfg, base, hcfg, horizon = load_archive(args.root, args.results_root)
    data = (timeline_rows(cfg, base), sign_rows(), horizon_rows(hcfg, horizon))
    stems = ("Fig1_Approval_timing", "Fig2_Decision_regions", "Fig3_Planning_horizon")
    draw = (draw_timeline, draw_regions, draw_horizons)
    outputs = {}
    png_hashes = {}
    for n, (stem, rows, draw_one) in enumerate(zip(stems, data, draw), start=1):
        table = out / f"Fig{n}_source_values.csv"
        write_csv(table, rows)
        outputs[table.name] = digest(table)
        fig = draw_one(rows)
        bounds_check(fig)
        for ext, meta in (
            ("pdf", {"Creator": "Scientific figure generator", "CreationDate": None, "ModDate": None}),
            ("eps", {"Creator": "Scientific figure generator"}),
            ("svg", {"Creator": "Scientific figure generator", "Date": None}),
        ):
            target = out / f"{stem}.{ext}"
            fig.savefig(target, format=ext, metadata=meta)
            outputs[target.name] = digest(target)
        if args.png_output:
            png = args.png_output / f"{stem}.png"
            fig.savefig(png, dpi=600, metadata={"Software": "Scientific figure generator"})
            png_hashes[png.name] = digest(png)
        plt.close(fig)
    fonts = {}
    for weight in ("normal", "bold"):
        font = Path(font_manager.findfont(font_manager.FontProperties(family="Liberation Sans", weight=weight),
                                          fallback_to_default=False))
        fonts[font.name] = digest(font)
    manifest = {
        "synthetic": True, "inputs_sha256": INPUTS, "generator_sha256": digest(Path(__file__)),
        "matplotlib": matplotlib.__version__, "freetype": ft2font.__freetype_version__,
        "fonts_sha256": fonts, "outputs_sha256": outputs,
        "figure1": "Cross-checked start/review/approval events, fulfillment paths and avoided reconstruction for both routes.",
        "figure2": "Three signs for each objective give four strict combinations and five exact-equality combinations.",
        "figure3": "Recomputed both complete argmin sets over all F1Q1 plans for each of four horizons.",
    }
    (out / "source_verification.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if args.png_output:
        (args.png_output / "png_sha256.json").write_text(json.dumps(png_hashes, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {len(outputs)} vector artwork and source-value files.")


if __name__ == "__main__":
    main()
