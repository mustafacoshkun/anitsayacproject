"""RQ5 şekli: il merkezlerinde ampirik Bayes yumuşatılmış oran (nokta rengi) ve LISA kümeleri (halka + ad).
Sınır (poligon) verisi kullanılmaz; noktalar il merkezlerinin yaklaşık konumudur (geo/centroids.py).

Girdi: reports/rq5/rq5_eb_rates_<tarih>.csv, rq5_lisa_<tarih>.csv (en yeni olanlar).
Çıktı: paper/journal/gen/rq5_map.png ve .pdf

Kullanım:
    uv run python scripts/make_rq5_map.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D

from anitsayac.geo.centroids import CENTROIDS

REPORTS = Path("reports/rq5")
OUT = Path("paper/journal/gen/rq5_map")
BLUES = LinearSegmentedColormap.from_list("blues", ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])
INK, MUTED = "#1f1f1f", "#6b6b6b"
TOP_N = 5
# etiket kayması (nokta, punto); yazılmayanlar sağ üst
OFFSETS = {"Muğla": (-8, -12), "Denizli": (-14, 9), "Burdur": (8, 6), "Antalya": (6, -11), "İzmir": (-6, 10),
           "Adana": (-14, 8), "Hakkari": (-14, 10), "Iğdır": (-8, 8), "Zonguldak": (-48, -12)}


def latest(pattern: str) -> Path:
    return sorted(REPORTS.glob(pattern))[-1]


def main() -> None:
    eb = pd.read_csv(latest("rq5_eb_rates_*.csv"))
    lisa = pd.read_csv(latest("rq5_lisa_*.csv"))[["province", "quadrant"]]
    d = eb.merge(lisa, on="province")
    d["lat"] = d["province"].map(lambda p: CENTROIDS[p][0])
    d["lon"] = d["province"].map(lambda p: CENTROIDS[p][1])

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8})
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    sc = ax.scatter(d["lon"], d["lat"], c=d["eb_rate"], cmap=BLUES, s=70, edgecolors="white", linewidths=1, zorder=2)
    hh, ll = d[d["quadrant"] == "yüksek-yüksek"], d[d["quadrant"] == "düşük-düşük"]
    ax.scatter(hh["lon"], hh["lat"], s=170, facecolors="none", edgecolors=INK, linewidths=1.6, zorder=3)
    ax.scatter(ll["lon"], ll["lat"], s=170, facecolors="none", edgecolors=MUTED, linewidths=1.4, linestyle="--",
               zorder=3)
    label = set(hh["province"]) | set(ll["province"]) | set(d.nlargest(TOP_N, "eb_rate")["province"])
    for r in d[d["province"].isin(label)].itertuples():
        ax.annotate(r.province, (r.lon, r.lat), xytext=OFFSETS.get(r.province, (6, 5)), textcoords="offset points",
                    color=INK, fontsize=7)

    ax.set_aspect(1 / 0.777)  # ~39° enlemde boylam/enlem ölçeği
    ax.set_xlim(25.6, 45.0)
    ax.set_ylim(35.9, 42.3)
    ax.axis("off")
    cb = fig.colorbar(sc, ax=ax, shrink=0.6, pad=0.01)
    cb.set_label("Yüz bin kadın başına yıllık oran (EB), 2016–2025", color=INK)
    cb.outline.set_visible(False)
    ax.legend(handles=[
        Line2D([], [], marker="o", ls="", ms=11, mfc="none", mec=INK, mew=1.6, label="Yüksek–yüksek kümesi (LISA)"),
        Line2D([], [], marker="o", ls="", ms=11, mfc="none", mec=MUTED, mew=1.4, label="Düşük–düşük kümesi (LISA)",
               markeredgecolor=MUTED, fillstyle="none"),
    ], loc="lower left", frameon=False, bbox_to_anchor=(0, -0.08))
    fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.04)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT.with_suffix(".png"), dpi=300)
    fig.savefig(OUT.with_suffix(".pdf"))
    print(f"yazıldı: {OUT}.png/.pdf")


if __name__ == "__main__":
    main()
