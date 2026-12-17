"""TÜİK il düzeyi tablolarını il × yıl biçimine çevirir (RQ5). Kişisel veri içermez.

Girdi (TÜİK veri portalından elle indirilen .xls; `data/external/tuik/`):
  - il_cinsiyet_merkez_koy_yogunluk.xls: "İl ve cinsiyete göre il/ilçe merkezi, belde/köy nüfusu ve nüfus
    yoğunluğu, 2007-2025" → toplam ve kadın nüfus, kentleşme oranı (il/ilçe merkezlerinde yaşayanların payı)
  - kaba_bosanma_hizi.xls, kaba_evlenme_hizi.xls: illere göre kaba boşanma / evlenme hızı (binde), 2001-2025
  - ilk_evlenme_yasi.xls: il ve cinsiyete göre ortalama ilk evlenme yaşı, 2001-2025 (yalnız kadın sütunları)
  - kisi_basi_gsyh_endeks.xlsx: kişi başına GSYH endeksi (cari fiyatlarla, Türkiye = 100), İBBS-3 (il), her yıl ayrı
    sayfada; inen dosyada 2016-2025 var
  - ortalama_egitim_suresi.xlsx: 25+ yaş ortalama eğitim süresi (yıl), il ve cinsiyete göre, her yıl ayrı sayfada,
    2016-2025 (yalnız kadın sütunu)
  Evlenme ve boşanma tabloları olay yerine göredir.

Çıktı: data/processed/tuik_province_year.csv (province, year, pop_total, pop_female, urban_share,
divorce_rate, marriage_rate, first_marriage_age_f, gdp_pc_index,
schooling_years_f).

Kullanım:
    uv run python -m anitsayac.tuik.load
"""

from __future__ import annotations

import re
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


def year_of(cell) -> int | None:
    """"2024", 2024.0 ya da "2024(r)" → 2024."""
    m = re.match(r"\s*(\d{4})", str(cell))
    return int(m.group(1)) if m and 2000 <= int(m.group(1)) <= 2100 else None


def wide_by_year(path: Path, name: str, sex_col: str | None = None) -> pd.DataFrame:
    """İl satırları × yıl sütunları olan tabloyu uzun biçime çevirir. sex_col verilirse yalnız o cinsiyet sütunu."""
    raw = pd.read_excel(path, header=None, engine="xlrd")
    header = next(i for i in range(10) if sum(year_of(c) is not None for c in raw.iloc[i, 1:]) >= 5)
    years = raw.iloc[header].map(year_of).ffill()
    cols = [j for j in range(1, raw.shape[1]) if pd.notna(years[j])]
    if sex_col:
        sex = raw.iloc[header + 1].fillna("").astype(str)
        cols = [j for j in cols if sex[j].startswith(sex_col)]
    rows = []
    for i in range(header + 1, raw.shape[0]):
        province = normalize_province(str(raw.iat[i, 0]).strip())
        if province not in PROVINCES:
            continue
        for j in cols:
            rows.append((province, int(years[j]), pd.to_numeric(raw.iat[i, j], errors="coerce")))
    out = pd.DataFrame(rows, columns=["province", "year", name])
    if out.duplicated(["province", "year"]).any():
        raise ValueError(f"{path.name}: tekrar eden il-yıl")
    return out


def gdp_index(path: Path = TUIK_DIR / "kisi_basi_gsyh_endeks.xlsx") -> pd.DataFrame:
    rows = []
    for sheet, raw in pd.read_excel(path, sheet_name=None, header=None).items():
        year = next(year_of(str(c).split(":")[-1]) for c in raw[0] if str(c).startswith("Zaman"))
        for level, place, value in raw.iloc[:, :3].itertuples(index=False):
            if str(level).startswith("[3]"):
                province = normalize_province(str(place).split("]", 1)[-1].strip())
                if province not in PROVINCES:
                    raise ValueError(f"{sheet}: eşlenemeyen il {place!r}")
                rows.append((province, year, pd.to_numeric(value, errors="coerce")))
    out = pd.DataFrame(rows, columns=["province", "year", "gdp_pc_index"])
    if out.duplicated(["province", "year"]).any() or (out.groupby("year").size() != 81).any():
        raise ValueError("GSYH endeksi: il sayısı 81 değil ya da tekrar var")
    return out


def schooling(path: Path = TUIK_DIR / "ortalama_egitim_suresi.xlsx") -> pd.DataFrame:
    rows = []
    for sheet, raw in pd.read_excel(path, sheet_name=None, header=None).items():
        year = next(year_of(str(c).split(":")[-1]) for c in raw[0] if str(c).startswith("Zaman"))
        head = next(i for i in range(raw.shape[0]) if str(raw.iat[i, 0]).strip() == "Cinsiyet")
        col = next(j for j in range(raw.shape[1]) if str(raw.iat[head, j]).strip() == "Kadın")
        start = next(i for i in range(head, raw.shape[0]) if "İBBS-3" in str(raw.iat[i, 0]))
        for i in range(start + 1, raw.shape[0]):
            name = str(raw.iat[i, 0]).strip()
            if name.startswith("Düzey") or name == "nan":
                break
            province = normalize_province(name)
            if province not in PROVINCES:
                raise ValueError(f"{sheet}: eşlenemeyen il {name!r}")
            rows.append((province, year, pd.to_numeric(raw.iat[i, col], errors="coerce")))
    out = pd.DataFrame(rows, columns=["province", "year", "schooling_years_f"])
    if out.duplicated(["province", "year"]).any() or (out.groupby("year").size() != 81).any():
        raise ValueError("eğitim süresi: il sayısı 81 değil ya da tekrar var")
    return out


def main() -> None:
    pop = population()
    for name, f, sex in (("divorce_rate", "kaba_bosanma_hizi.xls", None),
                         ("marriage_rate", "kaba_evlenme_hizi.xls", None),
                         ("first_marriage_age_f", "ilk_evlenme_yasi.xls", "Kadın")):
        pop = pop.merge(wide_by_year(TUIK_DIR / f, name, sex), on=["province", "year"], how="left")
    pop = pop.merge(gdp_index(), on=["province", "year"], how="left")
    pop = pop.merge(schooling(), on=["province", "year"], how="left")
    counts = pop.groupby("year")["province"].nunique()
    if (counts != 81).any() or pop.duplicated(["province", "year"]).any():
        raise ValueError(f"beklenmeyen il sayısı ya da tekrar: {counts[counts != 81].to_dict()}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pop.sort_values(["province", "year"]).to_csv(OUT, index=False)
    print(f"{len(pop)} satır, yıllar {pop['year'].min()}–{pop['year'].max()}, 81 il; yazıldı: {OUT}")
    print(pop.drop(columns="province").groupby("year").count().loc[[2007, 2015, 2016, 2025]].to_string())
    top = pop[pop["year"] == 2025].nlargest(3, "schooling_years_f")
    print(top[["province", "gdp_pc_index", "schooling_years_f"]].to_string(index=False))


if __name__ == "__main__":
    main()
