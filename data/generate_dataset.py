"""Synthetic dataset generator for the AI-enabled L&D platform (deterministic, seed=42).

Writes to data/raw/:
  jd_catalog.json        JDs (current + deprecated versions) and the skill taxonomy
  learning_catalog.json  modules, prerequisites, rubric templates, PoC guides
  employees.json         Case 1-4 records (new hire, promotion, PoC, malformed)
  hrms_calendar.json     weekly learning capacity, leave and high-load windows
  adhoc_documents.json   KT documents / meeting transcripts
  schedule_events.json   sample work-schedule change events
  training_history.csv   historical module outcomes (skill lift, slippage, fairness, leakage demo)
"""
import csv, json, random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent / "raw"

TAXONOMY = {
    "Java": ["java", "spring boot"],
    "SQL": ["sql", "postgres", "oracle"],
    "SQL Performance Tuning": ["query tuning", "index tuning", "execution plan", "slow quer"],
    "REST APIs": ["rest api", "restful", "api design", "openapi"],
    "Legacy Batch Tooling": ["batchctl", "batch job", "batch scheduler", "month-end", "legacy scheduler"],
    "Billing Domain": ["billing", "invoice", "reconciliation"],
    "Stakeholder Management": ["stakeholder", "vendor sync", "finance team", "client call"],
    "Process Documentation": ["handoff", "runbook", "documentation", "kt document"],
    "System Design": ["system design", "architecture", "design review", "scalab"],
    "Mentoring": ["mentor", "coaching", "onboarding buddy"],
    "Team Leadership": ["team lead", "ownership", "roadmap", "tech lead"],
    "Cloud (AWS)": ["aws", "ec2", "s3", "cloud"],
    "Kubernetes": ["kubernetes", "k8s", "eks", "helm"],
    "Apache Kafka": ["kafka", "event streaming", "consumer group", "consumer lag"],
    "Observability": ["prometheus", "grafana", "tracing", "observability"],
    "CI/CD": ["jenkins", "ci/cd", "github actions"],
    "Security & Privacy": ["dpdp", "pii", "security", "data privacy"],
}

JDS = [
    {"jd_id": "JD-BE-L2", "title": "Backend Engineer (L2)", "version": "3.1", "status": "current", "valid_from": "2026-07-01",
     "responsibilities": [
         "Design, build and maintain Java Spring Boot services and REST APIs for the billing platform",
         "Write and optimise SQL for reporting and reconciliation queries, including query tuning",
         "Maintain month-end billing batch jobs and keep runbooks and handoff documentation up to date",
         "Participate in code reviews and maintain CI/CD pipelines using Jenkins or GitHub Actions",
         "Follow security and data privacy standards (DPDP) for customer data"],
     "skills": {"Java": 4, "SQL": 3, "SQL Performance Tuning": 2, "REST APIs": 3, "Billing Domain": 2,
                "Legacy Batch Tooling": 2, "CI/CD": 2, "Process Documentation": 2, "Security & Privacy": 2}},
    {"jd_id": "JD-BE-L2", "title": "Backend Engineer (L2)", "version": "3.0", "status": "deprecated", "valid_from": "2025-07-01",
     "responsibilities": ["Build Java services and REST APIs", "Write SQL for reporting", "Maintain billing batch jobs"],
     "skills": {"Java": 4, "SQL": 3, "REST APIs": 3, "Billing Domain": 2, "Legacy Batch Tooling": 2, "CI/CD": 2}},
    {"jd_id": "JD-BE-L3", "title": "Senior Backend Engineer (L3)", "version": "2.0", "status": "current", "valid_from": "2026-04-01",
     "responsibilities": [
         "Own system design and design reviews for billing platform components with scalability goals",
         "Mentor engineers and lead a small team, owning the quarterly roadmap",
         "Drive SQL performance tuning and Java service architecture standards",
         "Partner with stakeholders from finance and product on delivery commitments",
         "Own cloud deployments on AWS with observability using Prometheus and Grafana"],
     "skills": {"Java": 5, "SQL": 4, "SQL Performance Tuning": 4, "REST APIs": 4, "System Design": 4, "Mentoring": 3,
                "Team Leadership": 3, "Stakeholder Management": 3, "Cloud (AWS)": 3, "Observability": 3}},
    {"jd_id": "JD-PLAT-POC", "title": "Streaming Platform PoC Engineer", "version": "1.2", "status": "current", "valid_from": "2026-09-01",
     "responsibilities": ["Build event streaming prototypes on Kafka deployed to Kubernetes on AWS EKS",
                          "Instrument services with Prometheus and Grafana", "Automate delivery with CI/CD"],
     "skills": {"Apache Kafka": 3, "Kubernetes": 3, "Cloud (AWS)": 3, "Observability": 2, "CI/CD": 3, "Java": 3}},
]

