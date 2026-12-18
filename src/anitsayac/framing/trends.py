"""Çerçevelerin sıklığı ve yıllara göre değişimi (RQ3; karar 18.12.2026: yayın organı karma modeli yerine).

Haber yılı: haberin bağlı olduğu en erken vakanın yılı; 2010–2025. Katı ölçü: iki modelin de "var" dediği haber
(payda: iki modelle işlenen tüm haberler); gevşek ölçü: en az bir model "var". Yıllık değişim: katı ölçü üzerinde
yıl (sürekli) + başlık ve spot uzunluğu (100 karakter) ile lojistik regresyon; OR bir yıllık değişimdir.
Varsayılan sürüm kurallı sonuçtur (framing_v1_r1).

Çıktı: reports/rq3/frame_trends_<tarih>.csv, frame_by_year_<tarih>.csv (yalnız oranlar)

Kullanım:
    uv run python -m anitsayac.framing.trends
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

from anitsayac.config import load_settings
from anitsayac.framing import run_framing as rf
from anitsayac.framing.apply_rules import RULE_VERSION
from anitsayac.framing.schema import FRAMING_FIELDS, PRESENT
from anitsayac.store.db import connect

OUT = Path("reports/rq3")
START, END = 2010, 2025


def news_years(con) -> dict[str, int]:
    rows = con.execute("SELECT s.url, c.date FROM sources s JOIN cases c USING (case_id)").fetchall()
    df = pd.DataFrame(rows, columns=["url", "date"])
    df["news_id"] = df["url"].map(rf.news_id_for)
    df["date"] = pd.to_datetime(df["date"], format="%d/%m/%Y", errors="coerce")
    return df.groupby("news_id")["date"].min().dt.year.dropna().astype(int).to_dict()


def main() -> None:
    models = load_settings().llm.extract_models
    con = connect()
    news = rf.load_news()
    years = news_years(con)
    rows = con.execute("SELECT news_id, model, field, value FROM framing WHERE prompt_version = ?",
                       (RULE_VERSION,)).fetchall()
    df = pd.DataFrame(rows, columns=["news_id", "model", "field", "value"])
    df = df[df["model"].isin(models) & df["news_id"].isin(news)]
    wide = df.pivot_table(index=["news_id", "field"], columns="model", values="value", aggfunc="first").dropna()
    present = wide.eq(PRESENT)
    out = pd.DataFrame({"strict": present.all(axis=1), "lenient": present.any(axis=1)}).reset_index()
    out["year"] = out["news_id"].map(years)
    out["length"] = out["news_id"].map(lambda n: len(news[n]))
    out = out[out["year"].between(START, END)]

    stats = []
    for spec in FRAMING_FIELDS:
        d = out[out["field"] == spec.key]
        x = sm.add_constant(np.column_stack([d["year"] - START, d["length"] / 100]))
        fit = sm.Logit(d["strict"].astype(float), x).fit(disp=0)
        b, se = fit.params.iloc[1], fit.bse.iloc[1]
        stats.append({"field": spec.key, "n": len(d), "strict": d["strict"].mean(), "lenient": d["lenient"].mean(),
                      "or_year": np.exp(b), "ci_low": np.exp(b - 1.96 * se), "ci_high": np.exp(b + 1.96 * se),
                      "p": fit.pvalues.iloc[1]})
    any_frame = out[out["field"].isin(["cinnet", "kiskanclik", "namus", "tartisma", "ayrilik", "tahrik"])]
    any_strict = any_frame.groupby("news_id")["strict"].any()
    by_year = out.pivot_table(index="year", columns="field", values="strict", aggfunc="mean")
    by_year["n_news"] = out.groupby("year")["news_id"].nunique()

    stamp = date.today().strftime("%Y%m%d")
    OUT.mkdir(parents=True, exist_ok=True)
    stats = pd.DataFrame(stats)
    stats.to_csv(OUT / f"frame_trends_{stamp}.csv", index=False)
    by_year.to_csv(OUT / f"frame_by_year_{stamp}.csv")
    pd.set_option("display.width", 200)
    print(f"haber {out['news_id'].nunique()} ({START}–{END}); en az bir gerekçelendirici çerçeve (katı): "
          f"{any_strict.mean():.1%}")
    print(stats.round(3).to_string(index=False))
    print(by_year.round(3).to_string())


if __name__ == "__main__":
    main()
