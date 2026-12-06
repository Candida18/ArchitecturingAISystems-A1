"""Stage 2: validation / quality gates, PII scanning + masking, quarantine routing, RBAC (DPDP aligned)."""
import copy, re
from datetime import date

PII = {  # order matters: government IDs first so phone regex cannot eat parts of them
    "aadhaar": re.compile(r"(?<!\d)\d{4}[\s-]\d{4}[\s-]\d{4}(?!\d)"),
    "pan": re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "phone": re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"),
}
SENSITIVE = {"aadhaar", "pan"}  # must never appear in L&D data -> hard fail
REQUIRED = {
    "base": ["entity_id", "name", "track", "consent"],
    "onboarding": ["jd_id", "jd_version", "resume", "interview_feedback", "joining_date", "plan_start"],
    "promotion": ["current_jd", "target_jd", "appraisals", "feedback_360", "current_skills", "plan_start"],
    "assignment": ["current_skills", "assignment_brief", "plan_start"],
}
VERDICT_POS, VERDICT_NEG = ("hire", "recommend", "select"), ("reject", "do not proceed", "not suitable")


def mask_text(text):
    found = {}
    for kind, rx in PII.items():
        text, n = rx.subn(f"[{kind.upper()}_MASKED]", text)
        if n:
            found[kind] = found.get(kind, 0) + n
    return text, found


def mask_obj(obj, path="", findings=None):
    """Recursively mask PII in every string. Returns (masked_copy, findings)."""
    findings = [] if findings is None else findings
    if isinstance(obj, str):
        t, f = mask_text(obj)
        for k, n in f.items():
            findings.append({"path": path, "type": k, "count": n})
        return t, findings
    if isinstance(obj, dict):
        return {k: mask_obj(v, f"{path}.{k}" if path else k, findings)[0] for k, v in obj.items()}, findings
    if isinstance(obj, list):
        return [mask_obj(v, f"{path}[{i}]", findings)[0] for i, v in enumerate(obj)], findings
    return obj, findings


def _dt(s):
    try:
        return date.fromisoformat(s)
    except Exception:  # noqa: BLE001
        return None


