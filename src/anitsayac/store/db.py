"""SQLite depolama.

İki ayrı veritabanı (isim ayrıştırma):
- `data/anitsayac.db`: analiz veritabanı. İsim İÇERMEZ; `case_id` kullanılır.
- `data/private/identity.db`: isim ↔ case_id eşlemesi; yalnızca mükerrer kayıt tespiti için.
İkisi de şifreli disk görüntüsündeki `data/` altındadır.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from anitsayac.config import PROJECT_ROOT

DB_PATH = PROJECT_ROOT / "data" / "anitsayac.db"
IDENTITY_DB_PATH = PROJECT_ROOT / "data" / "private" / "identity.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    source_id INTEGER UNIQUE NOT NULL,
    age TEXT, location TEXT, date TEXT, reason TEXT, perpetrator TEXT,
    protection_request TEXT, method TEXT, perpetrator_status TEXT,
    raw_path TEXT, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS sources (
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    url TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    text_path TEXT,
    PRIMARY KEY (case_id, url)
);
CREATE TABLE IF NOT EXISTS images (
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    url TEXT NOT NULL,
    kind TEXT,
    path TEXT,
    PRIMARY KEY (case_id, url)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    source_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS llm_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT, task TEXT, model TEXT, prompt_version TEXT,
    temperature REAL, started_at TEXT, output_json TEXT, ok INTEGER
);
CREATE TABLE IF NOT EXISTS extractions (
    case_id TEXT, model TEXT, prompt_version TEXT, field TEXT,
    value TEXT, evidence TEXT, confidence REAL, flags TEXT,
    PRIMARY KEY (case_id, model, prompt_version, field)
);
CREATE TABLE IF NOT EXISTS review_queue (
    case_id TEXT, field TEXT, value_a TEXT, value_b TEXT,
    resolved_value TEXT, note TEXT,
    PRIMARY KEY (case_id, field)
);
"""

IDENTITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS identity (
    case_id TEXT PRIMARY KEY,
    full_name TEXT
);
"""


def case_id_for(source_id: int) -> str:
    return f"AS{source_id:06d}"


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)  # toplama ve zenginleştirme aynı anda yazabilir
    con.executescript(SCHEMA)
    return con


def connect_identity(path: Path = IDENTITY_DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(IDENTITY_SCHEMA)
    return con
