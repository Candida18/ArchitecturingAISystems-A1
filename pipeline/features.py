"""Stage 4: unified feature logic (one code path for offline and online), skew / leakage / fairness safeguards."""
import copy, json
from datetime import timedelta
from .common import d, sha, query, execute, executemany, now
from .scheduler import capacity_between

HOURS_PER_GAP_LEVEL = 4.0
HORIZON_DAYS = 90
SENSITIVE_ATTRS = {"gender", "shift_type", "leave_days", "leave_windows", "age"}
LABEL_COLUMNS = {"post_score", "actual_hours", "completed_date", "promotion_outcome", "poc_outcome"}

FEATURE_DEFS = [
    {"name": "fitment_score", "tracks": "all", "source": "silver.parsed (skills, JD/target levels)", "inputs": ["skills_effective", "required"],
     "formula": "1 - sum(w*gap)/sum(w*req), w=required level, gap=max(0, req-effective level)",
     "leakage": "Uses only data stamped <= as_of (resume, interview, appraisals); no post-training scores", "skew": "Single compute_features() used by batch and online paths",
     "fairness": "No shift, leave or gender inputs"},
    {"name": "skill_gap_count", "tracks": "all", "source": "silver.parsed", "inputs": ["skills_effective", "required"], "formula": "count(skills with gap>0)",
     "leakage": "as_of bounded", "skew": "Shared code path", "fairness": "No sensitive inputs"},
    {"name": "avg_gap_level", "tracks": "all", "source": "silver.parsed", "inputs": ["skills_effective", "required"], "formula": "mean(gap) over skills with gap>0",
     "leakage": "as_of bounded", "skew": "Shared code path", "fairness": "No sensitive inputs"},
    {"name": "est_learning_hours", "tracks": "all", "source": "silver.parsed", "inputs": ["skills_effective", "required"], "formula": f"sum(gap) * {HOURS_PER_GAP_LEVEL} h/level",
     "leakage": "Uses a fixed rule-of-thumb, not observed completion hours", "skew": "Shared code path", "fairness": "Independent of availability"},
    {"name": "interview_strength", "tracks": "onboarding", "source": "interview_feedback", "inputs": ["interview"], "formula": "positives / (positives + gaps)",
     "leakage": "Interview dated before joining (checked by gate)", "skew": "Shared code path", "fairness": "Free-text only; PII masked before scoring"},
    {"name": "improvement_severity", "tracks": "onboarding", "source": "interview_feedback", "inputs": ["interview"], "formula": "sum(severity) / (3 * n_gaps)",
     "leakage": "as_of bounded", "skew": "Shared code path", "fairness": "Severity set by panel rubric, not by shift or leave"},
    {"name": "unsaid_delta_ratio", "tracks": "onboarding", "source": "week1_unsaid_notes + adhoc docs", "inputs": ["unsaid"], "formula": "classified notes outside the JD / classified notes",
     "leakage": "Notes dated in Week 1 only", "skew": "Shared code path", "fairness": "Informal-norm notes are routed to review, not scored"},
    {"name": "promotion_readiness_gap", "tracks": "promotion", "source": "target JD + current skills", "inputs": ["skills_effective", "required"],
     "formula": "weighted deficit vs target JD (= 1 - fitment_score)", "leakage": "Promotion outcome label never read", "skew": "Shared code path",
     "fairness": "Committee notes are excluded from features"},
    {"name": "appraisal_avg", "tracks": "promotion", "source": "appraisals", "inputs": ["appraisals"], "formula": "mean(rating) for cycles with date <= as_of",
     "leakage": "Cycles after as_of dropped", "skew": "Shared code path", "fairness": "Informational; not used in plan generation"},
    {"name": "appraisal_trend", "tracks": "promotion", "source": "appraisals", "inputs": ["appraisals"], "formula": "last rating - first rating (date <= as_of)",
     "leakage": "Cycles after as_of dropped", "skew": "Shared code path", "fairness": "Informational; not used in plan generation"},
    {"name": "feedback_360_improvement_flags", "tracks": "promotion", "source": "feedback_360", "inputs": ["feedback_360"], "formula": "count of improvement items",
     "leakage": "360 items dated <= as_of", "skew": "Shared code path", "fairness": "Source identity hidden from the employee view"},
    {"name": "stack_delta", "tracks": "assignment", "source": "assignment_brief.target_skills vs current_skills", "inputs": ["skills_effective", "required"],
     "formula": "fraction of target skills with gap>0", "leakage": "PoC outcome never read", "skew": "Shared code path", "fairness": "No sensitive inputs"},
    {"name": "ramp_urgency", "tracks": "assignment", "source": "est_learning_hours / capacity to deadline", "inputs": ["skills_effective", "required", "calendar_capacity"],
     "formula": "est_learning_hours / capacity_hours(plan_start..deadline)", "leakage": "Deadline known at assignment time", "skew": "Shared code path",
     "fairness": "Capacity affects schedule urgency only, never fitment"},
    {"name": "days_to_deadline", "tracks": "assignment", "source": "assignment_brief", "inputs": ["deadline"], "formula": "deadline - plan_start (days)",
     "leakage": "as_of bounded", "skew": "Shared code path", "fairness": "No sensitive inputs"},
    {"name": "weekly_learning_hours", "tracks": "all", "source": "hrms_calendar", "inputs": ["calendar_capacity"], "formula": "baseline weekly learning hours",
     "leakage": "Snapshot as of run", "skew": "Online reads same HRMS snapshot; skew check compares both", "fairness": "Used for scheduling only"},
    {"name": "available_hours_90d", "tracks": "all", "source": "hrms_calendar", "inputs": ["calendar_capacity"], "formula": "sum(daily capacity) over plan_start..+90d",
     "leakage": "Future calendar known at planning time", "skew": "Shared code path", "fairness": "Leave and shifts reduce capacity, not scores"},
    {"name": "high_load_windows_90d", "tracks": "all", "source": "hrms_calendar", "inputs": ["calendar_capacity"], "formula": "count(high-load windows overlapping next 90 days)",
     "leakage": "Future calendar known at planning time", "skew": "Shared code path", "fairness": "Scheduling only"},
]
FEATURE_VERSION = "fs-1.0.0-" + sha(FEATURE_DEFS)[:8]


