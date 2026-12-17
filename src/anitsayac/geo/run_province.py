"""RQ5 sağlamlık: Anıt Sayaç'ta ili boş ya da belirsiz vakalarda ili haber metninden çıkarır (karar 18.12.2026).

Ana analiz Anıt Sayaç'ın il alanıyla 2016–2025'tir; bu koşu eski yıllar (2008–2015) dahil ili bilinmeyen vakalar
içindir. Ayrıca ili bilinen 2016–2025 vakalarından rastgele VALIDATION_N vaka aynı işlemden geçer: model ilinin
Anıt Sayaç iliyle uyuşma oranı doğruluk ölçüsüdür.

Girdi: vakanın en fazla MAX_TEXTS haber metninin ilk HEAD_CHARS karakteri. Kanıt zorunlu (metinde birebir geçmeli).
Nihai değer iki model aynı ili verdiğinde kabul edilir (`--summary`). Sonuçlar `province` tablosuna, çağrılar
`llm_runs` tablosuna (task = 'province') yazılır. Kaldığı yerden devam eder.

Kullanım (mlx_lm.server çalışırken; iki model için scripts/run_province.sh):
    uv run python -m anitsayac.geo.run_province --model mlx-community/gemma-4-12B-it-4bit [--limit 5]
    uv run python -m anitsayac.geo.run_province --summary
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import time
from collections import Counter
from datetime import datetime

from anitsayac.analysis.coding_app import read_texts
from anitsayac.config import load_settings
from anitsayac.extract.llm_client import ExtractionFailedError, LocalLLMClient
from anitsayac.extract.schema import UNKNOWN, FieldSpec
from anitsayac.extract.validate import validate_field
from anitsayac.geo.provinces import ABROAD, PROVINCES, normalize_province
from anitsayac.store.db import connect

TASK = "province"
PROMPT_VERSION = "province_v1"
MAX_TEXTS = 2
HEAD_CHARS = 1500
MAX_TOKENS = 300
MAX_FAILED_RUNS = 3
VALIDATION_N = 200
VALIDATION_FROM = 2016
SEED = 20261218
SPEC = FieldSpec("province", "A3", "Cinayetin işlendiği il", (*PROVINCES, ABROAD, UNKNOWN))
FIELDS = (SPEC,)
SCHEMA = """
CREATE TABLE IF NOT EXISTS province (
    case_id TEXT, model TEXT, prompt_version TEXT, value TEXT, evidence TEXT, confidence REAL, flags TEXT,
    PRIMARY KEY (case_id, model, prompt_version)
);
"""


def case_texts(con: sqlite3.Connection) -> dict[str, str]:
    """case_id → modele verilecek metin (haber başına ilk HEAD_CHARS karakter)."""
    paths: dict[str, list[str]] = {}
    for case_id, path in con.execute(
            "SELECT case_id, text_path FROM sources WHERE text_path IS NOT NULL ORDER BY case_id, url"):
        paths.setdefault(case_id, []).append(path)
    return {c: "\n\n".join(t[:HEAD_CHARS] for t in read_texts(p[:MAX_TEXTS])) for c, p in paths.items()}


def targets(con: sqlite3.Connection, texts: dict[str, str]) -> tuple[list[str], list[str]]:
    """(ili bilinmeyen vakalar, doğrulama örneklemi); ikisi de yalnızca metni olan vakalar."""
    missing, known = [], []
    for case_id, location, date in con.execute("SELECT case_id, location, date FROM cases ORDER BY case_id"):
        if case_id not in texts:
            continue
        p = normalize_province(location)
        if p is None:
            missing.append(case_id)
        elif p != ABROAD and (date or "")[-4:].isdigit() and int(date[-4:]) >= VALIDATION_FROM:
            known.append(case_id)
    return missing, random.Random(SEED).sample(known, VALIDATION_N)


def pending(con: sqlite3.Connection, case_ids: list[str], model: str) -> list[str]:
    ok, failed = set(), Counter()
    for case_id, success in con.execute(
            "SELECT case_id, ok FROM llm_runs WHERE task = ? AND model = ? AND prompt_version = ?",
            (TASK, model, PROMPT_VERSION)):
        (ok.add(case_id) if success else failed.update([case_id]))
    return [c for c in case_ids if c not in ok and failed[c] < MAX_FAILED_RUNS]


def run_model(con: sqlite3.Connection, client: LocalLLMClient, texts: dict[str, str], todo: list[str]) -> None:
    t0, failed = time.monotonic(), 0
    for i, case_id in enumerate(todo, 1):
        started = datetime.now().isoformat(timespec="seconds")
        text = texts[case_id]
        try:
            output = client.extract(text, PROMPT_VERSION, fields=FIELDS, temperature=0, max_tokens=MAX_TOKENS).output
        except ExtractionFailedError as e:
            failed += 1
            con.execute("INSERT INTO llm_runs (case_id, task, model, prompt_version, temperature, started_at,"
                        " output_json, ok) VALUES (?, ?, ?, ?, 0, ?, ?, 0)",
                        (case_id, TASK, client.model, PROMPT_VERSION, started, json.dumps({"error": str(e)[:300]})))
        else:
            v = validate_field(SPEC, output.get(SPEC.key, output), text)
            con.execute("INSERT INTO llm_runs (case_id, task, model, prompt_version, temperature, started_at,"
                        " output_json, ok) VALUES (?, ?, ?, ?, 0, ?, ?, 1)",
                        (case_id, TASK, client.model, PROMPT_VERSION, started, json.dumps(output, ensure_ascii=False)))
            con.execute("INSERT OR REPLACE INTO province VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (case_id, client.model, PROMPT_VERSION, v.value, v.evidence, v.confidence, ",".join(v.flags)))
        con.commit()
        if i % 20 == 0 or i == len(todo):
            print(f"{client.model.split('/')[-1]}: {i}/{len(todo)} vaka, {failed} başarısız, "
                  f"{(time.monotonic() - t0) / i:.1f} sn/vaka", flush=True)


def summary(con: sqlite3.Connection, models: list[str], missing: list[str], validation: list[str]) -> None:
    rows = con.execute("SELECT case_id, model, value FROM province WHERE prompt_version = ?", (PROMPT_VERSION,))
    got: dict[str, dict[str, str]] = {}
    for case_id, model, value in rows:
        got.setdefault(case_id, {})[model] = value
    loc = dict(con.execute("SELECT case_id, location FROM cases"))

    def agreed(case_id: str) -> str | None:
        vals = [got.get(case_id, {}).get(m) for m in models]
        return vals[0] if None not in vals and len(set(vals)) == 1 and vals[0] != UNKNOWN else None

    for name, ids in (("doğrulama (ili bilinen)", validation), ("ili bilinmeyen", missing)):
        both = [c for c in ids if all(m in got.get(c, {}) for m in models)]
        values = [agreed(c) for c in both]
        print(f"{name}: {len(both)}/{len(ids)} iki modelle işlendi; iki model aynı il: "
              f"{sum(v is not None for v in values)}")
        if name.startswith("doğrulama") and both:
            hits = [agreed(c) == normalize_province(loc[c]) for c in both if agreed(c)]
            if hits:
                print(f"  iki modelin anlaştığı vakalarda Anıt Sayaç ile uyum: {sum(hits)}/{len(hits)}"
                      f" (%{100 * sum(hits) / len(hits):.1f})")
            for m in models:
                single = [(got[c][m], normalize_province(loc[c])) for c in both if got[c][m] != UNKNOWN]
                ok = sum(a == b for a, b in single)
                print(f"  {m.split('/')[-1]}: değer verdiği {len(single)}, doğru {ok}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    s = load_settings()
    con = connect()
    con.executescript(SCHEMA)
    texts = case_texts(con)
    missing, validation = targets(con, texts)
    if args.summary:
        summary(con, s.llm.extract_models, missing, validation)
        return
    client = LocalLLMClient(s.llm.base_url, args.model, local_only=s.local_only)
    todo = pending(con, validation + missing, args.model)[:args.limit]
    print(f"ili bilinmeyen {len(missing)}, doğrulama {len(validation)}; bu koşuda {len(todo)} vaka", flush=True)
    run_model(con, client, texts, todo)


if __name__ == "__main__":
    main()