TEMPLATES = [
    {"template_id": "RT-HANDS-ON", "version": "2.1", "type": "Hands-on task", "pass_threshold": 70, "status": "current",
     "criteria": [{"name": "Correctness of solution", "weight": 40}, {"name": "Code and design quality", "weight": 30},
                  {"name": "Explanation and trade-offs", "weight": 30}]},
    {"template_id": "RT-DEMO", "version": "1.4", "type": "PoC demo", "pass_threshold": 75, "status": "current",
     "criteria": [{"name": "Working end-to-end demo", "weight": 40}, {"name": "Meets performance target", "weight": 30},
                  {"name": "Operational readiness", "weight": 30}]},
    {"template_id": "RT-REVIEW", "version": "1.2", "type": "Design review", "pass_threshold": 75, "status": "current",
     "criteria": [{"name": "Problem framing", "weight": 30}, {"name": "Design soundness", "weight": 40},
                  {"name": "Handling of failure modes", "weight": 30}]},
    {"template_id": "RT-QUIZ", "version": "3.0", "type": "Scenario assessment", "pass_threshold": 80, "status": "current",
     "criteria": [{"name": "Scenario accuracy", "weight": 70}, {"name": "Policy awareness", "weight": 30}]},
]


def mod(mid, title, hours, skills, prereq, tpl, task, reviewer_role, reviewer, mandatory=False):
    return {"module_id": mid, "title": title, "hours": hours, "skills": skills, "prerequisites": prereq,
            "mandatory": mandatory, "description": title,
            "eval": {"template_id": tpl, "template_version": next(t["version"] for t in TEMPLATES if t["template_id"] == tpl),
                     "task": task, "reviewer_role": reviewer_role, "reviewer": reviewer}}


