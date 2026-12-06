"""Capacity-aware scheduling, event-driven recalculation and versioned timeline diffs."""
import copy
from datetime import date, timedelta
from .common import d

EPS = 1e-6


def _in(win, day):
    return d(win["start"]) <= day <= d(win["end"])


def is_leave(day, cal):
    return any(_in(w, day) for w in cal.get("leave_windows", []))


def daily_capacity(day, cal):
    """Learning hours available on `day`. Leave => 0; overlapping high-load windows => the lowest cap applies."""
    if day.weekday() >= 5 or is_leave(day, cal):
        return 0.0
    caps = [cal["weekly_learning_hours"] / 5.0]
    caps += [w["hours_per_week"] / 5.0 for w in cal.get("high_load_windows", []) if _in(w, day)]
    return round(min(caps), 4)


def capacity_between(cal, start, end):
    return round(sum(daily_capacity(start + timedelta(n), cal) for n in range((end - start).days + 1)), 1)


def next_working_day(day, cal, n=0):
    """Move forward n working days, skipping weekends and approved leave."""
    cur = day
    while n > 0 or day.weekday() >= 5 or is_leave(cur, cal):
        cur += timedelta(1)
        if cur.weekday() < 5 and not is_leave(cur, cal):
            n -= 1
        if n <= 0 and cur.weekday() < 5 and not is_leave(cur, cal):
            break
    return cur


def build_schedule(modules, start, cal, deadline=None, frozen=None, from_date=None, eval_gap_days=2):
    """Allocate module hours sequentially (plan order is already prerequisite-topological).
    frozen = allocations before `from_date` (already-delivered learning hours) that must not move."""
    start, from_date = d(start), d(from_date) if from_date else None
    alloc = [dict(a) for a in (frozen or [])]
    done = {}
    for a in alloc:
        done[a["module_id"]] = done.get(a["module_id"], 0) + a["hours"]
    day, used = (from_date or start), 0.0
    for m in modules:
        remaining = round(m["hours"] - done.get(m["module_id"], 0), 4)
        guard = 0
        while remaining > EPS:
            cap = daily_capacity(day, cal) - used
            if cap <= EPS:
                day, used, guard = day + timedelta(1), 0.0, guard + 1
                if guard > 900:
                    raise RuntimeError("Schedule cannot complete: no learning capacity")
                continue
            take = round(min(cap, remaining), 4)
            alloc.append({"date": day.isoformat(), "module_id": m["module_id"], "hours": take})
            used += take; remaining = round(remaining - take, 4)
    rows = []
    for m in modules:
        ds = sorted(a["date"] for a in alloc if a["module_id"] == m["module_id"])
        s, e = d(ds[0]), d(ds[-1])
        ev = next_working_day(e, cal, eval_gap_days)
        rows.append({"module_id": m["module_id"], "title": m["title"], "hours": m["hours"], "start": s.isoformat(),
                     "end": e.isoformat(), "eval_date": ev.isoformat()})
    finish = max(d(r["eval_date"]) for r in rows) if rows else start
    out = {"allocations": alloc, "modules": rows, "plan_start": start.isoformat(), "learning_finish": max(d(r["end"]) for r in rows).isoformat() if rows else None,
           "finish": finish.isoformat(), "deadline": deadline, "calendar": cal, "at_risk": False, "shortfall_days": 0, "deferrable": []}
    if deadline and finish > d(deadline):
        out["at_risk"] = True
        out["shortfall_days"] = (finish - d(deadline)).days
        flex = [m for m in modules if m.get("priority") == "nice_to_have"]
        out["deferrable"] = [{"module_id": m["module_id"], "title": m["title"], "hours": m["hours"]} for m in flex]
    return out


def validate(modules, sched):
    """Prerequisite integrity: every prerequisite must finish before its dependant starts; evaluations stay in order."""
    by = {r["module_id"]: r for r in sched["modules"]}
    errs = []
    for m in modules:
        for p in m.get("prerequisites", []):
            if p in by and d(by[p]["end"]) > d(by[m["module_id"]]["start"]):
                errs.append(f"{p} ends {by[p]['end']} after {m['module_id']} starts {by[m['module_id']]['start']}")
    evs = [d(by[m["module_id"]]["eval_date"]) for m in modules]
    if evs != sorted(evs):
        errs.append("evaluation checkpoints out of order")
    return {"ok": not errs, "errors": errs}


def apply_event(cal, deadline, ev):
    cal, t = copy.deepcopy(cal), ev["type"]
    if t in ("release_crunch", "quarter_end_close", "high_load"):
        cal.setdefault("high_load_windows", []).append({"name": ev.get("name", t), "start": ev["start"], "end": ev["end"], "hours_per_week": ev["hours_per_week"]})
    elif t == "leave":
        cal.setdefault("leave_windows", []).append({"name": ev.get("name", "Leave"), "start": ev["start"], "end": ev["end"], "hours_per_week": 0})
    elif t == "poc_deadline_shift":
        deadline = ev["new_deadline"]
    else:
        raise ValueError(f"unknown event type {t}")
    return cal, deadline


def recalc(modules, old, event):
    """Event-driven recalculation: freeze hours delivered before the event was received, re-flow the rest."""
    received = d(event["received_at"])
    frozen = [a for a in old["allocations"] if d(a["date"]) < received]
    cal, deadline = apply_event(old["calendar"], old.get("deadline"), event)
    new = build_schedule(modules, old["plan_start"], cal, deadline, frozen=frozen, from_date=received)
    return new, diff(old, new, modules)


def diff(old, new, modules):
    o, n = {r["module_id"]: r for r in old["modules"]}, {r["module_id"]: r for r in new["modules"]}
    rows = []
    for m in modules:
        a, b = o[m["module_id"]], n[m["module_id"]]
        sh = lambda k: (d(b[k]) - d(a[k])).days
        rows.append({"module_id": m["module_id"], "title": m["title"], "old_start": a["start"], "new_start": b["start"], "start_shift_days": sh("start"),
                     "old_end": a["end"], "new_end": b["end"], "end_shift_days": sh("end"),
                     "old_eval": a["eval_date"], "new_eval": b["eval_date"], "eval_shift_days": sh("eval_date")})
    return {"rows": rows, "finish_shift_days": (d(new["finish"]) - d(old["finish"])).days, "old_finish": old["finish"], "new_finish": new["finish"],
            "deadline": new.get("deadline"), "old_at_risk": old["at_risk"], "new_at_risk": new["at_risk"],
            "prereq_validation": validate(modules, new)}
