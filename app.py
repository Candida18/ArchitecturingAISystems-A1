"""AI-enabled L&D platform: Competency Development, Onboarding and Career Progression (Streamlit prototype).
Run:  streamlit run app.py
"""
import json, re, runpy, sys
from datetime import date, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
if not (ROOT / "data" / "raw" / "employees.json").exists():
    runpy.run_path(str(ROOT / "data" / "generate_dataset.py"), run_name="__main__")

from pipeline import orchestrator as orch, quality, features, monitoring, ingest
from pipeline.common import STORE, BRONZE, SILVER, QUARANTINE, AS_OF_DEFAULT, CTX, read_audit, query, load_raw, d
from pipeline.vectorstore import VectorStore

st.set_page_config(page_title="AI L&D Platform", layout="wide", page_icon="🎓")

CASES = {"E1001": "Case 1 · New hire", "E2001": "Case 2 · Promotion", "E3001": "Case 3 · PoC / stack shift", "E4001": "Case 4 · Malformed record"}
TRACK_NAMES = {"onboarding": "New-hire onboarding", "promotion": "Internal promotion", "assignment": "Work-stack / PoC shift"}


# ------------------------------------------------------------------ helpers
def safe_latest():
    try:
        return orch.latest_run()
    except Exception:  # noqa: BLE001
        return None


def run_pipeline(simulate=True):
    with st.spinner("Running pipeline: ingest, quality gates, silver, features, plans..."):
        st.session_state["run_info"] = orch.run_pipeline(simulate_failures=simulate)
    st.session_state.pop("last_event", None)


def colour(v):
    return {"PASS": "background-color:#d6f0d9;color:#14532d", "FAIL": "background-color:#fbd5d5;color:#7f1d1d", "WARN": "background-color:#fdebc8;color:#7a4b00"}.get(v, "")


def styled(df, col):
    s = df.style
    return (getattr(s, "map", None) or s.applymap)(colour, subset=[col])


def get_gate(eid, run_id):
    r = query("warehouse", "SELECT result_json FROM fact_quality WHERE run_id=? AND entity_id=?", (run_id, eid))
    g = json.loads(r[0]["result_json"]) if r else None
    if g is None:
        return None
    qf, sf = QUARANTINE / f"{eid}.json", SILVER / f"{eid}.json"
    if qf.exists():
        j = json.loads(qf.read_text()); g["fallback"] = j["gate"].get("fallback"); g["masked_record"] = j["record_masked"]
    elif sf.exists():
        g["masked_record"] = {k: v for k, v in json.loads(sf.read_text()).items() if k not in ("parsed", "silver_written_at")}
    return g


def gantt(sched, title, domain=None):
    df = pd.DataFrame(sched["modules"])
    df["start_dt"], df["end_dt"], df["eval_dt"] = pd.to_datetime(df["start"]), pd.to_datetime(df["end"]) + pd.Timedelta(days=1), pd.to_datetime(df["eval_date"])
    x = alt.X("start_dt:T", title=None, scale=alt.Scale(domain=domain) if domain else alt.Undefined)
    base = alt.Chart(df).encode(y=alt.Y("title:N", sort=list(df["title"]), title=None))
    bars = base.mark_bar(cornerRadius=3, color="#5B8DEF").encode(x=x, x2="end_dt:T", tooltip=["title", "start", "end", "hours"])
    marks = base.mark_point(shape="diamond", size=110, filled=True, color="#E4572E").encode(x=alt.X("eval_dt:T", title=None), tooltip=["title", "eval_date"])
    layers = [bars, marks]
    if sched.get("deadline"):
        layers.append(alt.Chart(pd.DataFrame({"d": [pd.to_datetime(sched["deadline"])]})).mark_rule(color="#C0392B", strokeDash=[5, 4], size=2).encode(x="d:T"))
    return alt.layer(*layers).properties(title=title, width="container", height=28 * len(df) + 50)


def plan_table(plan, sched):
    by = {r["module_id"]: r for r in sched["modules"]}
    return pd.DataFrame([{"#": m["order"], "Module": m["title"], "Priority": m["priority"], "Hours": m["hours"], "Prerequisites": ", ".join(m["prerequisites"]) or "-",
                          "Start": by[m["module_id"]]["start"], "End": by[m["module_id"]]["end"], "Evaluation": m["evaluation"]["type"],
                          "Pass %": m["evaluation"]["pass_threshold"], "Reviewer": m["evaluation"]["reviewer"], "Eval date": by[m["module_id"]]["eval_date"]} for m in plan["modules"]])


