"""TÜİK il düzeyi tablolarını il × yıl biçimine çevirir (RQ5). Kişisel veri içermez.

Girdi (TÜİK veri portalından elle indirilen .xls; `data/external/tuik/`):
  - il_cinsiyet_merkez_koy_yogunluk.xls: "İl ve cinsiyete göre il/ilçe merkezi, belde/köy nüfusu ve nüfus
    yoğunluğu, 2007-2025" → toplam ve kadın nüfus, kentleşme oranı (il/ilçe merkezlerinde yaşayanların payı)

Çıktı: data/processed/tuik_province_year.csv (province, year, pop_total, pop_female, urban_share).

Kullanım:
    uv run python -m anitsayac.tuik.load
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from anitsayac.geo.provinces import PROVINCES, normalize_province

TUIK_DIR = Path("data/external/tuik")
OUT = Path("data/processed/tuik_province_year.csv")


def population(path: Path = TUIK_DIR / "il_cinsiyet_merkez_koy_yogunluk.xls") -> pd.DataFrame:
    raw = pd.read_excel(path, header=None, engine="xlrd")
    df = raw.iloc[4:, [0, 1, 2, 4, 6]].copy()
    df.columns = ["year", "province", "pop_total", "pop_female", "pop_center"]
    df["year"] = pd.to_datetime(df["year"], errors="coerce").dt.year.ffill()
    df = df[df["province"].notna() & df["pop_total"].notna()]
    df = df[~df["province"].astype(str).str.startswith("Toplam")]
    df["province"] = df["province"].astype(str).str.strip().map(normalize_province)
    df = df[df["province"].isin(PROVINCES)].copy()
    for c in ("pop_total", "pop_female", "pop_center"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["urban_share"] = df["pop_center"] / df["pop_total"]
    df["year"] = df["year"].astype(int)
    return df[["province", "year", "pop_total", "pop_female", "urban_share"]]


def main() -> None:
    pop = population()
    counts = pop.groupby("year")["province"].nunique()
    if (counts != 81).any() or pop.duplicated(["province", "year"]).any():
        raise ValueError(f"beklenmeyen il sayısı ya da tekrar: {counts[counts != 81].to_dict()}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pop.sort_values(["province", "year"]).to_csv(OUT, index=False)
    print(f"{len(pop)} satır, yıllar {pop['year'].min()}–{pop['year'].max()}, 81 il; yazıldı: {OUT}")
    print(pop[pop["year"] == 2025].nlargest(3, "pop_total").to_string(index=False))


if __name__ == "__main__":
    main()
