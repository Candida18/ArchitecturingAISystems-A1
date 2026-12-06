"""Shared utilities: paths, audit logging, retries, SQLite stores, hashing, versions."""
import hashlib, json, sqlite3, time, traceback
from contextlib import contextmanager
from datetime import datetime, date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
STORE = ROOT / "storage"
BRONZE, SILVER, QUARANTINE = STORE / "bronze", STORE / "silver", STORE / "quarantine"
LOGS = ROOT / "logs"
AUDIT_FILE = LOGS / "audit.jsonl"
RULES_VERSION = "plan-rules-1.0.0"
PARSER_VERSION = "parser-1.1.0"
AS_OF_DEFAULT = date(2026, 11, 29)
CTX = {"run_id": None}


def ensure_dirs():
    for p in (BRONZE, SILVER, QUARANTINE, LOGS):
        p.mkdir(parents=True, exist_ok=True)


def now():
    return datetime.now().isoformat(timespec="seconds")


def d(s):
    return s if isinstance(s, date) else date.fromisoformat(s)


def sha(obj):
    data = obj if isinstance(obj, bytes) else json.dumps(obj, sort_keys=True, default=str).encode()
    return hashlib.sha256(data).hexdigest()


def audit(stage, action, status="ok", entity=None, source=None, **details):
    ensure_dirs()
    rec = {"ts": datetime.now().isoformat(timespec="milliseconds"), "run_id": CTX["run_id"], "stage": stage,
           "action": action, "status": status, "entity": entity, "source": source, "details": details}
    with open(AUDIT_FILE, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    return rec


def read_audit(run_id=None):
    if not AUDIT_FILE.exists():
        return []
    rows = [json.loads(l) for l in AUDIT_FILE.read_text().splitlines() if l.strip()]
    return [r for r in rows if run_id is None or r["run_id"] == run_id]


def retry(fn, stage, source, attempts=3, base_delay=0.05):
    """Retry with exponential backoff; every attempt is audited. Raises after the last attempt."""
    for i in range(1, attempts + 1):
        try:
            out = fn()
            audit(stage, "load", "ok", source=source, attempt=i)
            return out, i
        except Exception as e:  # noqa: BLE001
            last = i == attempts
            audit(stage, "load", "failed" if last else "retry", source=source, attempt=i, error=str(e))
            if last:
                raise
            time.sleep(base_delay * 2 ** (i - 1))


@contextmanager
def stage_ctx(name, summary):
    """Stage-level logging and failure handling. A failed stage is recorded; the exception propagates."""
    t0 = time.perf_counter()
    audit(name, "stage_start")
    try:
        yield
        ms = round((time.perf_counter() - t0) * 1000)
        summary[name] = {"status": "ok", "ms": ms}
        audit(name, "stage_end", "ok", ms=ms)
    except Exception as e:  # noqa: BLE001
        summary[name] = {"status": "failed", "error": str(e)}
        audit(name, "stage_end", "failed", error=str(e), trace=traceback.format_exc(limit=2))
        raise


def conn(name):
    ensure_dirs()
    c = sqlite3.connect(STORE / f"{name}.db")
    c.row_factory = sqlite3.Row
    return c


def execute(db, sql, params=()):
    c = conn(db)
    try:
        c.execute(sql, params); c.commit()
    finally:
        c.close()


def executemany(db, sql, rows):
    c = conn(db)
    try:
        c.executemany(sql, rows); c.commit()
    finally:
        c.close()


def query(db, sql, params=()):
    c = conn(db)
    try:
        return [dict(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def init_db():
    ensure_dirs()
    c = conn("oltp")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS plans(plan_id TEXT, entity_id TEXT, version INTEGER, status TEXT, active INTEGER, created_at TEXT,
        trigger TEXT, plan_json TEXT, schedule_json TEXT, diff_json TEXT, run_id TEXT, dataset_hash TEXT, feature_version TEXT,
        rules_version TEXT, approved_by TEXT, PRIMARY KEY(plan_id, version));
    CREATE TABLE IF NOT EXISTS feature_online(entity_id TEXT PRIMARY KEY, features_json TEXT, feature_version TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, status TEXT, dataset_hash TEXT,
        feature_version TEXT, rules_version TEXT, summary_json TEXT);
    CREATE TABLE IF NOT EXISTS events(event_id TEXT, entity_id TEXT, received_at TEXT, event_json TEXT, processed_at TEXT,
        latency_ms REAL, resulting_version INTEGER);
    """)
    c.close()
    w = conn("warehouse")
    w.executescript("""
    CREATE TABLE IF NOT EXISTS feature_offline(entity_id TEXT, feature_name TEXT, value REAL, feature_ts TEXT, feature_version TEXT, run_id TEXT);
    CREATE TABLE IF NOT EXISTS fact_quality(run_id TEXT, entity_id TEXT, status TEXT, n_fail INTEGER, n_warn INTEGER, result_json TEXT);
    CREATE TABLE IF NOT EXISTS fact_plan_module(plan_id TEXT, version INTEGER, entity_id TEXT, module_id TEXT, start_date TEXT,
        end_date TEXT, eval_date TEXT, hours REAL);
    """)
    w.close()


def reset_stores():
    """Wipe pipeline data (keeps `runs` lineage and the audit log so history survives re-runs)."""
    import shutil
    for p in (BRONZE, SILVER, QUARANTINE):
        shutil.rmtree(p, ignore_errors=True)
    ensure_dirs(); init_db()
    for t in ("plans", "feature_online", "events"):
        execute("oltp", f"DELETE FROM {t}")
    for t in ("feature_offline", "fact_quality", "fact_plan_module"):
        execute("warehouse", f"DELETE FROM {t}")
    (STORE / "vector_index.json").unlink(missing_ok=True)


def load_raw(name):
    p = RAW / name
    if name.endswith(".csv"):
        import csv
        with open(p, newline="") as f:
            return list(csv.DictReader(f))
    return json.loads(p.read_text())


def dataset_hash():
    h = hashlib.sha256()
    for p in sorted(RAW.glob("*")):
        h.update(p.name.encode()); h.update(p.read_bytes())
    return h.hexdigest()[:16]