# ------------------------------------------------------------------ bootstrap
if safe_latest() is None or not (STORE / "silver").exists():
    run_pipeline()
run = safe_latest()
CTX["run_id"] = run["run_id"]
RAWEMP = {e["entity_id"]: e for e in load_raw("employees.json")}
HISTORY = load_raw("training_history.csv")
JDS = load_raw("jd_catalog.json")["jds"]
LC = load_raw("learning_catalog.json")
HRMS = load_raw("hrms_calendar.json")
AUTH = [e for e in load_raw("schedule_events.json")]

# ------------------------------------------------------------------ sidebar
st.sidebar.title("AI L&D Platform")
st.sidebar.caption("Competency development, onboarding and career progression")
role = st.sidebar.selectbox("Viewing as (RBAC)", quality.ROLES, help="Field-level visibility changes with the role, in line with DPDP purpose limitation.")
eid = st.sidebar.selectbox("Employee case", list(CASES), format_func=lambda e: f"{CASES[e]} ({RAWEMP[e]['name']})")
sim = st.sidebar.checkbox("Simulate feed failures on re-run", value=True, help="Transient HRMS timeout (retried) and an unreachable sprint API (fallback).")
if st.sidebar.button("Re-run full pipeline / reset demo"):
    run_pipeline(sim); st.rerun()
st.sidebar.divider()
st.sidebar.markdown(f"**Run** `{run['run_id']}`  \n**Status** {run['status']}  \n**Dataset hash** `{run['dataset_hash']}`  \n**Feature version** `{run['feature_version']}`  \n**Rules version** `{run['rules_version']}`")
st.sidebar.caption(f"Pipeline as-of date: {AS_OF_DEFAULT.isoformat()}")

gate = get_gate(eid, run["run_id"])
cur = orch.active_plan(eid)
tabs = st.tabs(["1 · CONOPS", "2 · Ingestion and storage", "3 · Quality gates", "4 · Feature store", "5 · Plan and evaluation", "6 · Schedule events", "7 · Governance and ops"])

