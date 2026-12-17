"""RQ6: önlenebilirlik ve kurumsal temas işaretlerinin haberlerdeki görünürlüğü (yalnızca makale).

Alanlar (kodlama formu B3a–B3e; extract_v3): önceki şikâyet, koruma/uzaklaştırma kararı, kararın ihlali,
KADES kullanımı, önceki tehdit/şiddet. Haberler bir temasın olmadığını nadiren yazdığından birim "haberde
geçiyor mu"dur: "var" = geçiyor, diğer her şey = geçmiyor.

Ölçüler (yalnızca iki modelle işlenmiş vakalar):
  - iki model uyumu (yüzde uyum, Cohen kappa; var / var değil)
  - oranlar: katı (iki model de "var") ve gevşek (en az biri "var"); yıl ve müdahale dönemine göre
  - aylık katı oran için yarı-binom ITS (RQ2 ile aynı tasarım: zaman, Fourier, KADES/İstanbul/ısrarlı takip)
  - görünürlük yanlılığı: katı "var" ~ iki haber (metni alınmış haber 2 mi, 1 mi) + yıl, lojistik (OR).
    Analizdeki vakaların metni alınmış haber sayısı yalnızca 1 ya da 2'dir.
  ITS ve görünürlük modeli yalnızca katı "var" sayısı en az MIN_EVENTS olan alanlarda kurulur; seyrek alanlar
  (KADES kullanımı, kararın ihlali) yalnızca betimsel raporlanır.
İnsan doğrulaması yok (RQ1 hakem örnekleminde bu alanlar kodlanmadı): sonuçlar ARA'dır.

Kullanım:
    uv run python -m anitsayac.analysis.rq6
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

from anitsayac.analysis.rq2 import END, INTERVENTIONS, START, design, tidy

PROMPT_VERSION = "extract_v3"
FIELDS = {
    "prior_complaint": "B3a önceki şikâyet",
    "protection_order": "B3b koruma/uzaklaştırma kararı",
    "protection_order_violation": "B3c kararın ihlali",
    "kades_use": "B3d KADES kullanımı",
    "prior_violence": "B3e önceki tehdit/şiddet",
}
PERIODS = [("2010-01", "KADES öncesi"), (INTERVENTIONS["kades"], "KADES–İstanbul"),
           (INTERVENTIONS["istanbul"], "İstanbul–ısrarlı takip"), (INTERVENTIONS["stalking"], "ısrarlı takip sonrası")]
OUT = Path("reports/rq6")
MIN_EVENTS = 100


def load(db_path: Path) -> tuple[pd.DataFrame, list[str]]:
    """Vaka × alan: iki modelin kararı (var mı), tarih, metni alınmış haber sayısı."""
    with sqlite3.connect(db_path) as con:
        marks = ",".join("?" * len(FIELDS))
        ex = pd.read_sql(
            f"SELECT case_id, model, field, value FROM extractions WHERE prompt_version = ? AND field IN ({marks})",
            con, params=[PROMPT_VERSION, *FIELDS])
        cases = pd.read_sql("SELECT case_id, date FROM cases", con)
        news = pd.read_sql("SELECT case_id, COUNT(*) AS n_news FROM sources"
                           " WHERE status IN ('ok_live', 'ok_wayback') GROUP BY case_id", con)
    models = sorted(ex["model"].unique())
    if len(models) != 2:
        raise ValueError(f"iki model bekleniyordu: {models}")
    ex["var"] = ex["value"] == "var"
    wide = ex.pivot_table(index=["case_id", "field"], columns="model", values="var", aggfunc="first")
    wide = wide.dropna().astype(bool).rename(columns={models[0]: "a", models[1]: "b"}).reset_index()
    wide["strict"] = wide["a"] & wide["b"]
    wide["lenient"] = wide["a"] | wide["b"]
    cases["date"] = pd.to_datetime(cases["date"], format="%d/%m/%Y", errors="coerce")
    df = wide.merge(cases, on="case_id").merge(news, on="case_id", how="left")
    df["n_news"] = df["n_news"].fillna(0).astype(int)
    df["year"] = df["date"].dt.year
    return df, models


def kappa(a: pd.Series, b: pd.Series) -> float:
    po = (a == b).mean()
    pe = a.mean() * b.mean() + (1 - a.mean()) * (1 - b.mean())
    return float((po - pe) / (1 - pe)) if pe < 1 else float("nan")


def agreement(df: pd.DataFrame, models: list[str]) -> pd.DataFrame:
    rows = []
    for field, g in df.groupby("field", sort=False):
        rows.append({
            "field": field, "label": FIELDS[field], "n": len(g),
            f"var_{models[0].split('/')[-1]}": g["a"].mean(), f"var_{models[1].split('/')[-1]}": g["b"].mean(),
            "agree": (g["a"] == g["b"]).mean(), "kappa": kappa(g["a"], g["b"]),
            "strict": g["strict"].mean(), "strict_n": int(g["strict"].sum()),
            "lenient": g["lenient"].mean(), "lenient_n": int(g["lenient"].sum()),
        })
    return pd.DataFrame(rows)


def period_of(d: pd.Series) -> pd.Series:
    month = d.dt.to_period("M")
    out = pd.Series(pd.NA, index=d.index, dtype="object")
    for start, label in PERIODS:
        out[month >= pd.Period(start, "M")] = label
    return out


def its(df: pd.DataFrame, field: str) -> pd.DataFrame:
    months = pd.period_range(START, END, freq="M")
    g = df[df["field"] == field].assign(month=lambda x: x["date"].dt.to_period("M"))
    s = g.groupby("month").agg(total=("case_id", "size"), var=("strict", "sum")).reindex(months, fill_value=0)
    X = design(len(s), s.index)
    ok = s["total"] > 0
    endog = np.column_stack([s.loc[ok, "var"], s.loc[ok, "total"] - s.loc[ok, "var"]])
    res = sm.GLM(endog, X[ok], family=sm.families.Binomial()).fit(scale="X2")
    return tidy(res, "strict_qb", field).rename(columns={"data": "field"})


def visibility(df: pd.DataFrame, field: str) -> dict:
    g = df[(df["field"] == field) & df["year"].notna()]
    X = pd.get_dummies(g["year"].astype(int), prefix="y", drop_first=True, dtype=float)
    X.insert(0, "two_news", (g["n_news"] >= 2).astype(float))
    res = sm.Logit(g["strict"].astype(float), sm.add_constant(X)).fit(disp=0, maxiter=200)
    b, (lo, hi) = res.params["two_news"], res.conf_int().loc["two_news"]
    return {"field": field, "rate_1_news": g.loc[g["n_news"] == 1, "strict"].mean(),
            "rate_2_news": g.loc[g["n_news"] >= 2, "strict"].mean(), "or_two_news": np.exp(b),
            "ci_low": np.exp(lo), "ci_high": np.exp(hi), "p": res.pvalues["two_news"]}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    df, models = load(Path("data/anitsayac.db"))
    df = df[(df["date"] >= START) & (df["date"] < pd.Period(END, "M").end_time)].copy()
    df["period"] = period_of(df["date"])

    agr = agreement(df, models)
    by_year = df.pivot_table(index="field", columns="year", values="strict", aggfunc="mean")
    by_period = df.pivot_table(index="field", columns="period", values="strict", aggfunc="mean")
    by_period = by_period[[p for _, p in PERIODS]]
    period_n = df[df["field"] == next(iter(FIELDS))].groupby("period").size()
    modelled = [f for f in FIELDS if agr.set_index("field").loc[f, "strict_n"] >= MIN_EVENTS]
    coefs = pd.concat([its(df, f) for f in modelled])
    vis = pd.DataFrame([visibility(df, f) for f in modelled])

    agr.to_csv(OUT / f"rq6_agreement_{stamp}.csv", index=False)
    by_year.to_csv(OUT / f"rq6_strict_by_year_{stamp}.csv")
    by_period.to_csv(OUT / f"rq6_strict_by_period_{stamp}.csv")
    coefs.to_csv(OUT / f"rq6_its_{stamp}.csv", index=False)
    vis.to_csv(OUT / f"rq6_visibility_{stamp}.csv", index=False)

    pd.set_option("display.width", 200)
    print("ARA SONUÇ — insan doğrulaması yok")
    print(f"vaka: {df['case_id'].nunique()}  ({df['date'].min():%Y-%m} – {df['date'].max():%Y-%m})\n")
    print(agr.drop(columns="label").round(3).to_string(index=False))
    print("\nkatı oran, döneme göre (n: " + ", ".join(f"{p} {period_n.get(p, 0)}" for _, p in PERIODS) + ")")
    print(by_period.round(3).to_string())
    print(f"\nITS (katı oran, yarı-binom OR; katı var ≥ {MIN_EVENTS} olan alanlar)")
    key = coefs[coefs["term"].str.contains("level|slope")]
    print(key[["field", "term", "ratio", "ci_low", "ci_high", "p"]].round(3).to_string(index=False))
    print("\ngörünürlük: iki haber / bir haber OR, yıl sabit etkili")
    print(vis.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
