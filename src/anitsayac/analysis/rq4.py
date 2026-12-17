"""RQ4 (daraltılmış, karar 17.12.2026): dikkat eşitsizliği — Anıt Sayaç kaydında ikinci kaynak linki var mı?

Kayıtların çoğunda tek link olduğundan (yaklaşık %94) haber sayısı modeli yerine lojistik regresyon:
    iki_link ~ mağdur yaş grubu + fail ilişkisi + öldürülme şekli + yıl (sabit etki)
Örneklem: en az bir linki olan, 2010–2025 tarihli vakalar. Açıklayıcılar Anıt Sayaç'ın kendi değerleridir
(enriched.original); model değerleri kullanılmaz, çünkü haber metni arttıkça modelin doldurduğu alan da artar.
Bağımlı değişken Anıt Sayaç'ın kaynak gösterme pratiğini de yansıtır (Sınırlılık).
Yaş 2010–2017 kayıtlarının neredeyse tamamında boş olduğundan "yaş bilinmiyor" yılla çakışır ve yorumlanmaz;
sağlamlık için model 2018–2025 alt örnekleminde (yaş dolu) yeniden kurulur.

Kullanım:
    uv run python -m anitsayac.analysis.rq4
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from anitsayac.analysis.rq2 import END, START
from anitsayac.extract.schema import UNKNOWN

OUT = Path("reports/rq4")
AGE_COMPLETE_FROM = 2018
RELATION_GROUP = {
    "koca": "partner", "sevgili": "partner", "nişanlı": "partner",
    "eski koca": "eski partner", "eski sevgili": "eski partner",
    "baba": "aile", "oğul": "aile", "kardeş": "aile", "diğer akraba": "aile",
    "tanıdık": "tanıdık/yabancı", "yabancı": "tanıdık/yabancı",
}
METHOD_GROUP = {"ateşli silah": "ateşli silah", "kesici alet": "kesici alet"}
REFERENCE = {"age": "reşit", "relation": "partner", "method": "ateşli silah"}


def load(db_path: Path) -> pd.DataFrame:
    with sqlite3.connect(db_path) as con:
        cases = pd.read_sql("SELECT case_id, date FROM cases", con)
        links = pd.read_sql("SELECT case_id, COUNT(*) AS n_links FROM sources GROUP BY case_id", con)
        orig = pd.read_sql(
            "SELECT case_id, field, original FROM enriched"
            " WHERE field IN ('victim_age_group', 'perpetrator_relation', 'method')", con,
        ).pivot(index="case_id", columns="field", values="original").reset_index()
    cases["date"] = pd.to_datetime(cases["date"], format="%d/%m/%Y", errors="coerce")
    df = cases.merge(links, on="case_id").merge(orig, on="case_id", how="left")
    df = df[(df["date"] >= START) & (df["date"] < pd.Period(END, "M").end_time)].copy()
    df["two_links"] = (df["n_links"] >= 2).astype(int)
    df["year"] = df["date"].dt.year
    df["age"] = df["victim_age_group"].where(df["victim_age_group"].isin(["reşit", "reşit değil"]), UNKNOWN)
    df["relation"] = df["perpetrator_relation"].map(RELATION_GROUP).fillna(UNKNOWN)
    df["method"] = df["method"].map(method_group)
    return df


def method_group(value: str | float) -> str:
    if not isinstance(value, str) or value == UNKNOWN:
        return UNKNOWN
    return METHOD_GROUP.get(value, "diğer")


def fit(df: pd.DataFrame):
    terms = " + ".join(f"C({v}, Treatment('{ref}'))" for v, ref in REFERENCE.items())
    return smf.logit(f"two_links ~ {terms} + C(year)", data=df).fit(disp=0, maxiter=200)


def tidy(res) -> pd.DataFrame:
    keep = [t for t in res.params.index if not t.startswith("C(year)") and t != "Intercept"]
    ci = res.conf_int().loc[keep]
    names = [t.split("(")[1].split(",")[0] + ": " + t.split("[T.")[1].rstrip("]") for t in keep]
    return pd.DataFrame({
        "term": names, "or": np.exp(res.params[keep].values), "ci_low": np.exp(ci.iloc[:, 0].values),
        "ci_high": np.exp(ci.iloc[:, 1].values), "p": res.pvalues[keep].values,
    })


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    df = load(Path("data/anitsayac.db"))

    desc = pd.concat([
        df.groupby(v)["two_links"].agg(n="size", two_links="sum", share="mean").assign(variable=v)
        for v in REFERENCE
    ]).reset_index(names="level")[["variable", "level", "n", "two_links", "share"]]
    res = fit(df)
    sub = df[(df["year"] >= AGE_COMPLETE_FROM) & (df["age"] != UNKNOWN)]
    res_sub = fit(sub)
    coefs = pd.concat([tidy(res).assign(sample="2010-2025"), tidy(res_sub).assign(sample=f"{AGE_COMPLETE_FROM}-2025")])

    desc.to_csv(OUT / f"rq4_descriptives_{stamp}.csv", index=False)
    coefs.to_csv(OUT / f"rq4_logit_{stamp}.csv", index=False)
    pd.set_option("display.width", 200)
    print(f"vaka: {len(df)}; iki link: {df['two_links'].sum()} ({df['two_links'].mean():.1%}); "
          f"yalancı R² {res.prsquared:.3f}\n")
    print(desc.round(3).to_string(index=False))
    print(f"\nlojistik (OR; referans: {', '.join(f'{k} = {v}' for k, v in REFERENCE.items())}; yıl sabit etkili)")
    print(coefs.round(3).to_string(index=False))
    print(f"\n{AGE_COMPLETE_FROM}-2025 alt örneklem: {len(sub)} vaka, iki link {sub['two_links'].sum()}")


if __name__ == "__main__":
    main()