# ------------------------------------------------------------------ 1 CONOPS
with tabs[0]:
    st.header("Concept of operations")
    st.markdown("**AI recommends and drafts; humans review and approve.** The system never auto-approves a promotion, fails a probation, or changes pay or grade.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Personas")
        st.table(pd.DataFrame([
            {"Persona": "Employee", "Does": "Views own plan, timeline and rubrics; accepts or flags schedule changes"},
            {"Persona": "Manager (reporting, hiring or PoC)", "Does": "Reviews and approves plans; sees interview and 360 summaries; sees capacity as aggregates only"},
            {"Persona": "L&D partner", "Does": "Owns catalogue, quarantine queue, drift alerts; sees committee inputs"},
            {"Persona": "SME assessor", "Does": "Scores module evaluations against the rubric and signs off; sees task and rubric only"}]))
        st.subheader("Must-not-do boundaries")
        st.markdown("- No automated promotion, probation or compensation decision\n- No scoring on shift pattern, leave, gender or other protected attributes\n- No plan generated from quarantined or unversioned data\n- No raw PII or government IDs outside the restricted Bronze zone\n- No use of post-training scores or future outcomes in offline training")
    with c2:
        st.subheader("Run modes")
        st.table(pd.DataFrame([
            {"Mode": "Batch", "Trigger": "Pre-joining prep, periodic promotion sweeps", "Entry point": "orchestrator.run_pipeline()"},
            {"Mode": "On-demand", "Trigger": "Plan after Week-1 check-in, promotion nomination, PoC tagging", "Entry point": "Sidebar re-run / plan generation"},
            {"Mode": "Event-driven", "Trigger": "Release crunch, leave, PoC deadline shift", "Entry point": "orchestrator.handle_event()"}]))
        st.subheader("Data source map")
        st.table(pd.DataFrame([
            {"Type": "Structured", "Sources": "JDs and skill matrices, HRMS leave and shift logs, sprint and PoC calendars, rubric catalogue"},
            {"Type": "Unstructured", "Sources": "Resumes, interview feedback, Week-1 unsaid notes, appraisals, 360 notes, PoC briefs, KT docs, transcripts"}]))
    st.subheader("Architecture")
    st.graphviz_chart("""digraph G { rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#EEF2FF", fontname="Helvetica", fontsize=11];
      SRC [label="Sources\\nprofiles, JDs, catalogue,\\nHRMS, ad-hoc docs"]; ING [label="Ingestion\\nretries + audit log"]; BR [label="Bronze\\nraw + checksum", fillcolor="#F5E6CC"];
      QG [label="Quality gates\\nschema, versions, PII", fillcolor="#FDE2E2"]; QU [label="Quarantine\\n+ fallback queue", fillcolor="#FDE2E2"]; SI [label="Silver\\nmasked, parsed,\\nprovenance", fillcolor="#E3E3E3"];
      FS [label="Feature store\\noffline (OLAP) + online (OLTP)", fillcolor="#DDF3E4"]; VS [label="Vector store\\nJDs, rubrics, guides", fillcolor="#DDF3E4"];
      PL [label="Plan + rubric engine\\nprerequisite-aware", fillcolor="#DDF3E4"]; OL [label="OLTP\\nactive plans + versions", fillcolor="#E5E0F7"]; EV [label="Event listener\\nschedule recalculation", fillcolor="#E5E0F7"];
      HU [label="Human review\\nmanager / SME", fillcolor="#FFF3C4"];
      SRC -> ING -> BR -> QG; QG -> QU [label="fail", fontsize=9]; QG -> SI [label="pass", fontsize=9]; SI -> FS; SI -> VS; FS -> PL; VS -> PL; PL -> OL; OL -> HU; HU -> OL [label="approve", fontsize=9]; EV -> OL [label="v+1 diff", fontsize=9]; SRC -> EV [style=dashed, label="calendar events", fontsize=9]; }""")
    st.subheader("Success metrics")
    plans = {e: orch.active_plan(e)["plan"] for e in CASES if orch.active_plan(e)}
    gates_all = {e: get_gate(e, run["run_id"]) for e in CASES}
    st.table(pd.DataFrame(monitoring.metrics(plans, gates_all, HISTORY)))

