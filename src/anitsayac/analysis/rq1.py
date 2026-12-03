"""RQ1: modellerin Anıt Sayaç alanlarını haber metninden yeniden üretme başarısı.

Referans, Anıt Sayaç'ın kodlamasıdır (`as_mapping` ile şema değerlerine eşlenir).
Yalnızca Anıt Sayaç değeri bilinen kayıtlar değerlendirilir. Model çağrısı başarısız olan
(`malformed`) vakalar dışarıda bırakılır.

Ölçütler (model × alan):
- coverage: modelin "bilinmiyor" dışında değer verdiği kayıtların payı
- accuracy: model değeri Anıt Sayaç kümesindeyse doğru; "bilinmiyor" yanlış sayılır
- accuracy_answered: yalnızca modelin değer verdiği kayıtlarda doğruluk
- macro_f1: Anıt Sayaç sınıfları üzerinden makro-F1 ("bilinmiyor" yanlış tahmin sayılır)
- accuracy ve macro_f1 için vaka düzeyinde %95 bootstrap güven aralığı (1.000 yeniden örneklem)

Kullanım:
    uv run python -m anitsayac.analysis.rq1 [--prompt-version extract_v3]
"""

from __future__ import annotations

import argparse
import csv
import random
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

from anitsayac.analysis.as_mapping import FIELD_MAP
from anitsayac.extract.schema import UNKNOWN

N_BOOT = 1000
SEED = 42


def macro_f1(pairs: list[tuple[str, str]]) -> float:
    """pairs: (gerçek, tahmin). Sınıflar gerçek değerlerden alınır."""
    labels = {t for t, _ in pairs}
    f1s = []
    for c in labels:
        tp = sum(1 for t, p in pairs if t == c and p == c)
        fp = sum(1 for t, p in pairs if t != c and p == c)
        fn = sum(1 for t, p in pairs if t == c and p != c)
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    return sum(f1s) / len(f1s) if f1s else float("nan")


def accuracy(pairs: list[tuple[str, str]]) -> float:
    return sum(t == p for t, p in pairs) / len(pairs) if pairs else float("nan")


def bootstrap_ci(pairs: list[tuple[str, str]], fn, rng: random.Random) -> tuple[float, float]:
    if not pairs:
        return float("nan"), float("nan")
    stats = sorted(fn(rng.choices(pairs, k=len(pairs))) for _ in range(N_BOOT))
    return stats[int(0.025 * N_BOOT)], stats[int(0.975 * N_BOOT) - 1]


def load(db_path: Path, prompt_version: str) -> tuple[dict, dict]:
    with sqlite3.connect(db_path) as con:
        cols = sorted({c for c, _ in FIELD_MAP.values()})
        cases = {
            r[0]: dict(zip(cols, r[1:], strict=True))
            for r in con.execute(f"SELECT case_id, {', '.join(cols)} FROM cases")
        }
        preds: dict[tuple[str, str], dict[str, str]] = {}
        bad: set[tuple[str, str]] = set()
        for case_id, model, field, value, flags in con.execute(
            "SELECT case_id, model, field, value, flags FROM extractions WHERE prompt_version = ?",
            (prompt_version,),
        ):
            if flags and "malformed" in flags:
                bad.add((model, case_id))
            preds.setdefault((model, case_id), {})[field] = value
    return cases, {k: v for k, v in preds.items() if k not in bad}


def evaluate(cases: dict, preds: dict) -> tuple[list[dict], Counter]:
    rng = random.Random(SEED)
    unmapped: Counter = Counter()
    models = sorted({m for m, _ in preds})
    rows = []
    for model in models:
        for field, (col, mapper) in FIELD_MAP.items():
            pairs = []
            answered = 0
            for (m, case_id), fields in preds.items():
                if m != model or case_id not in cases or field not in fields:
                    continue
                label = cases[case_id][col] or ""
                ref = mapper(label)
                if not ref:
                    unmapped[(field, label)] += 1
                    continue
                if ref == {UNKNOWN}:
                    continue
                pred = fields[field]
                answered += pred != UNKNOWN
                true = pred if pred in ref else sorted(ref)[0]
                pairs.append((true, pred))
            acc_lo, acc_hi = bootstrap_ci(pairs, accuracy, rng)
            f1_lo, f1_hi = bootstrap_ci(pairs, macro_f1, rng)
            ans = [(t, p) for t, p in pairs if p != UNKNOWN]
            rows.append({
                "model": model.split("/")[-1], "field": field, "n": len(pairs),
                "coverage": round(answered / len(pairs), 3) if pairs else "",
                "accuracy": round(accuracy(pairs), 3), "acc_ci": f"{acc_lo:.3f}–{acc_hi:.3f}",
                "accuracy_answered": round(accuracy(ans), 3) if ans else "",
                "macro_f1": round(macro_f1(pairs), 3), "f1_ci": f"{f1_lo:.3f}–{f1_hi:.3f}",
            })
    return rows, unmapped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt-version", default="extract_v3")
    ap.add_argument("--db", default="data/anitsayac.db")
    args = ap.parse_args()
    cases, preds = load(Path(args.db), args.prompt_version)
    rows, unmapped = evaluate(cases, preds)
    out = Path("reports/rq1")
    out.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    with (out / f"rq1_metrics_{stamp}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with (out / f"rq1_unmapped_{stamp}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["field", "anitsayac_label", "n"])
        for (field, label), n in unmapped.most_common():
            w.writerow([field, label, n])
    for r in rows:
        print(f"{r['model']:<22} {r['field']:<22} n={r['n']:<4} kapsama={r['coverage']} "
              f"doğruluk={r['accuracy']} ({r['acc_ci']}) F1={r['macro_f1']} ({r['f1_ci']})")
    print(f"eşlenemeyen etiket: {len(unmapped)} ({sum(unmapped.values())} kayıt) → {out}")


if __name__ == "__main__":
    main()
