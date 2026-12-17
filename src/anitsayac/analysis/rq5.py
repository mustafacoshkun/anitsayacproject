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

Kullanım:
    uv run python -m anitsayac.analysis.rq5
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

from anitsayac.geo.centroids import CENTROIDS
from anitsayac.geo.provinces import PROVINCES, normalize_province

START, END = 2016, 2025
TUIK = Path("data/processed/tuik_province_year.csv")
OUT = Path("reports/rq5")
PANEL = Path("data/processed/rq5_panel.csv")
COVARIATES = ["divorce_rate", "marriage_rate", "first_marriage_age_f", "schooling_years_f", "gdp_pc_index",
              "links_per_case"]


def load_panel(db_path: Path = Path("data/anitsayac.db")) -> pd.DataFrame:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        cases = pd.read_sql("SELECT case_id, location, date FROM cases", con)
        links = pd.read_sql("SELECT case_id, COUNT(*) AS n_links FROM sources GROUP BY case_id", con)
    cases["year"] = pd.to_datetime(cases["date"], format="%d/%m/%Y", errors="coerce").dt.year
    cases["province"] = cases["location"].fillna("").map(normalize_province)
    cases = cases[cases["year"].between(START, END) & cases["province"].isin(PROVINCES)]
    cases = cases.merge(links, on="case_id", how="left").fillna({"n_links": 0})
    counts = cases.groupby(["province", "year"]).size().rename("cases")
    visibility = cases.groupby("province")["n_links"].mean().rename("links_per_case")
    tuik = pd.read_csv(TUIK)
    panel = tuik[tuik["year"].between(START, END)].merge(counts, on=["province", "year"], how="left")
    panel = panel.fillna({"cases": 0}).merge(visibility, on="province", how="left")
    if panel[["cases", "pop_female", *COVARIATES]].isna().any().any():
        raise ValueError("panelde eksik değer var")
    return panel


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
    main()