# ------------------------------------------------------------------ 2 Ingestion
with tabs[1]:
    st.header("Data ingestion and multi-layer storage")
    st.subheader("Source status (latest run)")
    st.dataframe(pd.DataFrame(json.loads(run["summary_json"]).get("sources", [])), hide_index=True)
    st.caption("`hrms_calendar` fails once and succeeds on retry (exponential backoff). `sprint_poc_calendar_api` exhausts retries and degrades to the milestones embedded in the PoC brief.")
    inv = [
        {"Layer": "Bronze (raw)", "Store": "storage/bronze/*.json", "Contents": f"{len(list(BRONZE.glob('*.json')))} raw envelopes with checksum, run id and ingest time"},
        {"Layer": "Silver (cleansed)", "Store": "storage/silver/*.json", "Contents": f"{len(list(SILVER.glob('*.json')))} masked, parsed records with provenance"},
        {"Layer": "Quarantine", "Store": "storage/quarantine/*.json", "Contents": f"{len(list(QUARANTINE.glob('*.json')))} records failed validation (masked copy only)"},
        {"Layer": "OLAP warehouse", "Store": "storage/warehouse.db", "Contents": ", ".join(f"{t}: {query('warehouse', f'SELECT COUNT(*) n FROM {t}')[0]['n']}" for t in ("feature_offline", "fact_quality", "fact_plan_module"))},
        {"Layer": "Vector / document store", "Store": "storage/vector_index.json", "Contents": f"{len(VectorStore.load(STORE / 'vector_index.json').docs)} docs (JD responsibilities, rubrics, PoC guides)"},
        {"Layer": "OLTP (operational)", "Store": "storage/oltp.db", "Contents": ", ".join(f"{t}: {query('oltp', f'SELECT COUNT(*) n FROM {t}')[0]['n']}" for t in ("plans", "feature_online", "events", "runs"))}]
    st.subheader("Storage layers")
    st.table(pd.DataFrame(inv))
    st.subheader("Unstructured parsing and reconciliation")
    sf = SILVER / f"{eid}.json"
    if sf.exists():
        s = json.loads(sf.read_text()); p = s["parsed"]
        if p["unsaid"]:
            st.markdown("**Week-1 unsaid notes reconciled against the formal JD** (skill match via taxonomy, nearest JD responsibility via vector store)")
            st.dataframe(pd.DataFrame([{"Note": u["note_id"], "Text": u["text"], "Skills": ", ".join(u["skills"]), "Outside JD": ", ".join(u["delta_skills"]), "Status": u["status"], "Nearest JD line": u["nearest_jd_responsibility"],
                                        "Similarity": u["similarity"], "Action": u["action"], "Provenance": f"{u['provenance']['source']} · {u['provenance']['author']} · {u['provenance']['date']} · {u['provenance']['parser']}"} for u in p["unsaid"]]), hide_index=True)
        if p["adhoc"]:
            st.markdown("**Ad-hoc documents**"); st.dataframe(pd.DataFrame(p["adhoc"]), hide_index=True)
        if s["track"] == "assignment":
            st.markdown(f"**PoC brief** current stack `{', '.join(s['current_stack'])}` → target `{s['assignment_brief']['target_platform']}`")
            if p.get("emerging_terms"):
                st.warning(f"Emerging terms not in taxonomy: {p['emerging_terms']} (flagged for L&D review)")
        st.markdown("**Required vs effective skill levels (with evidence count)**")
        st.dataframe(pd.DataFrame([{"Skill": k, "Required": v, "Effective": p["skills_effective"].get(k, 0), "Evidence items": len(p["evidence"].get(k, []))} for k, v in p["required"].items()]), hide_index=True)
    else:
        st.info("This record was quarantined, so nothing was parsed into Silver.")
    q = st.text_input("Vector store search (JDs, rubrics, PoC guides)", "kafka consumer lag deployment on kubernetes")
    if q:
        vs = VectorStore.load(STORE / "vector_index.json")
        st.dataframe(pd.DataFrame([{"score": sc, "doc": x["doc_id"], "kind": x["kind"], "title": x.get("title"), "text": x["text"][:140]} for sc, x in vs.query(q, k=4)]), hide_index=True)
    st.subheader("Structured audit log")
    aud = pd.DataFrame(read_audit(run["run_id"]))
    if not aud.empty:
        f1, f2 = st.columns(2)
        sel_s = f1.multiselect("Stage", sorted(aud["stage"].unique()), default=["ingest"])
        sel_t = f2.multiselect("Status", sorted(aud["status"].unique()), default=sorted(aud["status"].unique()))
        a = aud[aud["stage"].isin(sel_s) & aud["status"].isin(sel_t)].copy()
        a["details"] = a["details"].astype(str)
        st.dataframe(a[["ts", "stage", "action", "status", "entity", "source", "details"]], hide_index=True)

