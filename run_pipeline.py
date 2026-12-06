"""Headless run of the full pipeline: python run_pipeline.py  (prints stage summary and quality-gate outcomes)."""
import json
from pipeline import orchestrator as o
from pipeline.common import load_raw

r = o.run_pipeline()
print(f"{r['run_id']} -> {r['status']}  dataset={r['dataset_hash']}")
for k, v in r["summary"].items():
    if k[0].isdigit():
        print(f"  {k:<22} {v['status']:<7} {v.get('ms', '')} ms")
for e in ("E1001", "E2001", "E3001", "E4001"):
    a = o.active_plan(e)
    print(e, "PLAN v%d, %d modules, final evaluation %s" % (a["version"], len(a["plan"]["modules"]), a["schedule"]["finish"]) if a else "QUARANTINED (no plan)")
for ev in load_raw("schedule_events.json"):
    res = o.handle_event(ev)
    df = res["diff"]
    print(f"{ev['event_id']} {ev['type']}: {df['old_finish']} -> {df['new_finish']} ({df['finish_shift_days']:+d}d), at_risk {df['old_at_risk']} -> {df['new_at_risk']}, prereqs ok={df['prereq_validation']['ok']}, {res['latency_ms']} ms")
