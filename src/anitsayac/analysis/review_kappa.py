"""RQ1 kör kodlama sonuçları: kodlayıcılar arası uyum (Cohen kappa) ve hata kaynağı payları.

Girdi (`data/processed/review/`): doldurulmuş coding_sheet_A.xlsx, coding_sheet_B.xlsx ve coding_key.csv.
Hata kaynağı, iki kodlayıcının aynı seçimi yaptığı maddelerde anahtardan türetilir:
- seçilen değer Anıt Sayaç'ınki → hata modelde
- seçilen değer modelinki → hata Anıt Sayaç'ta
- ikisi_de_degil → ikisi de hatalı; metinde_yok → haber metni belirsiz
Kodlayıcıların ayrıştığı maddeler uzlaşma için ayrı dosyaya yazılır (`disagreements.csv`);
uzlaşma sonucu `adjudicated.csv` (sütunlar: item, choice) varsa bu maddelere de uygulanır.

Kullanım:
    uv run python -m anitsayac.analysis.review_kappa
"""

from __future__ import annotations

import csv
from collections import Counter
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

from anitsayac.analysis.review_sample import CHOICES

REVIEW = Path("data/processed/review")
OUT = Path("reports/rq1")


def cohen_kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n**2
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def read_sheet(path: Path) -> dict[int, tuple[str, str]]:
    ws = load_workbook(path, read_only=True)["Kodlama"]
    rows = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[0] is None:
            continue
        choice = (r[6] or "").strip()
        if choice and choice not in CHOICES:
            raise ValueError(f"{path.name} madde {r[0]}: geçersiz seçim {choice!r}")
        rows[int(r[0])] = (r[2], choice)
    return rows


def source_of_error(choice: str, x_is: str) -> str:
    if choice in ("X", "Y"):
        chosen = x_is if choice == "X" else ("model" if x_is == "anitsayac" else "anitsayac")
        return "model" if chosen == "anitsayac" else "anitsayac"
    return "ikisi_de_hatali" if choice == "ikisi_de_degil" else "haber_belirsiz"


def main() -> None:
    a, b = read_sheet(REVIEW / "coding_sheet_A.xlsx"), read_sheet(REVIEW / "coding_sheet_B.xlsx")
    with (REVIEW / "coding_key.csv").open(encoding="utf-8") as f:
        key = {int(r["item"]): r["X_is"] for r in csv.DictReader(f)}
    adj_path = REVIEW / "adjudicated.csv"
    adjudicated = {}
    if adj_path.exists():
        with adj_path.open(encoding="utf-8") as f:
            adjudicated = {int(r["item"]): r["choice"].strip() for r in csv.DictReader(f)}

    done = sorted(i for i in a if a[i][1] and b.get(i, ("", ""))[1])
    missing = len(a) - len(done)
    rows, disagree = [], []
    for i in done:
        field, ca = a[i]
        cb = b[i][1]
        final = ca if ca == cb else adjudicated.get(i, "")
        if ca != cb and not final:
            disagree.append({"item": i, "field": field, "A": ca, "B": cb})
        rows.append(
            {
                "item": i,
                "field": field,
                "A": ca,
                "B": cb,
                "final": final,
                "error_source": source_of_error(final, key[i]) if final else "",
            }
        )
    df = pd.DataFrame(rows)

    stats = []
    for field, g in [("Tümü", df), *df.groupby("field")]:
        resolved = g[g["final"] != ""]
        shares = resolved["error_source"].value_counts(normalize=True)
        stats.append(
            {
                "alan": field,
                "n": len(g),
                "yuzde_uyum": round((g["A"] == g["B"]).mean(), 3),
                "kappa": round(cohen_kappa(list(g["A"]), list(g["B"])), 3),
                "n_cozulmus": len(resolved),
                **{
                    f"pay_{k}": round(shares.get(k, 0.0), 3)
                    for k in ("model", "anitsayac", "ikisi_de_hatali", "haber_belirsiz")
                },
            }
        )
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    pd.DataFrame(stats).to_csv(OUT / f"review_kappa_{stamp}.csv", index=False)
    pd.DataFrame(disagree, columns=["item", "field", "A", "B"]).to_csv(REVIEW / "disagreements.csv", index=False)
    print(pd.DataFrame(stats).to_string(index=False))
    print(f"kodlanmamış: {missing}, uzlaşma bekleyen: {len(disagree)} → {REVIEW / 'disagreements.csv'}")


if __name__ == "__main__":
    main()