def run_gates(rec, ctx):
    """ctx: {'jd_versions': {(jd_id, ver): status}, 'jd_latest': {jd_id: ver}, 'hrms': {...}}"""
    checks = []

    def add(name, status, detail):
        checks.append({"check": name, "status": status, "detail": detail})

    track = rec.get("track")
    # 1 schema
    need = REQUIRED["base"] + REQUIRED.get(track, [])
    missing_keys = [k for k in need if k not in rec]
    bad_types = [k for k in ("resume", "interview_feedback", "assignment_brief", "consent") if k in rec and not isinstance(rec[k], dict)]
    if track not in ("onboarding", "promotion", "assignment"):
        add("Schema and types", "FAIL", f"unknown track '{track}'")
    elif missing_keys or bad_types:
        add("Schema and types", "FAIL", f"missing keys: {missing_keys}; wrong types: {bad_types}")
    else:
        add("Schema and types", "PASS", f"{len(need)} required keys present for track '{track}'")
    # 2 mandatory values
    empty = [k for k in need if k in rec and rec[k] in (None, "", [], {})]
    add("Mandatory fields", "FAIL" if empty else "PASS", f"empty mandatory fields: {empty}" if empty else "all mandatory values populated")
    # 3 JD / rubric versions
    refs = []
    if track == "onboarding":
        refs = [(rec.get("jd_id"), rec.get("jd_version"))]
    elif track == "promotion":
        refs = [(x.get("jd_id"), x.get("jd_version")) for x in (rec.get("current_jd") or {}, rec.get("target_jd") or {})]
    problems = []
    for jid, ver in refs:
        if not ver:
            problems.append(f"{jid}: version missing")
        elif (jid, ver) not in ctx["jd_versions"]:
            problems.append(f"{jid} v{ver}: unknown version")
        elif ctx["jd_versions"][(jid, ver)] != "current":
            problems.append(f"{jid} v{ver}: deprecated (latest is v{ctx['jd_latest'].get(jid)})")
    add("JD / rubric version", "FAIL" if problems else "PASS", "; ".join(problems) if problems else "JD versions are current")
    # 4 value ranges and dates
    rng = []
    skills = {}
    skills.update((rec.get("resume") or {}).get("skills", {}) if isinstance(rec.get("resume"), dict) else {})
    skills.update(rec.get("current_skills") or {})
    rng += [f"skill '{k}' level {v} outside 0-5" for k, v in skills.items() if not isinstance(v, (int, float)) or not 0 <= v <= 5]
    for a in rec.get("appraisals") or []:
        if not 1 <= a.get("rating", 0) <= 5:
            rng.append(f"appraisal {a.get('cycle')} rating {a.get('rating')} outside 1-5")
    hrs = rec.get("weekly_study_hours_requested")
    if hrs is not None and not 0 <= hrs <= 20:
        rng.append(f"weekly_study_hours_requested {hrs} outside 0-20")
    for k in ("joining_date", "plan_start"):
        if k in rec and rec[k] and not _dt(rec[k]):
            rng.append(f"{k} is not an ISO date")
    br = rec.get("assignment_brief")
    if isinstance(br, dict) and _dt(br.get("start") or "") and _dt(br.get("deadline") or "") and _dt(br["deadline"]) <= _dt(br["start"]):
        rng.append("assignment deadline is not after start")
    add("Value ranges and dates", "FAIL" if rng else "PASS", "; ".join(rng) if rng else "all values within allowed ranges")
    # 5 feedback / date consistency
    conf = []
    fb = rec.get("interview_feedback") if isinstance(rec.get("interview_feedback"), dict) else {}
    v = str(fb.get("verdict", "")).lower()
    if any(p in v for p in VERDICT_POS) and any(n in v for n in VERDICT_NEG):
        conf.append(f"interview verdict is contradictory: '{fb.get('verdict')}'")
    jd, iv = _dt(rec.get("joining_date") or ""), _dt(fb.get("date") or "")
    if jd and iv and iv > jd:
        conf.append(f"interview date {iv} is after joining date {jd}")
    for n in rec.get("week1_unsaid_notes") or []:
        nd = _dt(n.get("date") or "")
        if jd and nd and nd < jd:
            conf.append(f"Week-1 note {n.get('note_id')} dated {nd} is before joining date {jd}")
    add("Feedback consistency", "FAIL" if conf else "PASS", "; ".join(conf) if conf else "feedback and dates are consistent")
    # 6 schedule feed
    cal = ctx["hrms"].get(rec.get("entity_id"))
    if not cal or "weekly_learning_hours" not in cal:
        add("Schedule feed (HRMS)", "FAIL", "no HRMS calendar / capacity feed for this employee")
    else:
        add("Schedule feed (HRMS)", "PASS", f"{cal['weekly_learning_hours']} h/week, {len(cal.get('leave_windows', []))} leave and {len(cal.get('high_load_windows', []))} high-load windows")
    # 7 DPDP consent
    c = rec.get("consent")
    add("DPDP consent and purpose", "PASS" if isinstance(c, dict) and c.get("purpose") and c.get("given_on") else "FAIL",
        "purpose and consent date recorded" if isinstance(c, dict) and c.get("purpose") and c.get("given_on") else "consent or purpose missing")
    # 8 PII
    _, findings = mask_obj(rec)
    kinds = {}
    for f in findings:
        kinds[f["type"]] = kinds.get(f["type"], 0) + f["count"]
    sens = {k: n for k, n in kinds.items() if k in SENSITIVE}
    if sens:
        add("PII scan", "FAIL", f"sensitive government IDs exposed {sens}; other PII {({k: n for k, n in kinds.items() if k not in SENSITIVE})}")
    elif kinds:
        add("PII scan", "WARN", f"{sum(kinds.values())} PII items found and masked {kinds}")
    else:
        add("PII scan", "PASS", "no PII detected")
    n_fail = sum(c["status"] == "FAIL" for c in checks)
    n_warn = sum(c["status"] == "WARN" for c in checks)
    return {"entity_id": rec.get("entity_id"), "status": "quarantined" if n_fail else "passed", "checks": checks,
            "n_fail": n_fail, "n_warn": n_warn, "pii_findings": findings}


def fallback_for(modules):
    return {"queue": "L&D partner manual-review queue", "notified": ["L&D partner", "reporting manager"],
            "action": "No personalised plan generated; no features computed; record frozen until corrected and resubmitted.",
            "baseline_modules": [m["module_id"] + " " + m["title"] for m in modules if m.get("mandatory")]}


# ---------------------------- RBAC -------------------------------------------------
ROLES = ["Employee", "Manager", "L&D Partner", "SME Assessor"]
FIELD_ACCESS = {
    "resume": {"Employee", "Manager", "L&D Partner"},
    "interview_feedback": {"Manager", "L&D Partner"},
    "week1_unsaid_notes": {"Employee", "Manager", "L&D Partner"},
    "appraisals": {"Employee", "Manager", "L&D Partner"},
    "project_history": {"Employee", "Manager", "L&D Partner"},
    "feedback_360": {"Manager", "L&D Partner"},
    "promotion_committee_note": {"L&D Partner"},
    "consent": {"L&D Partner"},
    "assignment_brief": set(ROLES),
    "current_skills": {"Employee", "Manager", "L&D Partner"},
    "gender": {"L&D Partner"},
    "shift_type": {"Employee", "L&D Partner"},
}
OPEN_FIELDS = {"entity_id", "name", "track", "manager", "jd_id", "jd_version", "current_jd", "target_jd", "plan_start", "joining_date",
               "weekly_study_hours_requested", "current_stack"}


def apply_rbac(rec, role):
    out = {}
    for k, v in rec.items():
        if k in OPEN_FIELDS or role in FIELD_ACCESS.get(k, set()):
            out[k] = copy.deepcopy(v)
        else:
            out[k] = f"[restricted for {role}]"
    return out
