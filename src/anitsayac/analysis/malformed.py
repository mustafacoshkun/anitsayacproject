"""Biçim hatası (malformed) analizi: hangi çıktılar şemaya uymadı, örüntü var mı, düzeltme ne kadar işe yaradı.

İlk çıkarım çıktıları `llm_runs` (task='extract', düzeltme özelliğinden önce) içinden yeniden doğrulanır;
düzeltme çıktıları task='extract_fix' satırlarından okunur. Kaynak metin gerekmez: biçim denetimi yapısaldır.

Çıktılar (reports/rq1/):
- malformed_summary_<tarih>.csv: model düzeyinde oranlar ve düzeltme sonucu
- malformed_by_length_<tarih>.csv: haber metni uzunluğu çeyreklerine göre oran
- malformed_by_type_<tarih>.csv: bozuk alanın ham biçimi (düz değer, eksik alan, eksik anahtar)

Kullanım:
    uv run python -m anitsayac.analysis.malformed
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

from anitsayac.config import PROJECT_ROOT
from anitsayac.extract.schema import FIELDS, FieldResult

FIX_FEATURE_START = "2026-12-09T11"  # bu tarihten sonraki 'extract' satırları düzeltilmiş çıktı içerebilir


def bad_fields(output: dict) -> list[tuple[str, str]]:
    """(alan, ham biçim türü) listesi."""
    out = []
    for f in FIELDS:
        raw = output.get(f.key)
        try:
            FieldResult.model_validate(raw)
        except Exception:
            if raw is None:
                kind = "missing_field"
            elif isinstance(raw, dict):
                kind = "wrong_keys_or_confidence"
            else:
                kind = "flat_value"
            out.append((f.key, kind))
    return out


def text_lengths(con) -> dict[str, int]:
    lengths: dict[str, int] = {}
    for cid, path in con.execute("SELECT case_id, text_path FROM sources WHERE text_path IS NOT NULL"):
        p = PROJECT_ROOT / path
        if p.exists():
            lengths[cid] = lengths.get(cid, 0) + len(p.read_text(encoding="utf-8"))
    return lengths


def main() -> None:
    con = sqlite3.connect(PROJECT_ROOT / "data/anitsayac.db")
    lengths = text_lengths(con)
    models = [r[0] for r in con.execute("SELECT DISTINCT model FROM llm_runs WHERE task='extract' ORDER BY model")]
    summary, by_len, by_type = [], [], []
    for model in models:
        first = {}
        for cid, o in con.execute(
            "SELECT case_id, output_json FROM llm_runs WHERE task='extract' AND ok=1 AND model=? AND started_at < ?"
            " ORDER BY run_id",
            (model, FIX_FEATURE_START),
        ):
            first[cid] = bad_fields(json.loads(o))
        bad = {c: b for c, b in first.items() if b}
        all_fields = sum(1 for b in bad.values() if len(b) == len(FIELDS))
        types = Counter(k for b in bad.values() for _, k in b)

        fixed_runs = {}
        for cid, o in con.execute(
            "SELECT case_id, output_json FROM llm_runs WHERE task='extract_fix' AND ok=1 AND model=? ORDER BY run_id",
            (model,),
        ):
            fixed_runs[cid] = bad_fields(json.loads(o))
        tried = [c for c in bad if c in fixed_runs]
        fully = sum(1 for c in tried if not fixed_runs[c])
        partly = sum(1 for c in tried if fixed_runs[c] and len(fixed_runs[c]) < len(bad[c]))

        summary.append({
            "model": model.split("/")[-1],
            "n_cases": len(first),
            "n_malformed": len(bad),
            "pct_malformed": round(100 * len(bad) / len(first), 1) if first else 0,
            "n_all_fields": all_fields,
            "pct_all_fields": round(100 * all_fields / len(bad), 1) if bad else 0,
            "n_fix_tried": len(tried),
            "n_fixed": fully,
            "pct_fixed": round(100 * fully / len(tried), 1) if tried else 0,
            "n_partly_fixed": partly,
        })
        for kind, n in types.most_common():
            by_type.append({"model": model.split("/")[-1], "kind": kind, "n_fields": n})

        cids = sorted((c for c in first if c in lengths), key=lambda c: lengths[c])
        q = len(cids) // 4
        for i in range(4):
            part = cids[i * q:(i + 1) * q] if i < 3 else cids[3 * q:]
            lens = sorted(lengths[c] for c in part)
            by_len.append({
                "model": model.split("/")[-1],
                "quartile": i + 1,
                "median_chars": lens[len(lens) // 2],
                "n": len(part),
                "pct_malformed": round(100 * sum(1 for c in part if first[c]) / len(part), 1),
            })

    out = Path("reports/rq1")
    out.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    for name, rows in (("summary", summary), ("by_length", by_len), ("by_type", by_type)):
        with open(out / f"malformed_{name}_{stamp}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for r in summary:
        print(r)


if __name__ == "__main__":
    main()
