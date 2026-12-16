"""RQ2: zenginleştirmenin eksik alanları doldurma oranı (RQ2a) ve zamansal bulgulara etkisi (RQ2b).

RQ2a: alan × yıl doldurma oranı = model anlaşmasıyla doldurulan / Anıt Sayaç'ta bilinmeyen.
RQ2b: 2010-01 – 2025-12 aylık seriler, kesintili zaman serisi (ITS):
  - aylık toplam vaka: negatif binom regresyon (oran oranı, IRR)
  - aylık yakın partner cinayeti (koca, eski koca, sevgili, eski sevgili, nişanlı): NB (IRR).
    Toplam vaka sayısı zenginleştirmeyle değişmez; partner serisi fail ilişkisi doldurulunca değişir.
  - aylık korunma talebi oranı: yarı-binom (quasi-binomial) GLM (odds oranı, OR)
  Açıklayıcılar: doğrusal zaman, 2 çift Fourier terimi (12 ay), her müdahale için seviye ve eğim.
  Müdahaleler: KADES (2018-03), İstanbul Sözleşmesi'nden çekilme (2021-07), ısrarlı takip (2022-05).
  Sağlamlık: (i) gecikmeli bağımlı değişkenli NB (INGARCH(1,0) benzeri),
  (ii) PELT ile veri güdümlü değişim noktaları (ruptures).
Her model özgün ve zenginleştirilmiş veriyle ayrı kurulur.

Kullanım:
    uv run python -m anitsayac.analysis.rq2
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import ruptures as rpt  # noqa: E402
import statsmodels.api as sm  # noqa: E402

from anitsayac.analysis import protection_check as pc  # noqa: E402
from anitsayac.extract.schema import UNKNOWN  # noqa: E402

START, END = "2010-01", "2025-12"
INTERVENTIONS = {"kades": "2018-03", "istanbul": "2021-07", "stalking": "2022-05"}
OUT = Path("reports/rq2")


def load(db_path: Path) -> pd.DataFrame:
    with sqlite3.connect(db_path) as con:
        cases = pd.read_sql("SELECT case_id, date FROM cases", con)
        enr = pd.read_sql("SELECT * FROM enriched", con)
    cases["date"] = pd.to_datetime(cases["date"], format="%d/%m/%Y", errors="coerce")
    return enr.merge(cases, on="case_id")


def add_verified(df: pd.DataFrame, final: dict[str, str]) -> pd.DataFrame:
    """`verified`: korunma talebindeki model değişiklikleri elle doğrulanmış değerle değiştirilmiş veri."""
    changed = (df["field"] == "protection_request") & (df["source"] == "models_agree")
    if missing := set(df.loc[changed, "case_id"]) - set(final):
        raise ValueError(f"elle kontrol edilmemiş {len(missing)} korunma talebi değişikliği var")
    checked = df.loc[changed, "case_id"].map(final).replace("belirtilmemis", UNKNOWN)
    return df.assign(verified=df["enriched"].mask(changed, checked.reindex(df.index)))


def fill_rates(df: pd.DataFrame) -> pd.DataFrame:
    d = df[df["original"] == UNKNOWN].copy()
    d["year"] = d["date"].dt.year
    d["filled"] = d["source"] == "models_agree"
    by_year = d.groupby(["field", "year"])["filled"].mean().unstack("year")
    overall = d.groupby("field")["filled"].agg(["mean", "sum", "count"])
    return by_year, overall


def design(n_months: int, months: pd.PeriodIndex) -> pd.DataFrame:
    t = np.arange(1, n_months + 1)
    X = pd.DataFrame({"time": t}, index=months)
    for k in (1, 2):
        X[f"sin{k}"] = np.sin(2 * np.pi * k * t / 12)
        X[f"cos{k}"] = np.cos(2 * np.pi * k * t / 12)
    for name, start in INTERVENTIONS.items():
        level = (months >= pd.Period(start, "M")).astype(int)
        X[f"{name}_level"] = level
        X[f"{name}_slope"] = np.cumsum(level) * level
    return sm.add_constant(X)


PARTNER = {"koca", "eski koca", "sevgili", "eski sevgili", "nişanlı"}


def monthly(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Aylık toplam vaka, korunma talebi 'var' sayısı ve yakın partner cinayeti sayısı."""
    months = pd.period_range(START, END, freq="M")
    d = df.copy()
    d["month"] = d["date"].dt.to_period("M")
    prot = d[d["field"] == "protection_request"].groupby("month").agg(
        total=("case_id", "size"), var=(col, lambda s: (s == "var").sum())
    )
    partner = d[d["field"] == "perpetrator_relation"].groupby("month")[col].agg(
        lambda s: s.isin(PARTNER).sum()
    ).rename("partner")
    return prot.join(partner).reindex(months, fill_value=0)