# ------------------------------------------------------------------ 3 Quality gates
with tabs[2]:
    st.header("Quality gates, privacy scrubbing and RBAC")
    cols = st.columns(4)
    for col, e in zip(cols, CASES):
        g = get_gate(e, run["run_id"])
        col.metric(CASES[e], "Passed" if g["status"] == "passed" else "Quarantined", f"{g['n_fail']} fail · {g['n_warn']} warn", delta_color="off" if g["status"] == "passed" else "inverse")
    st.subheader(f"{CASES[eid]} · {RAWEMP[eid]['name']}")
    if gate["status"] == "quarantined":
        st.error(f"Quarantined: {gate['n_fail']} of {len(gate['checks'])} checks failed. No features computed, no plan generated.")
    else:
        st.success(f"Passed with {gate['n_warn']} warning(s). PII in free text was masked before Silver.")
    st.dataframe(styled(pd.DataFrame(gate["checks"]).rename(columns={"check": "Check", "status": "Result", "detail": "Detail"}), "Result"), hide_index=True)
    if gate.get("fallback"):
        fb = gate["fallback"]
        st.warning(f"**Fallback routing:** {fb['queue']} · notified: {', '.join(fb['notified'])}  \n{fb['action']}  \nBaseline mandatory modules (generic, not personalised): {', '.join(fb['baseline_modules'])}")
    if gate["pii_findings"]:
        st.markdown("**PII findings (location and type only; values are never displayed)**")
        st.dataframe(pd.DataFrame(gate["pii_findings"]), hide_index=True)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"**Record as visible to `{role}` (masked, field-level RBAC)**")
        st.json(quality.apply_rbac(gate["masked_record"], role), expanded=False)
    with c2:
        st.markdown("**Bronze payload (raw, unmasked)**")
        if role == "L&D Partner":
            st.json(RAWEMP[eid], expanded=False)
            st.caption("Restricted zone: access is limited to the L&D partner for investigation and is audited.")
        else:
            st.info("Restricted. Raw Bronze payloads (which may contain PII) are visible only to the L&D partner role.")
    st.subheader("Gate playground")
    st.caption("Edit the JSON and press the button to see the gates react. Pre-filled with the malformed Case 4 record; try fixing `jd_version` or removing the Aadhaar number.")
    txt = st.text_area("Record JSON", json.dumps(RAWEMP["E4001"], indent=2), height=260)
    if st.button("Run quality gates on this record"):
        try:
            rec = json.loads(txt)
            gctx = {"jd_versions": {(j["jd_id"], j["version"]): j["status"] for j in JDS}, "jd_latest": {j["jd_id"]: j["version"] for j in JDS if j["status"] == "current"}, "hrms": HRMS}
            res = quality.run_gates(rec, gctx)
            (st.error if res["status"] == "quarantined" else st.success)(f"Result: {res['status'].upper()} ({res['n_fail']} fail, {res['n_warn']} warn)")
            st.dataframe(styled(pd.DataFrame(res["checks"]), "status"), hide_index=True)
        except json.JSONDecodeError as ex:
            st.error(f"Invalid JSON: {ex}")
    st.subheader("DPDP and RBAC matrix")
    mat = pd.DataFrame({r: {f: ("yes" if r in roles else "-") for f, roles in quality.FIELD_ACCESS.items()} for r in quality.ROLES})
    st.dataframe(mat)

# ------------------------------------------------------------------ 4 Feature store
with tabs[3]:
    st.header("Unified feature store")
    sf = SILVER / f"{eid}.json"
    if not sf.exists():
        st.info("No features for a quarantined record: the gate prevents bad inputs from reaching the feature pipeline.")
    else:
        s = json.loads(sf.read_text()); cal = HRMS[eid]
        on, off = features.get_online(eid), features.get_offline(eid, AS_OF_DEFAULT)
        st.subheader(f"Feature values for {s['name']}")
        st.dataframe(pd.DataFrame([{"feature": k, "online (OLTP)": on.get(k), "offline (OLAP, as of)": off.get(k)} for k in on]), hide_index=True)
    st.subheader("Feature registry and metadata")
    st.dataframe(pd.DataFrame(features.FEATURE_DEFS).drop(columns=["inputs"]).rename(columns={"leakage": "leakage safeguard", "skew": "skew safeguard", "fairness": "fairness note"}), hide_index=True)
    st.caption(f"Registry version `{features.FEATURE_VERSION}`: derived from a hash of all definitions, so any formula change produces a new version. Online and offline both call `compute_features()`.")
    a, b, c = st.columns(3)
    with a:
        st.markdown("**Training-serving skew**")
        if sf.exists():
            stale = st.checkbox("Simulate stale HRMS snapshot at serving time")
            sk = features.skew_check(eid, s, cal, AS_OF_DEFAULT, stale)
            (st.success if sk["ok"] else st.error)("No skew between offline and online" if sk["ok"] else f"Skew detected in: {', '.join(sk['skewed'])}")
            with st.expander("Offline vs online comparison"):
                st.dataframe(pd.DataFrame(sk["rows"]), hide_index=True)
    with b:
        st.markdown("**Fairness (counterfactual)**")
        if sf.exists():
            cf = features.counterfactual_fairness(s, cal, AS_OF_DEFAULT)
            (st.success if cf["ok"] else st.error)("Score features unchanged when shift type and a 2-week leave are flipped" if cf["ok"] else "Score features moved: bias!")
            with st.expander("Counterfactual detail"):
                st.dataframe(pd.DataFrame(cf["rows"]), hide_index=True)
        st.caption("Leave and shifts change capacity and dates only; they never change fitment or readiness scores.")
    with c:
        st.markdown("**Input guard**")
        if features.assert_no_sensitive_inputs():
            st.success("No sensitive attribute is declared as a feature input")
        st.caption(f"Blocked inputs: {', '.join(sorted(features.SENSITIVE_ATTRS))}")
    st.subheader("Data leakage guard (point-in-time training frame)")
    l1, l2 = st.columns(2)
    cutoff = l1.date_input("Backtest as-of date", date(2026, 9, 30), min_value=date(2026, 3, 1), max_value=date(2026, 12, 31))
    leaky = l2.checkbox("Include a leaky column (`actual_hours`, only known after completion)")
    tf = features.build_training_frame(HISTORY, cutoff, include_leaky=leaky)
    (st.success if tf["ok"] else st.error)("Leakage checks passed" if tf["ok"] else "Leakage detected: " + "; ".join(tf["problems"]))
    st.caption(f"{len(tf['frame'])} labelled rows kept; {tf['dropped_future_rows']} rows dropped because their outcome is after the as-of date. Feature columns: {tf['feature_columns']}.")
    st.dataframe(pd.DataFrame(tf["frame"]).head(8), hide_index=True)
    st.subheader("Fairness parity on historical outcomes")
    par = features.parity(HISTORY)
    pc1, pc2 = st.columns(2)
    pc1.dataframe(pd.DataFrame(par["groups"]), hide_index=True)
    pc2.dataframe(pd.DataFrame(par["summary"]), hide_index=True)

