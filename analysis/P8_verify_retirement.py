# Adapted from independent reviewer Appendix A: exact-rational verification of new diagnostic; coordinator execution.
import argparse
import json, hashlib, collections, itertools, sys, csv
from fractions import Fraction as F
from pathlib import Path
p=Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser(description="Independently verify the efficient-retirement result.")
parser.add_argument("--results", type=Path, default=p / "rerun" / "retirement" / "results.json",
                    help="Regenerated efficient-retirement results JSON.")
args = parser.parse_args()
# Completely separate static cost construction from configuration, no imports from runner.
for conf,run in [('P8_efficient_retirement_config.json','P8_retirement_run01')]:
 cases=json.loads((p/'analysis'/conf).read_text())['cases']; actual=json.loads(args.results.read_text(encoding="utf-8")); counts=collections.Counter(); failures=[]
 for c,r in zip(cases,actual):
  assert c['id']==r['case_id']; o=c['owner']; n=len(c['epochs']); units=c['units'];
  for cell,rec in r['cells'].items():
   q=cell[-2:]; alpha={u:F(int(u==o)) if cell[:2]=='F0' else F(c['F1_charge_shares'][u]) for u in units}; route=c['routes'][q]; candidate={};
   for raw in itertools.product(('defer','repair','retire','archived'),repeat=n):
    if any(a=='archived' and 'retire' not in raw[:j] or a!='archived' and 'retire' in raw[:j] for j,a in enumerate(raw)):continue
    E=F(0); J={u:F(0) for u in units}; W={u:F(0) for u in units}; B=F(0); shareduses=0; privateuses=0; groups=0; overdue=F(0); opened=0; feasible=True
    for e,a in zip(c['epochs'],raw):
     end=F(e['end']); ready=F(e['start'])+F(e['repair_duration'])+F(route['administrative_wait']); duration=F(c['reviewer']['service_time']); t=None; costs=[]
     if a!='archived':costs+=list(e['active_costs'].values())
     if a=='repair':
      possible=[max(ready,F(s))+duration for s,z in c['reviewer']['calendar'] if max(ready,F(s))+duration<=F(z) and max(ready,F(s))+duration<end]
      if not possible:feasible=False;break
      t=min(possible); costs+=list(e['repair_costs'].values())+[{'effort':route['coordination_effort'],'performer':route['coordination_performer']}]
     elif a=='retire':costs+=[e['retirement_cost']]
     for cost in costs:
      k=F(cost['effort']);E+=k;W[cost['performer']]+=k
      for u in units:J[u]+=alpha[u]*k
     opened=0
     for g in e['reconstruction_groups']:
      deadlines=[F(d['deadline']) for d in e['demands'] if (d['unit'],d['context_group'])==(g['unit'],g['context_group'])]
      if not deadlines:continue
      first=min(deadlines); k=F(g['reconstruction_effort']); qual=t is not None and g['shared_support']; share=qual and t<=first
      if share:B+=k;shareduses+=len(deadlines)
      else:E+=k;J[g['unit']]+=k;W[g['unit']]+=k;privateuses+=len(deadlines);groups+=1
      if a in ('repair','defer'):
       overdue+=max(F(0),(t if qual else end)-first);opened+=int(not qual)
    if feasible:candidate['|'.join(raw)]=({'total_physical_effort':E,'owner_account':J[o],'avoided_reconstruction_effort':B,'shared_qualified_uses':shareduses,'private_fallback_uses':privateuses,'reconstruction_groups':groups,'unmet_uses':0,'shared_maintenance_overdue_time':overdue,'open_shared_maintenance_scope_tasks_at_horizon':opened},J,W)
   assert set(candidate)==set(x['plan_id'] for x in rec['plans'])
   for x in rec['plans']:
    m,j,w=candidate[x['plan_id']]; assert m=={k:F(v) for k,v in x['metrics'].items()}; assert j=={k:F(v) for k,v in x['accounts'].items()}; assert w=={k:F(v) for k,v in x['physical_work_by_performer'].items()}
    ids=set(); event_cost=F(0); event_j={u:F(0) for u in units};event_w={u:F(0) for u in units}; demand_count=0; prev=None
    for ev in x['events']:
     assert ev['event_id'] not in ids;ids.add(ev['event_id']); t=F(ev['time']);assert prev is None or t>=prev;prev=t
     if 'physical_effort' in ev:
      amount=F(ev['physical_effort']); charge={u:F(v) for u,v in ev['budget_charges'].items()};assert sum(charge.values())==amount;event_cost+=amount;event_w[ev['performer']]+=amount
      for u in units:event_j[u]+=charge[u]
     demand_count+=ev['event']=='demand_fulfilled'
    assert event_cost==m['total_physical_effort'] and event_j==j and event_w==w and demand_count==sum(len(e['demands']) for e in c['epochs']);counts['events']+=len(ids);counts['plans']+=1
   for obj,field in [('owner_account','local'),('total_physical_effort','same_route_pooled_reference')]:
    lo=min(v[0][obj] for v in candidate.values()); opts={k for k,v in candidate.items() if v[0][obj]==lo};out=rec[field];assert F(out['minimum'])==lo and set(out['optimal_plan_ids'])==opts
    for metric in next(iter(candidate.values()))[0]:
     vv=[candidate[k][0][metric] for k in opts]; assert F(out['optimal_metric_ranges'][metric]['min'])==min(vv) and F(out['optimal_metric_ranges'][metric]['max'])==max(vv)
   counts['cells']+=1
  for m,ir in r['interactions'].items():
   opts=[r['cells'][k]['local']['optimal_metric_ranges'][m] for k in ('F1Q1','F1Q0','F0Q1','F0Q0')];lower=F(opts[0]['min'])-F(opts[1]['max'])-F(opts[2]['max'])+F(opts[3]['min']);upper=F(opts[0]['max'])-F(opts[1]['min'])-F(opts[2]['min'])+F(opts[3]['max']); assert (lower,upper)==(F(ir['all_optima_lower']),F(ir['all_optima_upper'])); counts['contrasts']+=1
  counts['cases']+=1
 print(run,dict(counts),'PASS')