def assert_no_sensitive_inputs():
    bad = [(f["name"], i) for f in FEATURE_DEFS for i in f["inputs"] if i in SENSITIVE_ATTRS]
    assert not bad, f"sensitive attributes used as feature inputs: {bad}"
    return True


def compute_features(s, cal, as_of):
    """The ONE feature transformation, called by batch (offline) and on-demand (online) paths."""
    p, track = s["parsed"], s["track"]
    req, have = p["required"], p["skills_effective"]
    gaps = {k: max(0, v - have.get(k, 0)) for k, v in req.items()}
    wsum = sum(req.values()) or 1
    deficit = sum(req[k] * g for k, g in gaps.items()) / sum(req[k] * req[k] for k in req) if req else 0
    gapped = [g for g in gaps.values() if g > 0]
    f = {"fitment_score": 1 - deficit, "skill_gap_count": len(gapped), "avg_gap_level": sum(gapped) / len(gapped) if gapped else 0.0,
         "est_learning_hours": sum(gapped) * HOURS_PER_GAP_LEVEL}
    start = d(s["plan_start"])
    f["weekly_learning_hours"] = cal["weekly_learning_hours"]
    f["available_hours_90d"] = capacity_between(cal, start, start + timedelta(HORIZON_DAYS))
    f["high_load_windows_90d"] = sum(1 for w in cal.get("high_load_windows", []) if d(w["start"]) <= start + timedelta(HORIZON_DAYS) and d(w["end"]) >= start)
    if track == "onboarding":
        iv = s["interview_feedback"]
        pos, gp = len(iv["positives"]), len(iv["gaps"])
        f["interview_strength"] = pos / (pos + gp) if pos + gp else 0.0
        f["improvement_severity"] = sum(g["severity"] for g in iv["gaps"]) / (3 * gp) if gp else 0.0
        cl = [u for u in p["unsaid"] if u["status"] != "unclassified"]
        f["unsaid_delta_ratio"] = sum(u["status"] == "unsaid_delta" for u in cl) / len(cl) if cl else 0.0
    if track == "promotion":
        f["promotion_readiness_gap"] = deficit
        ap = [a["rating"] for a in sorted(s["appraisals"], key=lambda a: a["date"]) if d(a["date"]) <= as_of]
        f["appraisal_avg"] = sum(ap) / len(ap) if ap else 0.0
        f["appraisal_trend"] = ap[-1] - ap[0] if len(ap) > 1 else 0.0
        f["feedback_360_improvement_flags"] = sum(len(x["improvements"]) for x in s["feedback_360"] if d(x["date"]) <= as_of)
    if track == "assignment":
        br = s["assignment_brief"]
        f["stack_delta"] = len(gapped) / len(req) if req else 0.0
        f["days_to_deadline"] = (d(br["deadline"]) - start).days
        cap = capacity_between(cal, start, d(br["deadline"]))
        f["ramp_urgency"] = f["est_learning_hours"] / cap if cap else 9.99
    return {k: round(float(v), 4) for k, v in f.items()}