# ------------------------------------------------------------------ 5 Plan and evaluation
with tabs[4]:
    st.header("Customised plan and evaluation criteria")
    if not cur:
        st.error("No plan: this record was quarantined by the quality gates.")
        if gate.get("fallback"):
            st.info("Fallback: " + gate["fallback"]["action"] + " Baseline modules: " + ", ".join(gate["fallback"]["baseline_modules"]))
    else:
        plan, sched = cur["plan"], cur["schedule"]
        st.markdown(f"**{plan['name']}** · {TRACK_NAMES[plan['track']]} · target: {plan['target']} · plan v{cur['version']} · status: **{cur['status']}**")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Modules", len(plan["modules"])); m2.metric("Total hours", plan["total_hours"])
        m3.metric("Final evaluation", sched["finish"]); m4.metric("Deadline", sched["deadline"] or "none (no hard date)", "AT RISK" if sched["at_risk"] else "on track", delta_color="inverse" if sched["at_risk"] else "normal")
        tbl = plan_table(plan, sched)
        if role == "SME Assessor":
            tbl = tbl[["#", "Module", "Evaluation", "Pass %", "Reviewer", "Eval date"]]
            st.caption("SME view: task, rubric and sign-off details only.")
        st.dataframe(tbl, hide_index=True)
        st.altair_chart(gantt(sched, "Learning timeline (bars) and evaluation checkpoints (diamonds)"))
        st.subheader("Why each module, and how it is evaluated")
        hidden = lambda t: role == "Employee" and (t.startswith("interview") or t.startswith("360"))
        for m in plan["modules"]:
            ev_ = m["evaluation"]
            with st.expander(f"{m['order']}. {m['title']} · {m['hours']} h · {m['priority'].replace('_', ' ')}"):
                if role != "SME Assessor":
                    for w in m["why"]:
                        st.markdown(f"**{w['skill']}**: level {w['have']} → {w['need']}")
                        for e in w["evidence"]:
                            st.caption("• " + ("Restricted source (visible to manager and L&D partner)" if hidden(e) else e))
                st.markdown(f"**Evaluation ({ev_['type']}):** {ev_['task']}  \n**Rubric:** {ev_['rubric_template']} · pass threshold {ev_['pass_threshold']}% · reviewer {ev_['reviewer']} ({ev_['reviewer_role']})  \n{ev_['signoff']}")
                st.dataframe(pd.DataFrame(ev_["criteria"]), hide_index=True)
        if plan["uncovered_skills"]:
            st.warning(f"No catalogue module covers: {plan['uncovered_skills']}. Flagged for L&D.")
        st.divider()
        st.markdown(f"_{plan['human_in_the_loop']}_")
        if role == "Manager":
            if cur["status"].startswith("APPROVED"):
                st.success(cur["status"])
            elif st.button("Approve plan (manager sign-off)"):
                orch.approve(eid, RAWEMP[eid]["manager"]); st.rerun()
        else:
            st.info("Only the reporting manager can approve. Switch the role in the sidebar to try it.")

