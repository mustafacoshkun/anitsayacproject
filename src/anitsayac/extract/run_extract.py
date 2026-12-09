"""Haber metinlerinden kanıtlı LLM çıkarımı. Kaldığı yerden devam eder; çıktıya yalnızca sayılar basılır.

Kullanım (mlx_lm.server çalışırken, tek model):
    uv run python -m anitsayac.extract.run_extract --model mlx-community/gemma-4-12B-it-4bit
    uv run python -m anitsayac.extract.run_extract --reconcile   # iki model anlaşmazlıklarını review_queue'ya yaz

Her çağrı `llm_runs`'a (model, prompt sürümü, sıcaklık, tarih, ham çıktı), doğrulanmış alanlar `extractions`'a yazılır.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime

from anitsayac.config import PROJECT_ROOT, load_settings
from anitsayac.extract.llm_client import ExtractionFailedError, LocalLLMClient
from anitsayac.extract.schema import FIELDS, UNKNOWN
from anitsayac.extract.validate import validate_extraction
from anitsayac.store.db import connect

MAX_CHARS_PER_ARTICLE = 6000
MAX_CHARS_TOTAL = 14000


def build_source_text(paths: list[str]) -> str:
    """Bir vakanın haber metinlerini "[Haber i]" başlıklarıyla birleştirir (uzunluk sınırlı)."""
    parts, total = [], 0
    for i, p in enumerate(sorted(paths), 1):
        text = (PROJECT_ROOT / p).read_text(encoding="utf-8")[:MAX_CHARS_PER_ARTICLE]
        if total + len(text) > MAX_CHARS_TOTAL and parts:
            break
        parts.append(f"[Haber {i}]\n{text}")
        total += len(text)
    return "\n\n".join(parts)


def pending_cases(con, model: str, prompt_version: str, skip: set[str]) -> list[tuple[str, list[str]]]:
    rows = con.execute(
        """SELECT s.case_id, s.text_path FROM sources s
           WHERE s.text_path IS NOT NULL AND s.case_id NOT IN (
               SELECT case_id FROM llm_runs WHERE task = 'extract' AND model = ? AND prompt_version = ? AND ok = 1)
           AND s.case_id NOT IN (
               -- sıcaklık 0'da hata deterministik: 3 oturumda başarısız olan vaka artık denenmez
               SELECT case_id FROM llm_runs WHERE task = 'extract' AND model = ? AND prompt_version = ? AND ok = 0
               GROUP BY case_id HAVING COUNT(*) >= 3)""",
        (model, prompt_version, model, prompt_version),
    ).fetchall()
    by_case: dict[str, list[str]] = {}
    for cid, path in rows:
        if cid not in skip:
            by_case.setdefault(cid, []).append(path)
    return sorted(by_case.items())


def malformed_cases(con, model: str, prompt_version: str) -> list[tuple[str, list[str], dict]]:
    """Biçimi bozuk (malformed) alan içeren vakalar ve son başarılı ham çıktıları (düzeltme için)."""
    bad = {r[0] for r in con.execute(
        "SELECT DISTINCT case_id FROM extractions WHERE model = ? AND prompt_version = ? AND flags LIKE '%malformed%'",
        (model, prompt_version),
    )}
    # Bir kez düzeltme denenmiş vakalar (task = 'extract_fix') yeniden denenmez
    bad -= {r[0] for r in con.execute(
        "SELECT case_id FROM llm_runs WHERE task = 'extract_fix' AND model = ? AND prompt_version = ?",
        (model, prompt_version),
    )}
    last: dict[str, dict] = {}
    for cid, out in con.execute(
        "SELECT case_id, output_json FROM llm_runs WHERE task = 'extract' AND model = ? AND prompt_version = ?"
        " AND ok = 1 ORDER BY run_id",
        (model, prompt_version),
    ):
        if cid in bad:
            last[cid] = json.loads(out)
    paths: dict[str, list[str]] = {}
    for cid, path in con.execute("SELECT case_id, text_path FROM sources WHERE text_path IS NOT NULL"):
        if cid in last:
            paths.setdefault(cid, []).append(path)
    return [(cid, paths[cid], last[cid]) for cid in sorted(paths)]


def run_model(
    con, client: LocalLLMClient, prompt_version: str, temperature: float, limit: int | None, redo: bool = False
) -> int:
    failed: set[str] = set()  # bu oturumda başarısız olanlar tekrar denenmez
    done = 0
    t0 = time.monotonic()
    if redo:
        todo = malformed_cases(con, client.model, prompt_version)[:limit]
    else:
        todo = [(c, p, None) for c, p in pending_cases(con, client.model, prompt_version, failed)[:limit]]
    task = "extract_fix" if redo else "extract"
    for cid, paths, previous in todo:
        text = build_source_text(paths)
        started = datetime.now().isoformat(timespec="seconds")
        try:
            if previous is None:
                resp = client.extract(text, prompt_version, temperature=temperature)
            else:
                resp = client.correct(text, prompt_version, previous, temperature=temperature)
        except ExtractionFailedError as e:
            failed.add(cid)
            con.execute(
                "INSERT INTO llm_runs (case_id, task, model, prompt_version, temperature, started_at, output_json, ok)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                (cid, task, client.model, prompt_version, temperature, started, json.dumps({"error": str(e)[:300]})),
            )
            con.commit()
            continue
        validated = validate_extraction(resp.output, text)
        if previous is None and any("malformed" in v.flags for v in validated.values()):
            # Biçim bozuksa bir kez düzeltme istenir (09.12.2026)
            try:
                fixed = client.correct(text, prompt_version, resp.output, temperature=temperature)
                fixed_val = validate_extraction(fixed.output, text)
                if sum("malformed" in v.flags for v in fixed_val.values()) < sum(
                    "malformed" in v.flags for v in validated.values()
                ):
                    resp, validated = fixed, fixed_val
            except ExtractionFailedError:
                pass
        con.execute(
            "INSERT INTO llm_runs (case_id, task, model, prompt_version, temperature, started_at, output_json, ok)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            (cid, task, client.model, prompt_version, temperature, started,
             json.dumps(resp.output, ensure_ascii=False)),
        )
        con.executemany(
            "INSERT OR REPLACE INTO extractions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(cid, client.model, prompt_version, v.key, v.value, v.evidence, v.confidence, ",".join(v.flags))
             for v in validated.values()],
        )
        con.commit()
        done += 1
        if done % 10 == 0 or done == len(todo):
            print(f"{client.model.split('/')[-1]}: {done}/{len(todo)} vaka, {len(failed)} başarısız, "
                  f"{(time.monotonic() - t0) / done:.0f} sn/vaka", flush=True)
    return done


def reconcile(con, models: list[str], prompt_version: str) -> int:
    """İki modelin farklı değer verdiği alanları review_queue'ya yazar (çözülmüşlere dokunmaz)."""
    a, b = models[:2]
    rows = con.execute(
        """SELECT x.case_id, x.field, x.value, y.value FROM extractions x JOIN extractions y
           ON x.case_id = y.case_id AND x.field = y.field AND x.prompt_version = y.prompt_version
           WHERE x.model = ? AND y.model = ? AND x.prompt_version = ? AND x.value != y.value""",
        (a, b, prompt_version),
    ).fetchall()
    con.executemany(
        "INSERT OR IGNORE INTO review_queue (case_id, field, value_a, value_b, note) VALUES (?, ?, ?, ?, ?)",
        [(c, f, va, vb, "one_unknown" if UNKNOWN in (va, vb) else "conflict") for c, f, va, vb in rows],
    )
    con.commit()
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--reconcile", action="store_true")
    ap.add_argument("--redo-malformed", action="store_true", help="biçimi bozuk vakaları düzeltme isteğiyle işle")
    args = ap.parse_args()
    s = load_settings()
    con = connect()
    if args.reconcile:
        n = reconcile(con, s.llm.extract_models, s.llm.prompt_version)
        print(f"anlaşmazlık: {n} alan ({len(FIELDS)} alan/vaka)", flush=True)
        return
    client = LocalLLMClient(s.llm.base_url, args.model, local_only=s.local_only)
    n = run_model(con, client, s.llm.prompt_version, s.llm.temperature, args.limit, redo=args.redo_malformed)
    print(f"bitti: {n} vaka", flush=True)


if __name__ == "__main__":
    main()