def write_features(entity, feats, ts, run_id):
    executemany("warehouse", "INSERT INTO feature_offline VALUES(?,?,?,?,?,?)",
                [(entity, k, v, ts, FEATURE_VERSION, run_id) for k, v in feats.items()])
    execute("oltp", "INSERT OR REPLACE INTO feature_online VALUES(?,?,?,?)", (entity, json.dumps(feats), FEATURE_VERSION, now()))


def get_online(entity):
    r = query("oltp", "SELECT * FROM feature_online WHERE entity_id=?", (entity,))
    return json.loads(r[0]["features_json"]) if r else None


def get_offline(entity, as_of):
    """Point-in-time retrieval: latest value per feature with feature_ts <= as_of."""
    rows = query("warehouse", "SELECT feature_name, value, feature_ts FROM feature_offline WHERE entity_id=? AND feature_ts<=? ORDER BY feature_ts", (entity, as_of.isoformat()))
    out = {}
    for r in rows:
        out[r["feature_name"]] = r["value"]
    return out


def skew_check(entity, silver, cal, as_of, simulate_stale_calendar=False, tol=1e-6):
    """Compare the stored offline snapshot with a fresh online (serving-path) computation."""
    offline = get_offline(entity, as_of)
    cal2 = copy.deepcopy(cal)
    if simulate_stale_calendar:
        cal2["weekly_learning_hours"] = cal["weekly_learning_hours"] * 0.6  # stale HRMS snapshot served online
    online = compute_features(silver, cal2, as_of)
    rows = [{"feature": k, "offline": offline.get(k), "online": online.get(k), "abs_diff": abs((offline.get(k) or 0) - (online.get(k) or 0))} for k in sorted(set(offline) | set(online))]
    bad = [r["feature"] for r in rows if r["abs_diff"] > tol]
    return {"rows": rows, "skewed": bad, "ok": not bad, "feature_version": FEATURE_VERSION}


def counterfactual_fairness(silver, cal, as_of):
    """Flip shift type and add a leave week; score features must not move, only capacity features may."""
    base = compute_features(silver, cal, as_of)
    cf_cal = copy.deepcopy(cal); cf_cal["shift_type"] = "rotational" if cal.get("shift_type") != "rotational" else "general"
    st = d(silver["plan_start"]); cf_cal.setdefault("leave_windows", []).append({"start": st.isoformat(), "end": (st + timedelta(13)).isoformat(), "hours_per_week": 0})
    cf = compute_features(silver, cf_cal, as_of)
    capacity = {"weekly_learning_hours", "available_hours_90d", "high_load_windows_90d", "ramp_urgency"}
    rows = [{"feature": k, "baseline": base[k], "counterfactual": cf.get(k), "type": "capacity (may change)" if k in capacity else "score (must not change)",
             "unchanged": abs(base[k] - cf.get(k, 0)) < 1e-9} for k in base]
    return {"rows": rows, "ok": all(r["unchanged"] for r in rows if r["type"].startswith("score"))}


def build_training_frame(history, as_of, include_leaky=False):
    """Point-in-time training set: features known at module start; labels only where completion <= as_of."""
    rows = [dict(r) for r in history if r["completed_date"] <= as_of.isoformat()]
    dropped = len(history) - len(rows)
    cols = ["pre_score", "planned_hours"] + (["actual_hours"] if include_leaky else [])
    frame = [{**{c: r[c] for c in cols}, "label_post_score": r["post_score"], "feature_ts": r["start_date"], "label_ts": r["completed_date"]} for r in rows]
    problems = [f"feature '{c}' is a post-completion/label column" for c in cols if c in LABEL_COLUMNS]
    problems += [f"row {r['record_id']}: feature_ts after label_ts" for r in rows if r["start_date"] > r["completed_date"]]
    return {"frame": frame, "dropped_future_rows": dropped, "feature_columns": cols, "problems": problems, "ok": not problems}


def parity(history):
    """Fairness parity: skill lift (post - pre score) by shift type and by leave status."""
    import statistics as st
    groups_out, summary = [], []
    for attr in ("shift_type", "leave status"):
        groups = {}
        for r in history:
            g = r["shift_type"] if attr == "shift_type" else ("leave > 0 days" if float(r["leave_days"]) > 0 else "no leave")
            groups.setdefault(g, []).append(float(r["post_score"]) - float(r["pre_score"]))
        means = {g: st.mean(v) for g, v in groups.items()}
        groups_out += [{"attribute": attr, "group": g, "n": len(groups[g]), "mean_lift": round(m, 2)} for g, m in means.items()]
        ratio = min(means.values()) / max(means.values())
        summary.append({"attribute": attr, "parity_ratio (min/max)": round(ratio, 3), "within 0.8-1.25": ratio >= 0.8})
    return {"groups": groups_out, "summary": summary}


assert_no_sensitive_inputs()