MODULES = [
    mod("MOD-SEC-01", "Security and data privacy basics (DPDP)", 3, {"Security & Privacy": 2}, [], "RT-QUIZ",
        "Scenario assessment on handling customer PII for {context}", "SME", "A. Rao (Security)", True),
    mod("MOD-JAVA-02", "Advanced Java concurrency and performance", 10, {"Java": 4}, [], "RT-HANDS-ON",
        "Fix a thread-contention defect in a sample service for {context}", "SME", "V. Kulkarni (Java SME)"),
    mod("MOD-JAVA-03", "Java service architecture patterns", 10, {"Java": 5}, ["MOD-JAVA-02"], "RT-REVIEW",
        "Present an architecture review of a billing service for {context}", "SME", "V. Kulkarni (Java SME)"),
    mod("MOD-SQL-01", "SQL foundations for services", 6, {"SQL": 3}, [], "RT-HANDS-ON",
        "Write and explain 5 reporting queries on the billing schema for {context}", "SME", "S. Iyer (Data SME)"),
    mod("MOD-SQL-02", "SQL performance tuning workshop", 8, {"SQL": 4, "SQL Performance Tuning": 3}, ["MOD-SQL-01"], "RT-HANDS-ON",
        "Tune 3 slow queries and justify index choices for {context}", "SME", "S. Iyer (Data SME)"),
    mod("MOD-SQL-03", "Advanced tuning and execution plans", 8, {"SQL Performance Tuning": 4}, ["MOD-SQL-02"], "RT-REVIEW",
        "Review an execution plan and propose a tuning strategy for {context}", "SME", "S. Iyer (Data SME)"),
    mod("MOD-API-01", "REST API design and OpenAPI", 6, {"REST APIs": 3}, [], "RT-HANDS-ON",
        "Design an OpenAPI spec for a billing endpoint for {context}", "SME", "V. Kulkarni (Java SME)"),
    mod("MOD-BILL-01", "Billing domain primer", 5, {"Billing Domain": 3}, [], "RT-QUIZ",
        "Scenario assessment on invoicing and reconciliation for {context}", "Manager", ""),
    mod("MOD-BATCH-01", "Legacy BatchCtl and month-end jobs", 6, {"Legacy Batch Tooling": 3}, ["MOD-BILL-01"], "RT-HANDS-ON",
        "Rerun and document a failed month-end job using BatchCtl for {context}", "Manager", ""),
    mod("MOD-DOC-01", "Runbooks and handoff documentation", 3, {"Process Documentation": 3}, [], "RT-HANDS-ON",
        "Produce a runbook for an undocumented handoff for {context}", "Manager", ""),
    mod("MOD-STK-01", "Stakeholder communication for engineers", 4, {"Stakeholder Management": 3}, [], "RT-QUIZ",
        "Scenario assessment on status updates with finance stakeholders for {context}", "Manager", ""),
    mod("MOD-SD-01", "System design fundamentals", 10, {"System Design": 3}, [], "RT-REVIEW",
        "Design review of a high-volume billing component for {context}", "SME", "D. Menon (Architect)"),
    mod("MOD-SD-02", "Designing for scale: design reviews", 10, {"System Design": 4}, ["MOD-SD-01"], "RT-REVIEW",
        "Lead a design review with failure-mode analysis for {context}", "SME", "D. Menon (Architect)"),
    mod("MOD-MENT-01", "Mentoring and coaching essentials", 5, {"Mentoring": 3}, [], "RT-QUIZ",
        "Scenario assessment on coaching conversations for {context}", "Manager", ""),
    mod("MOD-LEAD-01", "Leading small teams and roadmaps", 6, {"Team Leadership": 3}, [], "RT-HANDS-ON",
        "Draft a one-quarter team roadmap for {context}", "Manager", ""),
    mod("MOD-AWS-01", "AWS core services for developers", 10, {"Cloud (AWS)": 3}, [], "RT-HANDS-ON",
        "Deploy a sample service on AWS with IAM least privilege for {context}", "SME", "N. Shah (Cloud SME)"),
    mod("MOD-K8S-01", "Kubernetes fundamentals", 8, {"Kubernetes": 2}, [], "RT-HANDS-ON",
        "Deploy and scale a sample app on a cluster for {context}", "SME", "N. Shah (Cloud SME)"),
    mod("MOD-K8S-02", "Deploying on EKS with Helm", 8, {"Kubernetes": 3, "CI/CD": 3}, ["MOD-K8S-01"], "RT-DEMO",
        "Demo a Helm-based EKS deployment for {context}", "SME", "N. Shah (Cloud SME)"),
    mod("MOD-KAFKA-01", "Kafka concepts: producers and consumers", 8, {"Apache Kafka": 2}, [], "RT-HANDS-ON",
        "Build a producer and consumer with offset handling for {context}", "SME", "P. Nambiar (Streaming SME)"),
    mod("MOD-KAFKA-02", "Kafka in production: consumer groups and streams", 8, {"Apache Kafka": 3}, ["MOD-KAFKA-01"], "RT-DEMO",
        "Demo consumer-group rebalancing and lag monitoring for {context}", "SME", "P. Nambiar (Streaming SME)"),
    mod("MOD-OBS-01", "Observability with Prometheus and Grafana", 6, {"Observability": 3}, [], "RT-HANDS-ON",
        "Build a latency and error-rate dashboard for {context}", "SME", "N. Shah (Cloud SME)"),
    mod("MOD-CICD-01", "CI/CD pipelines with GitHub Actions", 5, {"CI/CD": 3}, [], "RT-HANDS-ON",
        "Create a build-test-deploy pipeline for {context}", "SME", "N. Shah (Cloud SME)"),
]

POC_GUIDES = [
    {"doc_id": "GUIDE-KAFKA-POC", "kind": "poc_guide", "title": "Kafka streaming PoC checklist",
     "text": "Define topics and partitions, size consumer groups, set retention, add consumer lag alerts with Prometheus, "
             "deploy on Kubernetes using Helm, and rehearse failure recovery before the stakeholder demo."},
    {"doc_id": "GUIDE-EKS-POC", "kind": "poc_guide", "title": "EKS deployment guide for PoCs",
     "text": "Use managed node groups on AWS EKS, deploy with Helm charts, wire GitHub Actions for CI/CD, and apply IAM roles for service accounts."},
]

