"""Zenginleştirilmiş veri: Anıt Sayaç'ta bilinmeyen alanları model çıkarımıyla doldurur (RQ2).

Kural (Claude kararı, 04.12.2026 gecesi, Mustafa gözden geçirecek):
- Anıt Sayaç değeri biliniyorsa o korunur.
- Bilinmiyorsa, iki model (prompt v3) aynı değeri verdiyse alan bu değerle doldurulur.
- Tek modelin verdiği değer `single_model_value` sütununda tutulur (duyarlılık analizi için),
  ama ana zenginleştirilmiş veride kullanılmaz.

Sonuç `enriched` tablosuna yazılır (her çalıştırmada baştan kurulur; idempotent).

Kullanım:
    uv run python -m anitsayac.analysis.enrich
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path

from anitsayac.analysis.as_mapping import FIELD_MAP
from anitsayac.analysis.rq1 import load
from anitsayac.extract.schema import UNKNOWN

PROMPT_VERSION = "extract_v3"


def original_value(ref: frozenset[str]) -> str:
    if not ref or ref == {UNKNOWN}:
        return UNKNOWN
    return sorted(ref)[0]


def build(db_path: Path) -> Counter:
    cases, preds = load(db_path, PROMPT_VERSION)
    by_case: dict[str, dict[str, dict[str, str]]] = {}
    for (model, case_id), fields in preds.items():
        by_case.setdefault(case_id, {})[model] = fields
    rows = []
    stats: Counter = Counter()
    for case_id, case in cases.items():
        models = by_case.get(case_id, {})
        for field, (col, mapper) in FIELD_MAP.items():
            orig = original_value(mapper(case[col] or ""))
            vals = [m.get(field, UNKNOWN) for m in models.values()]
            known = [v for v in vals if v != UNKNOWN]
            agree = known[0] if len(vals) == 2 and len(known) == 2 and known[0] == known[1] else None
            single = known[0] if len(set(known)) == 1 else None
            if orig != UNKNOWN:
                enriched, source = orig, "anitsayac"
            elif agree:
                enriched, source = agree, "models_agree"
            else:
                enriched, source = UNKNOWN, "none"
            stats[(field, source)] += 1
            rows.append((case_id, field, orig, enriched, source, single, len(models)))
    with sqlite3.connect(db_path, timeout=60) as con:
        con.execute("DROP TABLE IF EXISTS enriched")
        con.execute(
            "CREATE TABLE enriched (case_id TEXT, field TEXT, original TEXT, enriched TEXT, source TEXT,"
            " single_model_value TEXT, n_models INTEGER, PRIMARY KEY (case_id, field))"
        )
        con.executemany("INSERT INTO enriched VALUES (?,?,?,?,?,?,?)", rows)
    return stats


if __name__ == "__main__":
    s = build(Path("data/anitsayac.db"))
    for field in FIELD_MAP:
        print(field, {src: s[(field, src)] for src in ("anitsayac", "models_agree", "none")})
