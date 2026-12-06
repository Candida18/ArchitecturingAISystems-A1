"""Stage 1 and 3: multi-source ingestion into Bronze, then parsing/reconciliation into Silver with provenance."""
import json, re
from .common import (BRONZE, SILVER, QUARANTINE, RAW, STORE, PARSER_VERSION, audit, retry, sha, now, load_raw, d)
from .vectorstore import VectorStore

SOURCES = {
    "employee_profiles": ("employees.json", "Employee and role profiles"),
    "jd_catalog": ("jd_catalog.json", "Employee and role profiles"),
    "learning_catalog": ("learning_catalog.json", "Learning and rubric catalogues"),
    "hrms_calendar": ("hrms_calendar.json", "Schedule and workload signals"),
    "adhoc_documents": ("adhoc_documents.json", "Ad-hoc documents (KT, transcripts)"),
    "training_history": ("training_history.csv", "Learning outcomes history"),
}
_FAIL_ONCE = set()  # simulates a transient outage (first HRMS call times out)


def _loader(name, simulate):
    def fn():
        if simulate and name == "hrms_calendar" and name not in _FAIL_ONCE:
            _FAIL_ONCE.add(name)
            raise ConnectionError("HRMS feed timeout (simulated transient failure)")
        return load_raw(SOURCES[name][0])
    return fn


def ingest_all(run_id, simulate_failures=True):
    """Load every source with retries and write the raw envelope to Bronze. Optional feeds degrade gracefully."""
    _FAIL_ONCE.clear()
    out, status = {}, []
    for name, (fname, cat) in SOURCES.items():
        try:
            payload, attempts = retry(_loader(name, simulate_failures), "ingest", name)
            env = {"source": name, "category": cat, "ingested_at": now(), "run_id": run_id, "checksum": sha(payload),
                   "record_count": len(payload) if isinstance(payload, (list, dict)) else 1, "payload": payload}
            (BRONZE / f"{name}.json").write_text(json.dumps(env, indent=1))
            out[name] = payload
            status.append({"source": name, "category": cat, "status": "ok", "attempts": attempts, "records": env["record_count"], "checksum": env["checksum"][:12]})
            audit("ingest", "bronze_write", "ok", source=name, records=env["record_count"], checksum=env["checksum"][:12])
        except Exception as e:  # noqa: BLE001
            status.append({"source": name, "category": cat, "status": "failed", "attempts": 3, "records": 0, "checksum": ""})
            audit("ingest", "source_unavailable", "failed", source=name, error=str(e))
    # optional live feed: sprint / PoC milestone API. Always unreachable here -> demonstrates retry exhaustion + fallback.
    def sprint_api():
        raise ConnectionError("sprint/PoC milestone API unreachable (simulated permanent failure)")
    if simulate_failures:
        try:
            retry(sprint_api, "ingest", "sprint_poc_calendar_api")
        except Exception:  # noqa: BLE001
            status.append({"source": "sprint_poc_calendar_api", "category": "Schedule and workload signals", "status": "degraded (fallback: brief milestones)", "attempts": 3, "records": 0, "checksum": ""})
            audit("ingest", "fallback", "warn", source="sprint_poc_calendar_api", fallback="use milestones embedded in assignment brief")
    return out, status


def validate_catalogs(jd_cat, lc):
    """Gate for reference data: rubric templates referenced by modules must exist and be current."""
    tpl = {t["template_id"]: t for t in lc["rubric_templates"]}
    issues = []
    for m in lc["modules"]:
        t = tpl.get(m["eval"]["template_id"])
        if not t:
            issues.append(f"{m['module_id']}: unknown rubric template")
        elif t["version"] != m["eval"]["template_version"] or t["status"] != "current":
            issues.append(f"{m['module_id']}: outdated rubric {m['eval']['template_version']} (latest {t['version']})")
        for p in m["prerequisites"]:
            if p not in {x["module_id"] for x in lc["modules"]}:
                issues.append(f"{m['module_id']}: unknown prerequisite {p}")
    audit("quality", "catalog_validation", "ok" if not issues else "failed", issues=issues)
    return issues


# ------------------------------------------------------------------ silver parsing
def skills_in(text, taxonomy):
    t = text.lower()
    return [s for s, kws in taxonomy.items() if any(re.search(r"\b" + re.escape(k), t) for k in kws)]


def build_vector_store(jds, lc):
    docs = []
    for j in jds:
        if j["status"] == "current":
            docs += [{"doc_id": f"{j['jd_id']}#{i+1}", "kind": "jd", "jd_id": j["jd_id"], "title": j["title"], "text": r} for i, r in enumerate(j["responsibilities"])]
    docs += [{"doc_id": t["template_id"], "kind": "rubric", "title": t["type"], "text": t["type"] + " " + " ".join(c["name"] for c in t["criteria"])} for t in lc["rubric_templates"]]
    docs += [dict(g) for g in lc["poc_guides"]]
    vs = VectorStore(docs); vs.save(STORE / "vector_index.json")
    return vs


