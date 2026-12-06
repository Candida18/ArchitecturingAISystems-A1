"""Stage 6: orchestration (Ingestion -> Quality Gates -> Silver -> Feature Store -> Plan & Evaluation -> Schedule listener)."""
import json, time, uuid
from datetime import datetime
from .common import (CTX, AS_OF_DEFAULT, RULES_VERSION, QUARANTINE, STORE, audit, conn, dataset_hash, execute, executemany, init_db, now, query,
                     reset_stores, stage_ctx, load_raw, d)
from . import ingest, quality, features, planner, scheduler
from .vectorstore import VectorStore


def _version_row(entity):
    r = query("oltp", "SELECT * FROM plans WHERE entity_id=? AND active=1", (entity,))
    return r[0] if r else None


def save_version(entity, plan, sched, diff, trigger, run_id, dh, status=None, approved_by=None):
    prev = query("oltp", "SELECT MAX(version) AS v FROM plans WHERE entity_id=?", (entity,))[0]["v"] or 0
    ver = prev + 1
    execute("oltp", "UPDATE plans SET active=0 WHERE entity_id=?", (entity,))
    execute("oltp", "INSERT INTO plans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"PLAN-{entity}", entity, ver, status or plan["status"], 1, now(), trigger, json.dumps(plan), json.dumps(sched), json.dumps(diff) if diff else None,
             run_id, dh, features.FEATURE_VERSION, RULES_VERSION, approved_by))
    executemany("warehouse", "INSERT INTO fact_plan_module VALUES(?,?,?,?,?,?,?,?)",
                [(f"PLAN-{entity}", ver, entity, r["module_id"], r["start"], r["end"], r["eval_date"], r["hours"]) for r in sched["modules"]])
    audit("plan", "version_saved", "ok", entity=entity, version=ver, trigger=trigger)
    return ver


def run_pipeline(as_of=None, simulate_failures=True):
    as_of = as_of or AS_OF_DEFAULT
    reset_stores()
    run_id = "RUN-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    CTX["run_id"] = run_id
    dh = dataset_hash()
    summary, t0 = {}, time.perf_counter()
    execute("oltp", "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)", (run_id, now(), None, "running", dh, features.FEATURE_VERSION, RULES_VERSION, "{}"))
    audit("orchestrator", "run_start", "ok", as_of=as_of.isoformat(), dataset_hash=dh, feature_version=features.FEATURE_VERSION, rules_version=RULES_VERSION)
    results = {"gates": {}, "plans": {}}
    try:
        with stage_ctx("1_ingest", summary):
            data, src_status = ingest.ingest_all(run_id, simulate_failures)
            summary["sources"] = src_status
            if "employee_profiles" not in data:
                raise RuntimeError("employee_profiles unavailable - cannot continue")
        jd_cat, lc, hrms = data["jd_catalog"], data["learning_catalog"], data.get("hrms_calendar", {})
        jds = jd_cat["jds"]
        jd_by = {(j["jd_id"], j["version"]): j for j in jds}
        gctx = {"jd_versions": {k: v["status"] for k, v in jd_by.items()},
                "jd_latest": {j["jd_id"]: j["version"] for j in jds if j["status"] == "current"}, "hrms": hrms}
        with stage_ctx("2_quality_gates", summary):
            summary["catalog_issues"] = ingest.validate_catalogs(jd_cat, lc)
            passed = []
            for rec in data["employee_profiles"]:
                try:
                    res = quality.run_gates(rec, gctx)
                    masked, _ = quality.mask_obj(rec)  # only masked copies leave the gate
                    res["masked_record"] = masked
                    results["gates"][rec.get("entity_id")] = res
                    executemany("warehouse", "INSERT INTO fact_quality VALUES(?,?,?,?,?,?)",
                                [(run_id, rec.get("entity_id"), res["status"], res["n_fail"], res["n_warn"], json.dumps({k: v for k, v in res.items() if k != "masked_record"}))])
                    if res["status"] == "passed":
                        passed.append(masked)
                        audit("quality", "gate_pass", "ok", entity=rec["entity_id"], warnings=res["n_warn"])
                    else:
                        res["fallback"] = quality.fallback_for(lc["modules"])
                        (QUARANTINE / f"{rec['entity_id']}.json").write_text(json.dumps({"record_masked": masked, "gate": {k: v for k, v in res.items() if k != "masked_record"}}, indent=1))
                        audit("quality", "quarantined", "failed", entity=rec["entity_id"], failed=[c["check"] for c in res["checks"] if c["status"] == "FAIL"])
                except Exception as e:  # noqa: BLE001 - one bad record never stops the batch
                    audit("quality", "record_error", "failed", entity=rec.get("entity_id"), error=str(e))
        with stage_ctx("3_silver_parse", summary):
            vs = ingest.build_vector_store(jds, lc)
            silvers = {}
            for rec in passed:
                docs = [a for a in data.get("adhoc_documents", []) if a["entity_id"] == rec["entity_id"]]
                docs = [quality.mask_obj(x)[0] for x in docs]
                silvers[rec["entity_id"]] = ingest.to_silver(rec, jd_by, jd_cat["taxonomy"], vs, docs)
        with stage_ctx("4_feature_store", summary):
            for eid, s in silvers.items():
                f = features.compute_features(s, hrms[eid], as_of)
                features.write_features(eid, f, as_of.isoformat(), run_id)
                audit("features", "materialised", "ok", entity=eid, n=len(f), feature_version=features.FEATURE_VERSION)
        with stage_ctx("5_plan_and_schedule", summary):
            for eid, s in silvers.items():
                try:
                    f = features.get_online(eid)
                    plan = planner.generate_plan(s, f, lc)
                    br = s.get("assignment_brief")
                    sched = scheduler.build_schedule(plan["modules"], s["plan_start"], hrms[eid], br["deadline"] if br else None)
                    chk = scheduler.validate(plan["modules"], sched)
                    audit("schedule", "validated", "ok" if chk["ok"] else "failed", entity=eid, errors=chk["errors"])
                    save_version(eid, plan, sched, None, "initial", run_id, dh)
                    results["plans"][eid] = (plan, sched)
                except Exception as e:  # noqa: BLE001
                    audit("plan", "entity_error", "failed", entity=eid, error=str(e))
        with stage_ctx("6_event_listener", summary):
            audit("events", "listener_ready", "ok", note="schedule events processed on demand via handle_event()")
        status = "success"
    except Exception as e:  # noqa: BLE001
        status = "failed"; summary["error"] = str(e)
    summary["total_ms"] = round((time.perf_counter() - t0) * 1000)
    execute("oltp", "UPDATE runs SET finished_at=?, status=?, summary_json=? WHERE run_id=?", (now(), status, json.dumps(summary, default=str), run_id))
    audit("orchestrator", "run_end", "ok" if status == "success" else "failed", total_ms=summary["total_ms"])
    return {"run_id": run_id, "status": status, "summary": summary, "dataset_hash": dh, "as_of": as_of.isoformat()}