EMPLOYEES = [
    {   # ---- Case 1: new hire -------------------------------------------------
        "entity_id": "E1001", "name": "Aarav Kulkarni", "track": "onboarding", "manager": "R. Mehta",
        "jd_id": "JD-BE-L2", "jd_version": "3.1", "joining_date": "2026-11-23", "plan_start": "2026-11-30",
        "weekly_study_hours_requested": 6,
        "consent": {"purpose": "Personalised onboarding and learning plan", "given_on": "2026-11-23"},
        "resume": {"experience_years": 4,
                   "text": "Aarav Kulkarni | aarav.kulkarni@example.com | +91 98765 43210. Backend developer, 4 years. Built Java Spring Boot "
                           "microservices and REST API integrations for an e-commerce platform. Wrote PostgreSQL reports. Maintained Jenkins "
                           "CI/CD pipelines. Led a small migration to OpenAPI-first design.",
                   "skills": {"Java": 4, "SQL": 3, "REST APIs": 3, "CI/CD": 2}},
        "interview_feedback": {"date": "2026-11-05", "panel": ["R. Mehta", "S. Iyer"], "verdict": "Hire",
            "positives": ["Strong Java and REST API design fundamentals", "Clear communicator and structured debugger"],
            "gaps": [{"text": "Limited exposure to billing domain and reconciliation logic", "severity": 2},
                     {"text": "No experience with legacy batch schedulers; SQL query tuning is basic", "severity": 2},
                     {"text": "Documentation habits need improvement", "severity": 1}]},
        "week1_unsaid_notes": [
            {"note_id": "W1-1", "date": "2026-11-27", "author": "Aarav Kulkarni",
             "text": "The month-end reconciliation job fails silently if the finance feed arrives late. Someone has to rerun it manually with BatchCtl and nobody documented this."},
            {"note_id": "W1-2", "date": "2026-11-27", "author": "Aarav Kulkarni",
             "text": "I am expected to join the Thursday vendor sync with the Finance team and give a status update. This is not in my JD."},
            {"note_id": "W1-3", "date": "2026-11-27", "author": "R. Mehta",
             "text": "Handoff from the previous owner was verbal only. Aarav should keep the runbook updated."},
            {"note_id": "W1-4", "date": "2026-11-27", "author": "Aarav Kulkarni",
             "text": "On-call rota expects new joiners to triage Kafka consumer lag alerts within the first month."},
            {"note_id": "W1-5", "date": "2026-11-27", "author": "Aarav Kulkarni",
             "text": "Team prefers short Friday written updates in the shared channel rather than slides."}],
        "shift_type": "general", "gender": "male"},
    {   # ---- Case 2: internal promotion ----------------------------------------
        "entity_id": "E2001", "name": "Priya Nair", "track": "promotion", "manager": "D. Menon",
        "current_jd": {"jd_id": "JD-BE-L2", "jd_version": "3.1"}, "target_jd": {"jd_id": "JD-BE-L3", "jd_version": "2.0"},
        "plan_start": "2026-11-30", "weekly_study_hours_requested": 5,
        "consent": {"purpose": "Promotion readiness assessment and development plan", "given_on": "2026-10-12"},
        "current_skills": {"Java": 4, "SQL": 4, "SQL Performance Tuning": 2, "REST APIs": 4, "System Design": 2, "Mentoring": 2,
                           "Team Leadership": 1, "Stakeholder Management": 2, "Cloud (AWS)": 2, "Observability": 2,
                           "CI/CD": 3, "Billing Domain": 3},
        "appraisals": [{"cycle": "FY24", "date": "2024-12-15", "rating": 3.5, "summary": "Solid delivery, needs broader design ownership"},
                       {"cycle": "FY25", "date": "2025-12-15", "rating": 4.0, "summary": "Led Billing API v2 delivery; strong REST API quality"},
                       {"cycle": "H1-FY26", "date": "2026-07-15", "rating": 4.2, "summary": "Consistent delivery; starting to mentor juniors"}],
        "project_history": [{"project": "Billing API v2", "role": "tech lead", "delivered": True, "date": "2026-03-30"},
                            {"project": "Invoice reconciliation revamp", "role": "developer", "delivered": True, "date": "2025-09-20"}],
        "feedback_360": [
            {"source": "Mentor", "date": "2026-10-20", "strengths": ["Excellent API design and code quality"],
             "improvements": ["Needs deeper system design and design review ownership", "Should build mentoring habits with juniors"]},
            {"source": "Peers", "date": "2026-10-22", "strengths": ["Reliable and collaborative"],
             "improvements": ["SQL query tuning on large tables is a weak spot"]},
            {"source": "Skip-level", "date": "2026-10-25", "strengths": ["Strong ownership of Billing API v2"],
             "improvements": ["Needs more stakeholder visibility with finance and product", "Team leadership and roadmap ownership still developing"]}],
        "promotion_committee_note": "Committee leaning to support promotion subject to design leadership evidence. Confidential.",
        "shift_type": "rotational", "gender": "female"},
    {   # ---- Case 3: temporary PoC / stack shift -------------------------------
        "entity_id": "E3001", "name": "Rohan Desai", "track": "assignment", "manager": "N. Shah",
        "plan_start": "2026-12-07", "weekly_study_hours_requested": 10,
        "consent": {"purpose": "Ramp-up planning for temporary assignment", "given_on": "2026-11-26"},
        "current_stack": ["Java", "Spring Boot", "Oracle", "Jenkins"],
        "current_skills": {"Java": 4, "SQL": 3, "Cloud (AWS)": 2, "CI/CD": 2, "Apache Kafka": 1, "Observability": 1},
        "assignment_brief": {
            "type": "PoC", "title": "Real-time billing events on Kafka and EKS",
            "target_platform": "Kafka on Kubernetes (AWS EKS)",
            "deliverable": "Working streaming prototype processing billing events with p95 latency under 300 ms",
            "start": "2026-12-07", "deadline": "2027-01-29",
            "milestones": [{"name": "Architecture review", "date": "2026-12-18"}, {"name": "Stakeholder demo", "date": "2027-01-29"}],
            "target_skills": {"Apache Kafka": 3, "Kubernetes": 3, "Cloud (AWS)": 3, "Observability": 2, "CI/CD": 3},
            "mentioned_tools": ["Kafka", "EKS", "Helm", "Prometheus", "Flink"],
            "text": "Build a PoC that ingests billing events through Kafka, deploys on Kubernetes using Helm on AWS EKS, and exposes "
                    "Prometheus and Grafana dashboards. A Flink stream-processing spike is optional if time permits."},
        "shift_type": "general", "gender": "male"},
    {   # ---- Case 4: intentionally malformed record ---------------------------
        "entity_id": "E4001", "name": "Meera Joshi", "track": "onboarding", "manager": "R. Mehta",
        "jd_id": "JD-BE-L2", "jd_version": None, "joining_date": "2026-12-14", "plan_start": "2026-12-21",
        "weekly_study_hours_requested": -6,
        "resume": {"experience_years": 3,
                   "text": "Meera Joshi, mobile 9823456710, meera.joshi@example.com. PAN ABCDE1234F. Backend developer with Java and SQL experience.",
                   "skills": {"Java": 9, "SQL": 3}},
        "interview_feedback": {"date": "2026-12-20", "panel": ["R. Mehta"], "verdict": "Strong hire; Reject - do not proceed",
            "positives": ["Excellent Java depth"], "gaps": [{"text": "Candidate not suitable for the role", "severity": 3}]},
        "week1_unsaid_notes": [{"note_id": "W1-1", "date": "2026-12-01",
             "text": "Please share my Aadhaar 4821 7735 9012 for verification; call me on +91 98234 56710."}],
        "shift_type": "general", "gender": "female"},
]