# ------------------------------------------------------------------ 6 Schedule events
with tabs[5]:
    st.header("Event-driven schedule recalculation")
    if not cur:
        st.error("No active plan for this record.")
    else:
        samples = [e for e in AUTH if e["entity_id"] == eid]
        choice = st.radio("Event", [f"{e['event_id']} · {e['name']}" for e in samples] + ["Custom event"], horizontal=True)
        if choice == "Custom event":
            e1, e2, e3 = st.columns(3)
            etype = e1.selectbox("Type", ["release_crunch", "quarter_end_close", "leave", "poc_deadline_shift"])
            recv = e2.date_input("Received on", date.fromisoformat(cur["schedule"]["plan_start"]) + timedelta(days=7))
            hpw = e3.number_input("Study hours/week during window", 0.0, 20.0, 1.5, 0.5)
            w1, w2 = st.columns(2)
            ws = w1.date_input("Window start", recv + timedelta(days=3)); we = w2.date_input("Window end", recv + timedelta(days=16))
            nd = st.date_input("New PoC deadline (for deadline shifts)", date.fromisoformat(cur["schedule"]["deadline"] or "2027-02-01"))
            n_prev = query("oltp", "SELECT COUNT(*) n FROM events")[0]["n"]
            event = {"event_id": f"EV-CUSTOM-{n_prev + 1}", "entity_id": eid, "type": etype, "name": etype.replace("_", " "), "received_at": recv.isoformat(), "start": ws.isoformat(), "end": we.isoformat(), "hours_per_week": hpw, "new_deadline": nd.isoformat()}
        else:
            event = next(e for e in samples if choice.startswith(e["event_id"]))
            st.json(event, expanded=False)
        if st.button("Apply event and recalculate timeline"):
            try:
                st.session_state["last_event"] = (eid, orch.handle_event(event))
            except Exception as ex:  # noqa: BLE001
                st.error(f"Recalculation failed: {ex}")
            st.rerun()
        le = st.session_state.get("last_event")
        if le and le[0] == eid:
            r = le[1]; df_ = r["diff"]
            st.success(f"Plan v{df_['from_version']} → v{r['version']} saved · recalculated in {r['latency_ms']} ms · prerequisites {'intact' if df_['prereq_validation']['ok'] else 'BROKEN: ' + str(df_['prereq_validation']['errors'])}")
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Final evaluation before", df_["old_finish"]); k2.metric("after", df_["new_finish"], f"{df_['finish_shift_days']:+d} days", delta_color="inverse")
            k3.metric("Deadline", df_["deadline"] or "none"); k4.metric("Deadline status", "AT RISK" if df_["new_at_risk"] else "on track", "was at risk" if df_["old_at_risk"] else None, delta_color="off")
            dom = [min(pd.Timestamp(r["old"]["plan_start"]), pd.Timestamp(r["old"]["plan_start"])).isoformat(), (max(pd.Timestamp(r["old"]["finish"]), pd.Timestamp(r["new"]["finish"]), pd.Timestamp(r["new"]["deadline"] or r["new"]["finish"])) + pd.Timedelta(days=5)).isoformat()]
            st.altair_chart(gantt(r["old"], f"Before: v{df_['from_version']}", dom)); st.altair_chart(gantt(r["new"], f"After: v{r['version']}", dom))
            st.markdown("**Versioned timeline diff**")
            st.dataframe(pd.DataFrame(df_["rows"]), hide_index=True)
            if r["new"]["at_risk"]:
                st.warning(f"Deadline at risk by {r['new']['shortfall_days']} day(s). Deferrable (nice-to-have) modules: {[x['title'] for x in r['new']['deferrable']]}. The system proposes; a human decides.")
                try:
                    pr = orch.propose_deferral(eid)
                    st.markdown(f"**What-if:** deferring them finishes on **{pr['new']['finish']}** ({'on track' if not pr['new']['at_risk'] else 'still at risk'}).")
                    if role == "Manager" and st.button("Approve compressed plan (manager)"):
                        orch.propose_deferral(eid, persist=True); st.session_state.pop("last_event", None); st.rerun()
                    elif role != "Manager":
                        st.caption("Only the manager can approve a compressed plan.")
                except ValueError as ex:
                    st.caption(str(ex))
        st.subheader("Version history and rollback")
        vers = orch.versions(eid)
        st.dataframe(pd.DataFrame(vers), hide_index=True)
        if len(vers) > 1 and role in ("Manager", "L&D Partner"):
            pick = st.selectbox("Activate version", [v["version"] for v in vers])
            if st.button("Roll back / activate selected version"):
                orch.rollback(eid, pick); st.session_state.pop("last_event", None); st.rerun()
    st.subheader("All three cases: before vs after a schedule disruption (preview, nothing saved)")
    if st.button("Preview sample events for all cases"):
        rows = []
        for ev in AUTH:
            try:
                r = orch.handle_event(ev, persist=False); df_ = r["diff"]
                rows.append({"Case": CASES[ev["entity_id"]], "Event": ev["name"], "Final eval before": df_["old_finish"], "Final eval after": df_["new_finish"], "Shift (days)": df_["finish_shift_days"],
                             "Deadline": df_["deadline"] or "-", "At risk before": df_["old_at_risk"], "At risk after": df_["new_at_risk"], "Prereqs intact": df_["prereq_validation"]["ok"], "Latency ms": r["latency_ms"]})
            except Exception as ex:  # noqa: BLE001
                rows.append({"Case": CASES[ev["entity_id"]], "Event": ev["name"], "Final eval before": f"error: {ex}"})
        st.dataframe(pd.DataFrame(rows), hide_index=True)

