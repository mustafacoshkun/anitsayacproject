"""RQ1 kör kodlama örneklemi: model ile Anıt Sayaç'ın anlaşmadığı kayıtlardan tabakalı seçim.

Tasarım (Claude kararı, 04.12.2026 gecesi, Mustafa gözden geçirecek):
- Evren: Anıt Sayaç değeri bilinen ve modelin "bilinmiyor" dışında farklı bir değer verdiği alanlar.
- Tabaka: alan. Her alandan eşit sayıda (varsayılan 300 / 6 = 50); yetmezse hepsi alınır.
- Kodlayıcı dosyasında iki aday değer "X" ve "Y" olarak rastgele sırayla verilir; hangisinin
  Anıt Sayaç'a, hangisinin modele ait olduğu ayrı anahtar dosyasında durur.
- Kodlayıcı seçenekleri: X / Y / ikisi de değil / metinde yok; ayrıca hata kaynağı notu.
Çıktılar `data/processed/review/` altında (haber metni yolları dahil; data/ şifreli diskte).

Kullanım:
    uv run python -m anitsayac.analysis.review_sample --model mlx-community/gemma-4-12B-it-4bit
"""

from __future__ import annotations

import argparse
import csv
import random
import sqlite3
from pathlib import Path

from anitsayac.analysis.as_mapping import FIELD_MAP
from anitsayac.analysis.rq1 import load
from anitsayac.extract.schema import UNKNOWN

SEED = 20261204


def candidates(db_path: Path, model: str, prompt_version: str) -> list[dict]:
    cases, preds = load(db_path, prompt_version)
    rows = []
    for (m, case_id), fields in preds.items():
        if m != model:
            continue
        for field, (col, mapper) in FIELD_MAP.items():
            ref = mapper(cases[case_id][col] or "")
            pred = fields.get(field, UNKNOWN)
            if ref and ref != {UNKNOWN} and pred != UNKNOWN and pred not in ref:
                rows.append({"case_id": case_id, "field": field, "anitsayac": sorted(ref)[0], "model": pred})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="mlx-community/gemma-4-12B-it-4bit")
    ap.add_argument("--prompt-version", default="extract_v3")
    ap.add_argument("--n", type=int, default=300)
    args = ap.parse_args()
    db = Path("data/anitsayac.db")
    rng = random.Random(SEED)
    pool = candidates(db, args.model, args.prompt_version)
    per_field = args.n // len(FIELD_MAP)
    sample = []
    for field in FIELD_MAP:
        rows = sorted((r for r in pool if r["field"] == field), key=lambda r: r["case_id"])
        sample += rng.sample(rows, min(per_field, len(rows)))
    with sqlite3.connect(db) as con:
        texts = {}
        for case_id, path in con.execute("SELECT case_id, text_path FROM sources WHERE text_path IS NOT NULL"):
            texts.setdefault(case_id, []).append(path)
    out = Path("data/processed/review")
    out.mkdir(parents=True, exist_ok=True)
    rng.shuffle(sample)
    with (out / "coding_sheet.csv").open("w", encoding="utf-8", newline="") as f, \
         (out / "coding_key.csv").open("w", encoding="utf-8", newline="") as k:
        ws = csv.writer(f)
        wk = csv.writer(k)
        ws.writerow(["item", "case_id", "field", "X", "Y", "news_text_paths",
                     "coder_choice(X/Y/ikisi_de_degil/metinde_yok)", "error_source_note"])
        wk.writerow(["item", "X_is", "Y_is", "anitsayac", "model"])
        for i, r in enumerate(sample, 1):
            pair = [("anitsayac", r["anitsayac"]), ("model", r["model"])]
            rng.shuffle(pair)
            ws.writerow([i, r["case_id"], r["field"], pair[0][1], pair[1][1],
                         " | ".join(texts.get(r["case_id"], [])), "", ""])
            wk.writerow([i, pair[0][0], pair[1][0], r["anitsayac"], r["model"]])
    counts = {f: sum(r["field"] == f for r in sample) for f in FIELD_MAP}
    print(f"aday: {len(pool)}, örneklem: {len(sample)} {counts} → {out}")


if __name__ == "__main__":
    main()