def active_plan(entity):
    r = _version_row(entity)
    if not r:
        return None
    return {**r, "plan": json.loads(r["plan_json"]), "schedule": json.loads(r["schedule_json"]), "diff": json.loads(r["diff_json"]) if r["diff_json"] else None}


def versions(entity):
    return query("oltp", "SELECT version, status, active, created_at, trigger, approved_by, run_id FROM plans WHERE entity_id=? ORDER BY version", (entity,))


def handle_event(event, persist=True):
    """Event-driven schedule recalculation. Returns new schedule + versioned diff; persists as a new plan version."""
    t0 = time.perf_counter()
    cur = active_plan(event["entity_id"])
    if not cur:
        raise ValueError("no active plan for entity (record may be quarantined)")
    plan = cur["plan"]
    new, df = scheduler.recalc(plan["modules"], cur["schedule"], event)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    df["latency_ms"] = ms; df["event"] = event; df["from_version"] = cur["version"]
    ver = None
    if persist:
        ver = save_version(event["entity_id"], plan, new, df, event["event_id"], CTX["run_id"] or cur["run_id"], cur["dataset_hash"], status=cur["status"], approved_by=cur["approved_by"])
        execute("oltp", "INSERT INTO events VALUES(?,?,?,?,?,?,?)", (event["event_id"], event["entity_id"], event["received_at"], json.dumps(event), now(), ms, ver))
        audit("events", "schedule_recalculated", "ok", entity=event["entity_id"], event=event["event_id"], new_version=ver, latency_ms=ms, finish_shift_days=df["finish_shift_days"])
    return {"old": cur["schedule"], "new": new, "diff": df, "version": ver, "latency_ms": ms, "plan": plan}


def approve(entity, approver):
    cur = active_plan(entity)
    execute("oltp", "UPDATE plans SET status=?, approved_by=? WHERE plan_id=? AND version=?", (f"APPROVED by {approver}", approver, cur["plan_id"], cur["version"]))
    audit("plan", "approved", "ok", entity=entity, approver=approver, version=cur["version"])


def rollback(entity, to_version):
    execute("oltp", "UPDATE plans SET active=0 WHERE entity_id=?", (entity,))
    execute("oltp", "UPDATE plans SET active=1 WHERE entity_id=? AND version=?", (entity, to_version))
    audit("plan", "rollback", "ok", entity=entity, to_version=to_version)


def latest_run():
    r = query("oltp", "SELECT * FROM runs ORDER BY started_at DESC LIMIT 1")
    return r[0] if r else None


def propose_deferral(entity, persist=False):
    """When a deadline is at risk, propose deferring nice-to-have modules. Persisting needs an explicit human (manager) decision."""
    cur = active_plan(entity)
    plan, old = cur["plan"], cur["schedule"]
    defer = {x["module_id"] for x in old.get("deferrable", [])}
    if not defer:
        raise ValueError("nothing to defer: schedule is not at risk or has no nice-to-have modules")
    keep = [m for m in plan["modules"] if m["module_id"] not in defer]
    blocked = [m["module_id"] for m in keep if set(m["prerequisites"]) & defer]
    if blocked:
        raise ValueError(f"cannot defer: {blocked} depend on deferred modules")
    last = query("oltp", "SELECT received_at FROM events WHERE entity_id=? ORDER BY processed_at DESC LIMIT 1", (entity,))
    from_date = last[0]["received_at"] if last else old["plan_start"]
    frozen = [a for a in old["allocations"] if a["date"] < from_date and a["module_id"] not in defer]
    new = scheduler.build_schedule(keep, old["plan_start"], old["calendar"], old["deadline"], frozen=frozen, from_date=from_date)
    old_kept = dict(old, modules=[r for r in old["modules"] if r["module_id"] not in defer])
    df = scheduler.diff(old_kept, new, keep)
    df["deferred"] = sorted(defer)
    if persist:
        plan2 = dict(plan, modules=keep, total_hours=sum(m["hours"] for m in keep))
        ver = save_version(entity, plan2, new, df, "deferral-approved", CTX["run_id"] or cur["run_id"], cur["dataset_hash"], status=cur["status"], approved_by=cur["approved_by"])
        return {"new": new, "diff": df, "version": ver}
    return {"new": new, "diff": df, "version": None}