def to_silver(rec, jd_by, taxonomy, vs, adhoc, unsaid_default=2):
    """Normalise a gate-passed (and PII-masked) record: required levels, effective skills, evidence and reconciled unsaid notes."""
    track = rec["track"]
    ev = {}  # skill -> evidence list (with provenance)

    def add(skill, source, ref, text, kind="evidence"):
        ev.setdefault(skill, []).append({"source": source, "ref": ref, "snippet": text[:160], "kind": kind, "confidence": 0.8})

    parsed = {"parser_version": PARSER_VERSION, "unsaid": [], "adhoc": []}
    if track == "onboarding":
        jd = jd_by[(rec["jd_id"], rec["jd_version"])]
        required = dict(jd["skills"])
        have = dict(rec["resume"]["skills"])
        for s in skills_in(rec["resume"]["text"], taxonomy):
            add(s, "resume", "resume.text", rec["resume"]["text"], "strength")
        fb = rec["interview_feedback"]
        for i, t in enumerate(fb["positives"]):
            for s in skills_in(t, taxonomy):
                add(s, "interview", f"positive#{i+1}", t, "strength")
        for i, g in enumerate(fb["gaps"]):
            for s in skills_in(g["text"], taxonomy):
                add(s, "interview", f"gap#{i+1}", g["text"], "gap")
                if g["severity"] >= 2:  # interview-observed weakness overrides self-declared level
                    have[s] = max(0, have.get(s, 0) - (g["severity"] - 1))
        jd_skills = set(jd["skills"])
        for n in rec.get("week1_unsaid_notes", []):
            sk = skills_in(n["text"], taxonomy)
            delta = [s for s in sk if s not in jd_skills]
            sim = vs.query(n["text"], k=1, kind="jd", meta={"jd_id": rec["jd_id"]})
            status = "unclassified" if not sk else ("unsaid_delta" if delta else "covered_by_jd")
            parsed["unsaid"].append({"note_id": n["note_id"], "text": n["text"], "skills": sk, "delta_skills": delta, "status": status,
                                     "nearest_jd_responsibility": sim[0][1]["doc_id"] if sim else None, "similarity": sim[0][0] if sim else 0.0,
                                     "provenance": {"source": "week1_unsaid_notes", "author": n.get("author"), "date": n["date"], "parser": PARSER_VERSION},
                                     "action": {"unclassified": "route to L&D partner review (informal norm)", "unsaid_delta": "add responsibility delta to plan",
                                                "covered_by_jd": "already formalised in JD"}[status]})
            for s in delta:
                required[s] = max(required.get(s, 0), unsaid_default)
                add(s, "week1_unsaid", n["note_id"], n["text"], "unsaid")
            for s in sk:
                if s not in delta:
                    add(s, "week1_unsaid", n["note_id"], n["text"], "unsaid_confirms_jd")
        parsed["jd_title"] = jd["title"]
    elif track == "promotion":
        jd = jd_by[(rec["target_jd"]["jd_id"], rec["target_jd"]["jd_version"])]
        required, have = dict(jd["skills"]), dict(rec["current_skills"])
        for x in rec["feedback_360"]:
            for i, t in enumerate(x["improvements"]):
                for s in skills_in(t, taxonomy):
                    add(s, f"360:{x['source']}", f"improvement#{i+1}", t, "gap")
            for t in x["strengths"]:
                for s in skills_in(t, taxonomy):
                    add(s, f"360:{x['source']}", "strength", t, "strength")
        for a in rec["appraisals"]:
            for s in skills_in(a["summary"], taxonomy):
                add(s, f"appraisal:{a['cycle']}", "summary", a["summary"], "strength" if a["rating"] >= 4 else "gap")
        parsed["jd_title"] = jd["title"]
    else:  # assignment
        br = rec["assignment_brief"]
        required, have = dict(br["target_skills"]), dict(rec["current_skills"])
        for s in skills_in(br["text"], taxonomy):
            add(s, "assignment_brief", "brief.text", br["text"], "gap" if have.get(s, 0) < required.get(s, 0) else "strength")
        parsed["jd_title"] = br["title"]
        parsed["emerging_terms"] = [t for t in br.get("mentioned_tools", []) if not skills_in(t, taxonomy)]
    for doc in adhoc:
        sk = skills_in(doc["text"], taxonomy)
        parsed["adhoc"].append({"doc_id": doc["doc_id"], "type": doc["type"], "title": doc["title"], "skills": sk, "date": doc["date"]})
        for s in sk:
            if s in required:
                add(s, f"adhoc:{doc['type']}", doc["doc_id"], doc["text"], "evidence")
    parsed.update({"required": required, "skills_effective": have, "evidence": {s: e for s, e in ev.items() if s in required}})
    silver = {k: v for k, v in rec.items()}
    silver["parsed"] = parsed
    silver["silver_written_at"] = now()
    (SILVER / f"{rec['entity_id']}.json").write_text(json.dumps(silver, indent=1))
    audit("silver", "record_written", "ok", entity=rec["entity_id"], required_skills=len(required), unsaid=len(parsed["unsaid"]))
    return silver
