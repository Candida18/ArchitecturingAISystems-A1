"""Stage 6b: drift monitors, continual-learning triggers and success metrics."""
import math, statistics as st
from .common import query, read_audit


def jd_drift(jds, threshold=0.15):
    out = []
    by = {}
    for j in jds:
        by.setdefault(j["jd_id"], []).append(j)
    for jid, vs in by.items():
        if len(vs) < 2:
            continue
        vs = sorted(vs, key=lambda x: x["valid_from"])
        old, new = vs[-2], vs[-1]
        added = [s for s in new["skills"] if s not in old["skills"]]
        removed = [s for s in old["skills"] if s not in new["skills"]]
        changed = [s for s in new["skills"] if s in old["skills"] and new["skills"][s] != old["skills"][s]]
        ratio = (len(added) + len(removed) + len(changed)) / max(1, len(new["skills"]))
        out.append({"monitor": f"JD drift {jid} v{old['version']} -> v{new['version']}", "value": round(ratio, 2), "threshold": threshold, "triggered": ratio >= threshold,
                    "detail": f"added {added}; removed {removed}; level changes {changed}",
                    "action": "Re-baseline fitment, regenerate affected plans, notify L&D partner" if ratio >= threshold else "None"})
    return out


def slippage(history, threshold=0.25, consecutive=2):
    by = {}
    for r in history:
        by.setdefault(r["month"], []).append((float(r["actual_hours"]) - float(r["planned_hours"])) / float(r["planned_hours"]))
    months = sorted(by)
    series = [(m, round(st.mean(by[m]), 3)) for m in months]
    tail = [v for _, v in series[-consecutive:]]
    trig = len(tail) == consecutive and all(v > threshold for v in tail)
    return {"series": series, "monitor": "Schedule slippage (actual vs planned hours)", "value": series[-1][1], "threshold": threshold, "triggered": trig,
            "detail": f"last {consecutive} months above {threshold:.0%}" if trig else "within tolerance",
            "action": "Recalibrate hours-per-level estimates and module durations" if trig else "None"}


def psi(expected, actual, bins=5):
    lo, hi = min(expected + actual), max(expected + actual)
    edges = [lo + (hi - lo) * i / bins for i in range(bins + 1)]
    def dist(x):
        c = [0] * bins
        for v in x:
            c[min(bins - 1, int((v - lo) / ((hi - lo) or 1) * bins))] += 1
        return [(n + 0.5) / (len(x) + 0.5 * bins) for n in c]
    e, a = dist(expected), dist(actual)
    return sum((ai - ei) * math.log(ai / ei) for ei, ai in zip(e, a))


def feature_drift(history, threshold=0.2):
    base = [float(r["pre_score"]) for r in history if r["month"] < "2026-07"]
    cur = [float(r["pre_score"]) for r in history if r["month"] >= "2026-07"]
    v = psi(base, cur)
    return {"monitor": "Feature drift: pre_score PSI (Jan-Jun vs Jul onward)", "value": round(v, 3), "threshold": threshold, "triggered": v >= threshold,
            "detail": "PSI > 0.2 = significant shift", "action": "Retrain / recalibrate scoring rules" if v >= threshold else "None"}


def emerging_terms(silvers):
    terms = sorted({t for s in silvers.values() for t in s["parsed"].get("emerging_terms", [])})
    return {"monitor": "New technology terms not in skill taxonomy", "value": len(terms), "threshold": 1, "triggered": bool(terms), "detail": f"terms: {terms}",
            "action": "Add terms to taxonomy, map to catalogue modules (or commission new module)" if terms else "None"}


def metrics(plans, gates, history):
    mods = [m for p in plans.values() for m in p["modules"]]
    relevant = sum(1 for m in mods if m["closes_gaps"] or m["priority"] == "must_have")
    gaps = sum(len(p["gaps"]) for p in plans.values())
    unc = sum(len(p["uncovered_skills"]) for p in plans.values())
    clarity = sum(1 for m in mods if all(m["evaluation"].get(k) for k in ("task", "criteria", "pass_threshold", "reviewer")))
    ev = query("oltp", "SELECT latency_ms FROM events")
    lat = round(st.mean(e["latency_ms"] for e in ev), 1) if ev else None
    lift = round(st.mean(float(r["post_score"]) - float(r["pre_score"]) for r in history), 1)
    from .features import parity
    par = min(x["parity_ratio (min/max)"] for x in parity(history)["summary"])
    pv = query("oltp", "SELECT * FROM plans")
    aud = round(100 * sum(1 for r in pv if r["run_id"] and r["dataset_hash"] and r["feature_version"] and r["rules_version"]) / max(1, len(pv)))
    injected_bad = [e for e in gates if e == "E4001"]
    return [
        {"layer": "Business", "metric": "Plan relevance (modules tied to a gap or mandatory)", "value": f"{round(100*relevant/max(1,len(mods)))}%", "target": ">= 90%"},
        {"layer": "Business", "metric": "Gap coverage by plans", "value": f"{round(100*(gaps-unc)/max(1,gaps))}%", "target": ">= 95%"},
        {"layer": "Business", "metric": "Skill lift after training (history, points)", "value": f"{lift}", "target": ">= 15"},
        {"layer": "ML/AI", "metric": "Rubric clarity (modules with task, criteria, threshold, reviewer)", "value": f"{round(100*clarity/max(1,len(mods)))}%", "target": "100%"},
        {"layer": "ML/AI", "metric": "Quality-gate catch rate on injected malformed record", "value": "100%" if gates.get("E4001", {}).get("status") == "quarantined" else "0%", "target": "100%"},
        {"layer": "ML/AI", "metric": "False quarantines on valid records", "value": str(sum(1 for e, g in gates.items() if e != "E4001" and g["status"] == "quarantined")), "target": "0"},
        {"layer": "NFR", "metric": "Schedule-update latency (mean, ms)", "value": f"{lat}" if lat is not None else "n/a (apply an event)", "target": "< 1000 ms"},
        {"layer": "NFR", "metric": "Fairness parity ratio (min over shift/leave groups)", "value": f"{par:.3f}", "target": ">= 0.80"},
        {"layer": "NFR", "metric": "Auditability (plan versions with full lineage)", "value": f"{aud}%", "target": "100%"},
    ]