ADHOC = [
    {"doc_id": "KT-001", "entity_id": "E1001", "type": "kt_document", "date": "2026-11-26", "title": "Billing batch KT notes",
     "text": "Month-end batch jobs run through BatchCtl. If the finance feed is late, the reconciliation step must be rerun after 9 pm. "
             "Runbook for the legacy scheduler is incomplete. Escalate to Finance team if invoice totals mismatch."},
    {"doc_id": "MT-014", "entity_id": "E3001", "type": "meeting_transcript", "date": "2026-11-26", "title": "PoC kickoff transcript",
     "text": "Sponsor wants a stakeholder demo of billing events flowing through Kafka. The platform team will provide an EKS cluster. "
             "Prometheus dashboards are expected for consumer lag. Rohan has no Kubernetes experience yet."},
]

HRMS = {
    "E1001": {"weekly_learning_hours": 6, "shift_type": "general",
              "leave_windows": [{"name": "Approved leave", "start": "2026-12-24", "end": "2026-12-31", "hours_per_week": 0}],
              "high_load_windows": [{"name": "Year-end billing close", "start": "2027-01-04", "end": "2027-01-08", "hours_per_week": 3}]},
    "E2001": {"weekly_learning_hours": 5, "shift_type": "rotational",
              "leave_windows": [],
              "high_load_windows": [{"name": "Night-shift rotation week", "start": "2026-12-07", "end": "2026-12-11", "hours_per_week": 3}]},
    "E3001": {"weekly_learning_hours": 10, "shift_type": "general",
              "leave_windows": [{"name": "Approved leave", "start": "2026-12-24", "end": "2026-12-25", "hours_per_week": 0}],
              "high_load_windows": [{"name": "Sprint demo week", "start": "2027-01-11", "end": "2027-01-15", "hours_per_week": 3}]},
}

