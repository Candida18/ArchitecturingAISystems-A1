# AI-enabled L&D platform: data and feature pipeline prototype

Streamlit prototype for Assignment 1 (End-to-End Data and Feature Pipeline for an AI-Enabled L&D System).

## Run
```bash
pip install -r requirements.txt
streamlit run app.py          # first launch generates storage/ and runs the pipeline automatically
python run_pipeline.py        # optional: headless run with a console summary
python data/generate_dataset.py   # optional: regenerate the synthetic dataset (deterministic, seed 42)
```

## Dataset (`data/raw/`)
| File | Content |
|---|---|
| `employees.json` | **Case 1** new hire (resume, interview positives/gaps, JD, 5 Week-1 "unsaid" notes) · **Case 2** promotion (current vs target JD, 3 appraisals, 3 x 360 feedback, projects) · **Case 3** PoC (current stack, brief, target platform, 8-week window) · **Case 4** malformed (missing JD version, Aadhaar/PAN/email/phone exposed, contradictory verdict and dates, negative hours, skill level 9, no consent, no HRMS feed) |
| `jd_catalog.json` | Skill taxonomy plus JDs with current and deprecated versions |
| `learning_catalog.json` | 22 modules with prerequisites, rubric templates, PoC guides |
| `hrms_calendar.json` | Weekly learning hours, leave and high-load windows |
| `adhoc_documents.json` | KT document, kickoff transcript |
| `schedule_events.json` | One disruption per case: release crunch, leave, PoC deadline pulled forward |
| `training_history.csv` | 151 historical module outcomes (skill lift, slippage, fairness and leakage demos) |

## Code map (assignment task → module)
| Task | Where |
|---|---|
| 1 CONOPS and metrics | `app.py` tab 1, `pipeline/monitoring.py::metrics` |
| 2 Ingestion and storage | `pipeline/ingest.py`, `pipeline/common.py` (Bronze, Silver, OLAP, OLTP, vector store) |
| 3 Quality, privacy, DPDP, RBAC | `pipeline/quality.py` |
| 4 Feature store | `pipeline/features.py` (registry, skew, leakage, fairness) |
| 5 Plan, evaluation, schedule engine | `pipeline/planner.py`, `pipeline/scheduler.py` |
| 6 Versioning, orchestration, drift | `pipeline/orchestrator.py`, `pipeline/monitoring.py` |

## Suggested 5-minute demo
1. Tab 3: Cases 1-3 pass (PII masked), Case 4 quarantined with 8 failed checks; try the gate playground.
2. Tab 5: plans, rubrics and reviewers for each case (switch the sidebar case); approve as Manager.
3. Tab 6: apply the sample event live; show before/after Gantt and the versioned diff; Case 3 shows deadline risk and the deferral what-if.
4. Tab 4 and 7: skew and leakage toggles, drift monitors, run lineage.

## Notes
- Plan generation is rule and score based (explainable) with TF-IDF retrieval; no LLM is required. The same interfaces can host an LLM-based parser or generator later.
- Pipeline as-of date is fixed at 2026-11-29 for reproducibility. State is local SQLite and JSON under `storage/`; "Re-run" resets it.
