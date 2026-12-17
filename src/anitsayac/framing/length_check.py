"""Metin uzunluğu kontrolü (RQ3): başlık + spot uzunluğu arttıkça "var" oranı artıyor mu?

Uzunluk = modele verilen metnin karakter sayısı. Haberler uzunluğa göre beşte birlik dilimlere ayrılır; her model
ve alan için dilim başına "var" oranı ve lojistik regresyonla 100 karakter başına odds oranı yazılır.
"bilinmiyor" kararlar paydadan çıkarılır. Varsayılan sürüm kurallı sonuçtur (framing_v1_r1).

Kullanım:
    uv run python -m anitsayac.framing.length_check [--version framing_v1]
"""

from __future__ import annotations

import argparse
import csv
from datetime import date
from pathlib import Path

import numpy as np
import statsmodels.api as sm

from anitsayac.config import load_settings
from anitsayac.framing import run_framing as rf
from anitsayac.framing.apply_rules import RULE_VERSION
from anitsayac.framing.schema import ABSENT, FRAMING_FIELDS, PRESENT
from anitsayac.store.db import connect

OUT_DIR = Path("reports/rq3")
N_BINS = 5


def length_bins(lengths: dict[str, int]) -> tuple[dict[str, int], list[float]]:
    """news_id → dilim (0..N_BINS-1) ve dilim sınırları."""
    values = np.array(list(lengths.values()))
    edges = list(np.quantile(values, np.linspace(0, 1, N_BINS + 1)))
    inner = edges[1:-1]
    return {k: int(np.searchsorted(inner, v, side="right")) for k, v in lengths.items()}, edges


def logit_or_per_100(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float, float]:
    """100 karakter başına odds oranı, %95 GA ve p."""
    if y.sum() == 0 or y.sum() == len(y):
        return (float("nan"),) * 4
    fit = sm.Logit(y, sm.add_constant(x / 100)).fit(disp=0)
    b, se = fit.params[1], fit.bse[1]
    return float(np.exp(b)), float(np.exp(b - 1.96 * se)), float(np.exp(b + 1.96 * se)), float(fit.pvalues[1])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--version", default=RULE_VERSION)
    args = p.parse_args()

    s = load_settings()
    con = connect()
    news = rf.load_news()
    lengths = {k: len(v) for k, v in news.items()}
    bins, edges = length_bins(lengths)
    print(f"haber {len(news)}; uzunluk dilim sınırları (karakter): " + ", ".join(f"{e:.0f}" for e in edges))

    rows = []
    for model in s.llm.extract_models:
        short = model.split("/")[-1]
        print(f"\n{short} ({args.version})")
        header = "".join(f"{'D' + str(i + 1):>8}" for i in range(N_BINS))
        print(f"{'alan':18}{header}{'OR/100':>9}{'p':>9}{'bilinmiyor':>12}")
        for spec in FRAMING_FIELDS:
            data = con.execute(
                "SELECT news_id, value FROM framing WHERE model = ? AND prompt_version = ? AND field = ?",
                (model, args.version, spec.key),
            ).fetchall()
            known = [(nid, v) for nid, v in data if v in (PRESENT, ABSENT) and nid in lengths]
            n_unknown = len(data) - len(known)
            rates = []
            for b in range(N_BINS):
                vals = [v for nid, v in known if bins[nid] == b]
                rates.append(sum(v == PRESENT for v in vals) / len(vals) if vals else float("nan"))
            x = np.array([lengths[nid] for nid, _ in known], dtype=float)
            y = np.array([v == PRESENT for nid, v in known], dtype=float)
            or_, lo, hi, pval = logit_or_per_100(x, y)
            print(f"{spec.key:18}" + "".join(f"{r:>8.1%}" for r in rates) + f"{or_:>9.2f}{pval:>9.3g}{n_unknown:>12}")
            rows.append({
                "model": short, "version": args.version, "field": spec.key, "n": len(known), "n_unknown": n_unknown,
                **{f"rate_q{i + 1}": round(r, 4) for i, r in enumerate(rates)},
                "or_per_100chars": round(or_, 3), "ci_low": round(lo, 3), "ci_high": round(hi, 3), "p": pval,
            })

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"length_check_{args.version}_{date.today():%Y%m%d}.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nyazıldı: {out}")


if __name__ == "__main__":
    main()