def fit_its(series: pd.DataFrame) -> dict[str, pd.DataFrame]:
    X = design(len(series), series.index)
    y = series["total"].to_numpy()
    out = {}
    nb = sm.NegativeBinomial(y, X).fit(disp=0, maxiter=200)
    out["total_nb"] = nb
    Xl = X.iloc[1:].assign(lag_log=np.log1p(y[:-1]))
    out["total_nb_lag"] = sm.NegativeBinomial(y[1:], Xl).fit(disp=0, maxiter=200)
    out["partner_nb"] = sm.NegativeBinomial(series["partner"].to_numpy(), X).fit(disp=0, maxiter=200)
    ok = series["total"] > 0
    endog = np.column_stack([series.loc[ok, "var"], series.loc[ok, "total"] - series.loc[ok, "var"]])
    out["protection_qb"] = sm.GLM(endog, X[ok], family=sm.families.Binomial()).fit(scale="X2")
    return out


def tidy(res, model: str, data: str) -> pd.DataFrame:
    params = res.params.drop(labels=["alpha"], errors="ignore")
    ci = res.conf_int().loc[params.index]
    return pd.DataFrame({
        "model": model, "data": data, "term": params.index,
        "ratio": np.exp(params.values), "ci_low": np.exp(ci.iloc[:, 0].values),
        "ci_high": np.exp(ci.iloc[:, 1].values), "p": res.pvalues.loc[params.index].values,
    })


def pelt(series: pd.Series) -> list[str]:
    y = series.to_numpy(dtype=float).reshape(-1, 1)
    bkps = rpt.Pelt(model="l2", min_size=12).fit(y).predict(pen=np.log(len(y)) * y.var() * 2)
    return [str(series.index[b]) for b in bkps[:-1]]


def heatmap(by_year: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(10, 3.2))
    im = ax.imshow(by_year.to_numpy(dtype=float), aspect="auto", cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(by_year.shape[1]), [str(c) for c in by_year.columns], rotation=90, fontsize=7)
    ax.set_yticks(range(by_year.shape[0]), by_year.index, fontsize=8)
    fig.colorbar(im, ax=ax, label="doldurma oranı")
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    df = load(Path("data/anitsayac.db"))
    coverage = (df.groupby("case_id")["n_models"].first() == 2).mean()

    by_year, overall = fill_rates(df)
    by_year.to_csv(OUT / f"fill_rate_by_year_{stamp}.csv")
    overall.to_csv(OUT / f"fill_rate_overall_{stamp}.csv")
    heatmap(by_year, OUT / f"fill_rate_heatmap_{stamp}.png")

    tables, breaks = [], []
    versions = ["original", "enriched"]
    if pc.CHECK_DB.exists():
        con = pc.open_db(pc.CHECK_DB)
        final = pc.final_values(con)
        con.close()
        if final:
            df = add_verified(df, final)
            versions.append("verified")
    for data in versions:
        series = monthly(df, data)
        for model, res in fit_its(series).items():
            tables.append(tidy(res, model, data))
        breaks.append({"data": data, "series": "total", "pelt": "; ".join(pelt(series["total"]))})
        breaks.append({"data": data, "series": "partner", "pelt": "; ".join(pelt(series["partner"]))})
        rate = (series["var"] / series["total"].replace(0, np.nan)).fillna(0)
        breaks.append({"data": data, "series": "protection_rate", "pelt": "; ".join(pelt(rate))})
    coefs = pd.concat(tables)
    coefs.to_csv(OUT / f"its_coefficients_{stamp}.csv", index=False)
    pd.DataFrame(breaks).to_csv(OUT / f"pelt_breakpoints_{stamp}.csv", index=False)

    key = coefs[coefs["term"].str.contains("level|slope")]
    print(f"iki modelle işlenmiş vaka oranı: {coverage:.1%}" + ("  (ARA SONUÇ)" if coverage < 0.99 else ""))
    print(overall.round(3).to_string())
    print(key.round(3).to_string(index=False))
    print(pd.DataFrame(breaks).to_string(index=False))


if __name__ == "__main__":
    main()
