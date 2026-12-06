"""RQ1 kör kodlama örneklemi: model ile Anıt Sayaç'ın anlaşmadığı kayıtlardan tabakalı seçim.

Tasarım (04.12.2026; Mustafa onayladı 06.12.2026; kodlayıcılar A ve B):
- Evren: Anıt Sayaç değeri bilinen ve modelin "bilinmiyor" dışında farklı bir değer verdiği alanlar.
- Tabaka: alan. Her alandan eşit sayıda (varsayılan 300); adayı yetmeyen alanın hepsi alınır ve
  kalan kota diğer alanlara eşit dağıtılır (06.12.2026). Korunma talebinde Anıt Sayaç "Yok" bilinmiyor
  sayıldığından aday çıkmayabilir.
- Kodlayıcı dosyasında iki aday değer "X" ve "Y" olarak rastgele sırayla verilir; hangisinin
  Anıt Sayaç'a, hangisinin modele ait olduğu ayrı anahtar dosyasında durur.
- Kodlayıcı seçenekleri: X / Y / ikisi de değil / metinde yok; ayrıca hata kaynağı notu.
Çıktılar `data/processed/review/` altında (data/ şifreli diskte): coding_sheet.csv, coding_key.csv ve
kodlayıcı başına haber metinlerini içeren Excel dosyası (coding_sheet_A.xlsx, coding_sheet_B.xlsx).

Kullanım:
    uv run python -m anitsayac.analysis.review_sample --model mlx-community/gemma-4-12B-it-4bit
"""

from __future__ import annotations

import argparse
import csv
import random
import sqlite3
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.datavalidation import DataValidation

from anitsayac.analysis.as_mapping import FIELD_MAP
from anitsayac.analysis.rq1 import load
from anitsayac.extract.schema import FIELDS_BY_KEY, UNKNOWN

SEED = 20261204
CHOICES = ("X", "Y", "ikisi_de_degil", "metinde_yok")
ERROR_SOURCES = ("", "anitsayac_kaydi", "model", "haber_belirsiz", "diger")
MAX_CELL = 32000  # Excel hücre sınırı 32.767 karakter

GUIDE = (
    "Kör kodlama yönergesi",
    "",
    "Her satırda bir kaydın tek bir alanı için iki aday değer (X ve Y) vardır.",
    "Değerlerden biri bir veri kaynağından, diğeri başka bir kaynaktan gelir; hangisinin nereden geldiği gizlidir.",
    "1) 'Haber metni' sütununu okuyun.",
    "2) 'Seçim' sütununda listeden birini seçin:",
    "   X: haber metnine göre X doğru.  Y: haber metnine göre Y doğru.",
    "   ikisi_de_degil: metin bilgiyi veriyor ama iki değer de yanlış.",
    "   metinde_yok: metin bu bilgiyi vermiyor ya da karar vermeye yetmiyor.",
    "3) 'Hata kaynağı' sütunu isteğe bağlıdır; 'Not' sütununa kısa açıklama yazılabilir.",
    "Diğer kodlayıcıyla görüşmeden, birbirinden bağımsız kodlayın.",
    "Dosya haber metinleri içerir: yalnızca şifreli diskte tutun, e-posta veya bulut ile göndermeyin.",
)


def _read_texts(paths: list[str]) -> str:
    parts = []
    for p in paths:
        try:
            parts.append(Path(p).read_text(encoding="utf-8").strip())
        except OSError:
            parts.append(f"[okunamadı: {Path(p).name}]")
    text = "\n\n----- sonraki haber -----\n\n".join(parts)
    return text if len(text) <= MAX_CELL else text[:MAX_CELL] + " [...kısaltıldı]"


