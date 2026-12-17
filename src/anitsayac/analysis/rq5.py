"""RQ5: il × yıl düzeyinde kadın cinayeti sayısı ile TÜİK göstergelerinin ilişkisi (2016–2025; karar 18.12.2026).

Bağımlı değişken: Anıt Sayaç'ta il alanı 81 ilden birine eşlenen vakaların il-yıl sayısı (vaka yoksa 0).
Ofset: log(kadın nüfusu). Açıklayıcılar (z-puanı; IRR 1 standart sapma başınadır): kaba boşanma hızı, kaba evlenme
hızı, kadınlarda ortalama ilk evlenme yaşı, kadınların ortalama eğitim süresi (25+), kişi başına GSYH endeksi
(TR = 100); medya görünürlüğü için ilin 2016–2025 vaka başına ortalama haber bağlantısı sayısı. Yıl sabit etki.
Kentleşme kullanılmaz (2012 büyükşehir düzenlemesinden sonra ölçü bozuk; karar 18.12.2026).

Model: negatif binom GEE, il içinde değiştirilebilir (exchangeable) korelasyon, sağlam standart hatalar.
(Planlanan il rastgele etkili NB karma model Python'da yok; GEE aynı il içi bağımlılığı nüfus ortalaması düzeyinde
ele alır.) Aşırı yayılım parametresi NB GLM'den alınır. Sağlamlık: il kümeli sağlam hatalı NB GLM.
Asıl model (planlanan il rastgele etkili NB karma model) ve Moran's I: scripts/rq5_glmm.R (bu betiğin yazdığı
data/processed/rq5_panel.csv üzerinden).
Ampirik Bayes: il düzeyinde 2016–2025 oranları (yüz bin kadın başına yıllık) Poisson-gama (Marshall) yumuşatmasıyla.

Duyarlılık (--sensitivity): 2010–2025; Anıt Sayaç'ta ili boş vakalara il çıkarımında (geo/run_province.py) iki modelin
anlaştığı il atanır; GSYH ve eğitim süresi 2016 öncesinde olmadığından model boşanma, evlenme, ilk evlenme yaşı ve
görünürlükle kurulur. Panel data/processed/rq5_panel_2010.csv'ye yazılır; model scripts/rq5_glmm.R içindedir.

Kullanım:
    uv run python -m anitsayac.analysis.rq5 [--sensitivity]
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

from anitsayac.config import load_settings
from anitsayac.geo.centroids import CENTROIDS
from anitsayac.geo.provinces import PROVINCES, normalize_province

START, END = 2016, 2025
TUIK = Path("data/processed/tuik_province_year.csv")
OUT = Path("reports/rq5")
PANEL = Path("data/processed/rq5_panel.csv")
PANEL_SENS = Path("data/processed/rq5_panel_2010.csv")
PROVINCE_PROMPT = "province_v1"
SENS_START = 2010
# GSYH endeksi ve eğitim süresi il düzeyinde yalnız 2016'dan beri var; duyarlılık modeli onlarsız kurulur
SENS_COVARIATES = ["divorce_rate", "marriage_rate", "first_marriage_age_f", "links_per_case"]
COVARIATES = ["divorce_rate", "marriage_rate", "first_marriage_age_f", "schooling_years_f", "gdp_pc_index",
              "links_per_case"]


def extracted_provinces(con: sqlite3.Connection) -> dict[str, str]:
    """İl çıkarımında (province_v1) iki modelin aynı ili verdiği vakalar: case_id → il."""
    models = load_settings().llm.extract_models
    got: dict[str, dict[str, str]] = {}
    for case_id, model, value in con.execute("SELECT case_id, model, value FROM province WHERE prompt_version = ?",
                                             (PROVINCE_PROMPT,)):
        got.setdefault(case_id, {})[model] = value
    out = {}
    for case_id, by_model in got.items():
        vals = {by_model.get(m) for m in models}
        if len(vals) == 1 and (v := vals.pop()) in PROVINCES:
            out[case_id] = v
    return out


def load_panel(db_path: Path = Path("data/anitsayac.db"), start: int = START, end: int = END,
               covariates: list[str] = COVARIATES, extracted: bool = False) -> pd.DataFrame:
    """extracted=True: Anıt Sayaç'ta ili boş/belirsiz vakalara, iki modelin anlaştığı çıkarılmış il atanır."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        cases = pd.read_sql("SELECT case_id, location, date FROM cases", con)
        links = pd.read_sql("SELECT case_id, COUNT(*) AS n_links FROM sources GROUP BY case_id", con)
        filled = extracted_provinces(con) if extracted else {}
    cases["year"] = pd.to_datetime(cases["date"], format="%d/%m/%Y", errors="coerce").dt.year
    cases["province"] = cases["location"].fillna("").map(normalize_province)
    cases["province"] = cases["province"].fillna(cases["case_id"].map(filled).astype(object))
    cases = cases[cases["year"].between(start, end) & cases["province"].isin(PROVINCES)]
    cases = cases.merge(links, on="case_id", how="left").fillna({"n_links": 0})
    counts = cases.groupby(["province", "year"]).size().rename("cases")
    visibility = cases.groupby("province")["n_links"].mean().rename("links_per_case")
    tuik = pd.read_csv(TUIK)
    panel = tuik[tuik["year"].between(start, end)].merge(counts, on=["province", "year"], how="left")
    panel = panel.fillna({"cases": 0}).merge(visibility, on="province", how="left")
    if panel[["cases", "pop_female", *covariates]].isna().any().any():
        raise ValueError("panelde eksik değer var")
    return panel