EVENTS = [
    {"event_id": "EV-001", "entity_id": "E1001", "type": "release_crunch", "name": "Two-week release crunch",
     "received_at": "2026-12-04", "start": "2026-12-07", "end": "2026-12-18", "hours_per_week": 1.5},
    {"event_id": "EV-002", "entity_id": "E2001", "type": "leave", "name": "Approved leave (2 weeks)",
     "received_at": "2026-12-10", "start": "2026-12-21", "end": "2027-01-01", "hours_per_week": 0},
    {"event_id": "EV-003", "entity_id": "E3001", "type": "poc_deadline_shift", "name": "PoC demo pulled forward by two weeks",
     "received_at": "2026-12-21", "new_deadline": "2027-01-15"},
]


def history(rng):
    rows, modules = [], [m for m in MODULES if not m["mandatory"]]
    for i in range(1, 61):
        emp = f"H{i:03d}"
        shift = "rotational" if i % 3 == 0 else "general"
        leave = rng.choice([0, 0, 2, 5])
        for _ in range(rng.randint(2, 3)):
            m = rng.choice(modules)
            start = date(2026, 1, 5) + timedelta(days=rng.randint(0, 300))
            slip = rng.uniform(-0.05, 0.12) + (0.25 if start.month >= 9 else 0.0)
            planned = m["hours"]
            actual = round(planned * (1 + slip), 1)
            done = start + timedelta(days=int(actual) + rng.randint(5, 12))
            pre = round(rng.uniform(35, 65), 1)
            post = round(min(98, pre + rng.uniform(12, 28)), 1)
            rows.append({"record_id": f"R{len(rows)+1:04d}", "employee_id": emp, "module_id": m["module_id"], "shift_type": shift,
                         "leave_days": leave, "start_date": start.isoformat(), "planned_hours": planned, "actual_hours": actual,
                         "completed_date": done.isoformat(), "month": start.strftime("%Y-%m"), "pre_score": pre, "post_score": post})
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    dump = lambda name, obj: (OUT / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False))
    dump("jd_catalog.json", {"taxonomy": TAXONOMY, "jds": JDS})
    dump("learning_catalog.json", {"modules": MODULES, "rubric_templates": TEMPLATES, "poc_guides": POC_GUIDES})
    dump("employees.json", EMPLOYEES)
    dump("hrms_calendar.json", HRMS)
    dump("adhoc_documents.json", ADHOC)
    dump("schedule_events.json", EVENTS)
    rows = history(rng)
    with open(OUT / "training_history.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    print(f"Dataset written to {OUT} ({len(EMPLOYEES)} employee records, {len(MODULES)} modules, {len(rows)} history rows)")


if __name__ == "__main__":
    main()