# ------------------------------------------------------------------ 7 Governance and ops
with tabs[6]:
    st.header("Versioning, observability and governance")
    st.subheader("Run lineage (reproducibility)")
    st.dataframe(pd.DataFrame(query("oltp", "SELECT run_id, started_at, status, dataset_hash, feature_version, rules_version FROM runs ORDER BY started_at DESC")), hide_index=True)
    st.caption("Identical `dataset_hash` + `feature_version` + `rules_version` reproduces identical plans. Each plan version stores all three plus the triggering event.")
    st.subheader("Plan versions across employees")
    st.dataframe(pd.DataFrame(query("oltp", "SELECT entity_id, version, active, status, trigger, created_at, dataset_hash, feature_version, rules_version FROM plans ORDER BY entity_id, version")), hide_index=True)
    st.subheader("Stage execution")
    st.dataframe(pd.DataFrame([{"stage": k, **v} for k, v in json.loads(run["summary_json"]).items() if k[0].isdigit()]), hide_index=True)
    st.subheader("Drift monitors and continual-learning triggers")
    sl = monitoring.slippage(HISTORY)
    silvers = {e: json.loads((SILVER / f"{e}.json").read_text()) for e in CASES if (SILVER / f"{e}.json").exists()}
    mons = monitoring.jd_drift(JDS) + [sl, monitoring.feature_drift(HISTORY), monitoring.emerging_terms(silvers)]
    mdf = pd.DataFrame([{k: v for k, v in m.items() if k != "series"} for m in mons])
    mdf["triggered"] = mdf["triggered"].map({True: "FAIL", False: "PASS"})
    st.dataframe(styled(mdf.rename(columns={"triggered": "status (FAIL = triggered)"}), "status (FAIL = triggered)"), hide_index=True)
    st.line_chart(pd.DataFrame(sl["series"], columns=["month", "mean slippage"]).set_index("month"))
    st.subheader("DPDP controls")
    st.table(pd.DataFrame([
        {"Control": "Consent and purpose limitation", "Implementation": "Gate fails records without a recorded purpose and consent date"},
        {"Control": "Data minimisation", "Implementation": "Aadhaar/PAN hard-fail; email and phone masked before Silver; only masked copies reach quarantine"},
        {"Control": "Access control", "Implementation": "Field-level RBAC by role; raw Bronze visible to L&D partner only; committee notes L&D only"},
        {"Control": "Fairness", "Implementation": "Shift, leave and gender excluded from score features; counterfactual and parity checks"},
        {"Control": "Auditability", "Implementation": "Append-only audit log for every load, gate, feature, plan, approval and rollback"},
        {"Control": "Retention and erasure", "Implementation": "Quarantine and raw zones carry run ids so records can be purged on request or expiry"}]))
    full = pd.DataFrame(read_audit())
    if not full.empty:
        full["details"] = full["details"].astype(str)
        st.download_button("Download full audit log (CSV)", full.to_csv(index=False), "audit_log.csv", "text/csv")