def write_sensitivity_panel() -> None:
    """2010–2025, eksik il model çıkarımıyla doldurulmuş panel (yalnız 2010'dan beri olan TÜİK göstergeleri)."""
    panel = load_panel(start=SENS_START, covariates=SENS_COVARIATES, extracted=True)
    lat_lon = pd.DataFrame([(p, *CENTROIDS[p]) for p in PROVINCES], columns=["province", "lat", "lon"])
    panel.merge(lat_lon, on="province").to_csv(PANEL_SENS, index=False)
    by_year = panel.groupby("year")["cases"].sum().astype(int)
    print(f"duyarlılık paneli {SENS_START}–{END}: {len(panel)} il-yıl, vaka {int(panel['cases'].sum())}; "
          f"yıllara göre: {by_year.to_dict()}")


def fit(panel: pd.DataFrame):
    d = panel.copy()
    for c in COVARIATES:
        d[c] = (d[c] - d[c].mean()) / d[c].std()
    d["offset"] = np.log(d["pop_female"])
    formula = "cases ~ " + " + ".join(COVARIATES) + " + C(year)"
    nb = smf.negativebinomial(formula, data=d, offset=d["offset"]).fit(disp=0, maxiter=500)
    alpha = float(nb.params["alpha"])
    gee = smf.gee(formula, groups="province", data=d, offset=d["offset"],
                  family=sm.families.NegativeBinomial(alpha=alpha),
                  cov_struct=sm.cov_struct.Exchangeable()).fit()
    glm = smf.glm(formula, data=d, offset=d["offset"], family=sm.families.NegativeBinomial(alpha=alpha)).fit(
        cov_type="cluster", cov_kwds={"groups": pd.factorize(d["province"])[0]})
    return gee, glm, alpha


def tidy(res, model: str) -> pd.DataFrame:
    ci = res.conf_int().loc[COVARIATES]
    return pd.DataFrame({"model": model, "term": COVARIATES, "irr": np.exp(res.params[COVARIATES].values),
                         "ci_low": np.exp(ci.iloc[:, 0].values), "ci_high": np.exp(ci.iloc[:, 1].values),
                         "p": res.pvalues[COVARIATES].values})


def empirical_bayes(panel: pd.DataFrame) -> pd.DataFrame:
    """Marshall (1991) global Poisson-gama yumuşatması; oran yüz bin kadın başına yıllık."""
    g = panel.groupby("province").agg(cases=("cases", "sum"), exposure=("pop_female", "sum"))
    r = g["cases"] / g["exposure"]
    m = g["cases"].sum() / g["exposure"].sum()
    s2 = (g["exposure"] * (r - m) ** 2).sum() / g["exposure"].sum() - m / g["exposure"].mean()
    s2 = max(s2, 0.0)
    w = s2 / (s2 + m / g["exposure"])
    g["raw_rate"] = r * 1e5
    g["eb_rate"] = (w * r + (1 - w) * m) * 1e5
    return g.sort_values("eb_rate", ascending=False)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    panel = load_panel()
    gee, glm, alpha = fit(panel)
    coefs = pd.concat([tidy(gee, "nb_gee_exchangeable"), tidy(glm, "nb_glm_cluster")])
    eb = empirical_bayes(panel)
    corr = panel[COVARIATES].corr()

    coefs.to_csv(OUT / f"rq5_coefficients_{stamp}.csv", index=False)
    eb.to_csv(OUT / f"rq5_eb_rates_{stamp}.csv")
    corr.to_csv(OUT / f"rq5_covariate_corr_{stamp}.csv")
    # R tarafı (rq5_glmm.R) için: il-yıl toplu sayılar + il merkezi koordinatları (kişisel veri içermez)
    lat_lon = pd.DataFrame([(p, *CENTROIDS[p]) for p in PROVINCES], columns=["province", "lat", "lon"])
    panel.merge(lat_lon, on="province").to_csv(PANEL, index=False)

    pd.set_option("display.width", 200)
    print(f"panel: {panel['province'].nunique()} il × {panel['year'].nunique()} yıl = {len(panel)}; "
          f"vaka {int(panel['cases'].sum())}; sıfır il-yıl {(panel['cases'] == 0).mean():.1%}; NB alfa {alpha:.3f}")
    print(coefs.round(3).to_string(index=False))
    print("\nampirik Bayes oranı (yüz bin kadın başına yıllık), ilk ve son 5")
    print(pd.concat([eb.head(5), eb.tail(5)]).round(2).to_string())
    print("\naçıklayıcılar arası korelasyon")
    print(corr.round(2).to_string())


if __name__ == "__main__":
    import sys

    write_sensitivity_panel() if "--sensitivity" in sys.argv else main()