def write_workbook(path: Path, items: list[tuple]) -> None:
    """items: (item, case_id, field_key, X, Y, metin)."""
    wb = Workbook()
    guide = wb.active
    guide.title = "Yonerge"
    for i, line in enumerate(GUIDE, 1):
        guide.cell(i, 1, line)
    guide["A1"].font = Font(bold=True)
    guide.column_dimensions["A"].width = 120
    ws = wb.create_sheet("Kodlama")
    header = ["Sıra", "Vaka", "Alan", "X", "Y", "Haber metni", "Seçim", "Hata kaynağı", "Not"]
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for item, case_id, field, x, y, text in items:
        ws.append([item, case_id, FIELDS_BY_KEY[field].label, x, y, text, "", "", ""])
    for col, w in zip("ABCDEFGHI", (6, 10, 22, 18, 18, 90, 16, 18, 30), strict=True):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row[0].row].height = 150
    n = len(items) + 1
    dv = DataValidation(type="list", formula1='"' + ",".join(CHOICES) + '"', allow_blank=True)
    dv.add(f"G2:G{n}")
    de = DataValidation(type="list", formula1='"' + ",".join(e for e in ERROR_SOURCES if e) + '"', allow_blank=True)
    de.add(f"H2:H{n}")
    ws.add_data_validation(dv)
    ws.add_data_validation(de)
    ws.freeze_panes = "A2"
    wb.save(path)


def allocate(n: int, available: dict[str, int]) -> dict[str, int]:
    """Eşit kota; adayı az olan alan hepsini alır, kalan kota diğer alanlara eşit dağıtılır."""
    quota = {f: 0 for f in available}
    open_fields = [f for f in available if available[f] > 0]
    left = n
    while left > 0 and open_fields:
        per = max(left // len(open_fields), 1)
        for f in list(open_fields):
            take = min(per, available[f] - quota[f], left)
            quota[f] += take
            left -= take
            if quota[f] == available[f]:
                open_fields.remove(f)
            if left == 0:
                break
    return quota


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
    by_field = {f: sorted((r for r in pool if r["field"] == f), key=lambda r: r["case_id"]) for f in FIELD_MAP}
    quota = allocate(args.n, {f: len(rows) for f, rows in by_field.items()})
    sample = []
    for field, rows in by_field.items():
        sample += rng.sample(rows, quota[field])
    with sqlite3.connect(db) as con:
        texts = {}
        for case_id, path in con.execute("SELECT case_id, text_path FROM sources WHERE text_path IS NOT NULL"):
            texts.setdefault(case_id, []).append(path)
    out = Path("data/processed/review")
    out.mkdir(parents=True, exist_ok=True)
    rng.shuffle(sample)
    with (
        (out / "coding_sheet.csv").open("w", encoding="utf-8", newline="") as f,
        (out / "coding_key.csv").open("w", encoding="utf-8", newline="") as k,
    ):
        ws = csv.writer(f)
        wk = csv.writer(k)
        ws.writerow(
            [
                "item",
                "case_id",
                "field",
                "X",
                "Y",
                "news_text_paths",
                "coder_choice(X/Y/ikisi_de_degil/metinde_yok)",
                "error_source_note",
            ]
        )
        wk.writerow(["item", "X_is", "Y_is", "anitsayac", "model"])
        for i, r in enumerate(sample, 1):
            pair = [("anitsayac", r["anitsayac"]), ("model", r["model"])]
            rng.shuffle(pair)
            ws.writerow(
                [i, r["case_id"], r["field"], pair[0][1], pair[1][1], " | ".join(texts.get(r["case_id"], [])), "", ""]
            )
            wk.writerow([i, pair[0][0], pair[1][0], r["anitsayac"], r["model"]])
    items = []
    with (out / "coding_sheet.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            paths = [p for p in row["news_text_paths"].split(" | ") if p]
            items.append((int(row["item"]), row["case_id"], row["field"], row["X"], row["Y"], _read_texts(paths)))
    for coder in ("A", "B"):
        write_workbook(out / f"coding_sheet_{coder}.xlsx", items)
    counts = {f: sum(r["field"] == f for r in sample) for f in FIELD_MAP}
    print(f"aday: {len(pool)}, örneklem: {len(sample)} {counts} → {out}")


if __name__ == "__main__":
    main()
