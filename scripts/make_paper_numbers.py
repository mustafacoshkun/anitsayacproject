"""Analiz çıktılarından bildiri ve makale için LaTeX sayıları, çizelgeleri ve görselleri üretir (RQ1, RQ2).

Çıktı: paper/<conf|journal>/gen/ altında numbers.tex, rq1_table.tex, its_table.tex, fill_heatmap.pdf.
Her çalıştırmada en son tarihli rapor dosyaları kullanılır; main.tex bu dosyaları \\input eder.

Kullanım:
    .venv/bin/python scripts/make_paper_numbers.py                 # yalnızca makale
    .venv/bin/python scripts/make_paper_numbers.py --target conf   # bildiri (all: ikisi de)
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from anitsayac.analysis import protection_check as pc  # noqa: E402
from anitsayac.analysis.review_kappa import cohen_kappa  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RQ1, RQ2 = ROOT / "reports/rq1", ROOT / "reports/rq2"
TARGETS = [ROOT / "paper/conf/gen", ROOT / "paper/journal/gen"]

FIELDS = {
    "victim_age_group": ("Age", "Yaş grubu"),
    "killing_reason": ("Reason", "Öldürülme nedeni"),
    "perpetrator_relation": ("Rel", "Fail ilişkisi"),
    "protection_request": ("Prot", "Korunma talebi"),
    "method": ("Method", "Öldürülme şekli"),
    "perpetrator_status": ("Status", "Failin durumu"),
}
MODELS = {"gemma-4-12B-it-4bit": "gemma", "Qwen3.5-9B-4bit": "qwen"}
TERMS = {
    "kades_level": ("KadesLevel", "KADES (Mart 2018), seviye"),
    "kades_slope": ("KadesSlope", "KADES (Mart 2018), eğim"),
    "istanbul_level": ("IstLevel", "İstanbul Sözleşmesi (Temmuz 2021), seviye"),
    "istanbul_slope": ("IstSlope", "İstanbul Sözleşmesi (Temmuz 2021), eğim"),
    "stalking_level": ("StalkLevel", "Israrlı takip (Mayıs 2022), seviye"),
    "stalking_slope": ("StalkSlope", "Israrlı takip (Mayıs 2022), eğim"),
}
SERIES = {"partner_nb": ("Partner", "Aylık yakın partner cinayeti"), "protection_qb": ("Prot", "Korunma talebi oranı")}


AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım",
         "Aralık"]


def month_tr(ym: str) -> str:
    y, mo = ym.split("-")
    return f"{AYLAR[int(mo) - 1]} {y}"


def latest(folder: Path, prefix: str) -> Path:
    return sorted(folder.glob(f"{prefix}_*.csv"))[-1]


def num(x: float, d: int = 2) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def pct(x: float, d: int = 1) -> str:
    return "\\%" + num(100 * x, d)


def pct_en(x: float, d: int = 1) -> str:
    return f"{100 * x:.{d}f}\\%"


def thousands(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def pval(p: float) -> str:
    return "\\textit{p} < 0,001" if p < 0.001 else f"\\textit{{p}} = {num(p, 3)}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=("journal", "conf", "all"), default="journal")
    choice = ap.parse_args().target
    targets = [t for t in TARGETS if choice in ("all", t.parent.name)]
    m: dict[str, str] = {}

    # --- RQ1 ---
    rq1 = pd.read_csv(latest(RQ1, "rq1_metrics"))
    rq1["mkey"] = rq1["model"].map(MODELS)
    for _, r in rq1.iterrows():
        code = r["mkey"] + FIELDS[r["field"]][0]
        m[code + "N"] = thousands(int(r["n"]))
        m[code + "Cov"] = pct(r["coverage"])
        m[code + "Acc"] = num(r["accuracy"])
        m[code + "AccAns"] = num(r["accuracy_answered"])
        m[code + "Fone"] = num(r["macro_f1"])
        m[code + "FoneCI"] = r["f1_ci"].replace(".", ",").replace("–", "; ")
    means = rq1.groupby("mkey")[["coverage", "accuracy", "accuracy_answered", "macro_f1"]].mean()
    for mk, r in means.iterrows():
        m[mk + "MeanCov"] = pct(r["coverage"])
        m[mk + "MeanAcc"] = num(r["accuracy"])
        m[mk + "MeanAccAns"] = num(r["accuracy_answered"])
        m[mk + "MeanAccAnsEn"] = f"{r['accuracy_answered']:.2f}"
        m[mk + "MeanFone"] = num(r["macro_f1"])
    best = means["macro_f1"].idxmax()
    m["bestModel"] = {"gemma": "Gemma 4 12B", "qwen": "Qwen3.5 9B"}[best]

    rows = []
    for code, label in FIELDS.values():
        cells = []
        for mk in ("gemma", "qwen"):
            c = mk + code
            cells += [m[c + "N"], m[c + "Cov"], m[c + "AccAns"], m[c + "Fone"]]
        rows.append(f"{label} & " + " & ".join(cells) + " \\\\")
    avg = []
    for mk in ("gemma", "qwen"):
        avg += ["", m[mk + "MeanCov"], m[mk + "MeanAccAns"], m[mk + "MeanFone"]]
    rq1_table = "\n".join(
        [
            "\\begin{tabular}{lrccc@{\\hspace{1.2em}}rccc}",
            "\\toprule",
            " & \\multicolumn{4}{c}{Gemma 4 12B} & \\multicolumn{4}{c}{Qwen3.5 9B} \\\\",
            "Alan & $n$ & Kapsama & Doğruluk & Makro-F1 & $n$ & Kapsama & Doğruluk & Makro-F1 \\\\",
            "\\midrule",
            *rows,
            "\\midrule",
            "Ortalama & " + " & ".join(avg) + " \\\\",
            "\\bottomrule",
            "\\end{tabular}",
        ]
    )

    # --- Biçim hatası ve düzeltme ---
    ms = pd.read_csv(latest(RQ1, "malformed_summary"))
    ml = pd.read_csv(latest(RQ1, "malformed_by_length"))
    for _, r in ms.iterrows():
        k = "gemma" if "gemma" in r["model"] else "qwen"
        m[f"{k}MalN"] = thousands(int(r["n_malformed"]))
        m[f"{k}MalPct"] = "\\%" + num(r["pct_malformed"], 1)
        m[f"{k}MalAllPct"] = "\\%" + num(r["pct_all_fields"], 1)
        m[f"{k}FixTriedN"] = thousands(int(r["n_fix_tried"]))
        m[f"{k}FixedN"] = thousands(int(r["n_fixed"]))
        m[f"{k}FixedPct"] = "\\%" + num(r["pct_fixed"], 1)
        for _, q in ml[ml["model"] == r["model"]].iterrows():
            qn = ("One", "Two", "Three", "Four")[int(q["quartile"]) - 1]  # makro adında rakam olamaz
            m[f"{k}MalQ{qn}"] = "\\%" + num(q["pct_malformed"], 1)
            m[f"{k}MalQ{qn}Chars"] = thousands(int(q["median_chars"]))

    # --- Kör kodlama ---
    kp = pd.read_csv(latest(RQ1, "review_kappa")).set_index("alan")
    tot = kp.loc["Tümü"]
    m["codeAgree"] = "\\%" + num(100 * tot["yuzde_uyum"], 1)
    m["codeKappa"] = num(tot["kappa"], 2)
    m["codeErrModel"] = "\\%" + num(100 * tot["pay_model"], 1)
    m["codeErrAs"] = "\\%" + num(100 * tot["pay_anitsayac"], 1)
    m["codeErrNews"] = "\\%" + num(100 * tot["pay_haber_belirsiz"], 1)
    m["codeErrBoth"] = "\\%" + num(100 * tot["pay_ikisi_de_hatali"], 1)
    m["codeStatusErrAs"] = "\\%" + num(100 * kp.loc["Failin durumu", "pay_anitsayac"], 1)
    # Failin durumu hariç: bu alanda Anıt Sayaç haberden sonra güncellenmiş olabilir
    ns = kp.drop(index=["Tümü", "Failin durumu"])
    for key, col in (("codeErrAsNoStatus", "pay_anitsayac"), ("codeErrModelNoStatus", "pay_model")):
        share = (ns[col] * ns["n_cozulmus"]).round().sum() / ns["n_cozulmus"].sum()
        m[key] = pct(share)
        m[key + "En"] = pct_en(share)
    m["codeErrAsEn"] = pct_en(tot["pay_anitsayac"])
    m["codeKappaEn"] = f"{tot['kappa']:.2f}"
    fk = kp.drop(index=["Tümü", "Korunma talebi"])["kappa"]
    m["codeKappaMin"], m["codeKappaMax"] = num(fk.min(), 2), num(fk.max(), 2)

    # --- RQ2: doldurma ---
    fo = pd.read_csv(latest(RQ2, "fill_rate_overall"))
    m["fillOverall"] = pct(fo["sum"].sum() / fo["count"].sum())
    m["fillOverallEn"] = pct_en(fo["sum"].sum() / fo["count"].sum())
    m["fillFilledN"] = thousands(int(fo["sum"].sum()))
    m["fillUnknownN"] = thousands(int(fo["count"].sum()))
    for _, r in fo.iterrows():
        code = FIELDS[r["field"]][0]
        m["fill" + code] = pct(r["mean"])
        m["fill" + code + "N"] = thousands(int(r["sum"]))
        m["unknown" + code + "N"] = thousands(int(r["count"]))

    fy = pd.read_csv(latest(RQ2, "fill_rate_by_year")).set_index("field")
    fy.columns = [int(float(c)) for c in fy.columns]
    fy = fy[[c for c in fy.columns if 2010 <= c <= 2025]]
    fy.index = [FIELDS[i][1] for i in fy.index]
    plt.rcParams["font.family"] = "Times New Roman"
    fig, ax = plt.subplots(figsize=(7.5, 2.8))
    im = ax.imshow(fy.values, cmap="Blues", vmin=0, vmax=max(0.5, float(fy.max().max())), aspect="auto")
    ax.set_xticks(range(len(fy.columns)), [str(c) for c in fy.columns], rotation=90, fontsize=8)
    ax.set_yticks(range(len(fy.index)), fy.index, fontsize=8)
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    cb.set_label("Doldurma oranı", fontsize=8)
    cb.ax.tick_params(labelsize=7)
    cb.outline.set_visible(False)
    fig.tight_layout()

    # --- RQ2: ITS ---
    its = pd.read_csv(latest(RQ2, "its_coefficients"))
    its_rows = []
    for s, (scode, slabel) in SERIES.items():
        its_rows.append(f"\\multicolumn{{3}}{{l}}{{\\emph{{{slabel}}}}} \\\\")
        for t, (tcode, tlabel) in TERMS.items():
            cells = []
            for data, suffix in (("original", "Orig"), ("enriched", "Enr"), ("verified", "Ver")):
                found = its[(its.model == s) & (its.data == data) & (its.term == t)]
                if found.empty:
                    continue
                r = found.iloc[0]
                d = 3 if "slope" in t else 2  # aylık eğimler 1'e çok yakın
                txt = f"{num(r.ratio, d)} [{num(r.ci_low, d)}; {num(r.ci_high, d)}]"
                if r.p < 0.05:
                    txt = f"\\textbf{{{txt}}}"
                cells.append(txt)
                key = f"its{scode}{tcode}{suffix}"
                m[key] = num(r.ratio, d)
                m[key + "CI"] = f"{num(r.ci_low, d)}; {num(r.ci_high, d)}"
                m[key + "P"] = pval(r.p)
            # Elle doğrulanmış veri varsa zenginleştirilmiş sütunda o kullanılır
            its_rows.append(f"{tlabel} & {cells[0]} & {cells[-1]} \\\\")
    its_table = "\n".join(
        [
            "\\begin{tabularx}{\\textwidth}{Xcc}",
            "\\toprule",
            " & Özgün veri & Zenginleştirilmiş veri \\\\",
            "\\midrule",
            *its_rows,
            "\\bottomrule",
            "\\end{tabularx}",
        ]
    )

    pelt = pd.read_csv(latest(RQ2, "pelt_breakpoints"))
    for _, r in pelt.iterrows():
        key = "pelt" + {"total": "Total", "partner": "Partner", "protection_rate": "Prot"}[r.series]
        key += {"original": "Orig", "enriched": "Enr", "verified": "Ver"}[r.data]
        m[key] = " ve ".join(month_tr(x) for x in str(r.pelt).split("; ") if x and x != "nan")

    # --- Kapsam (veritabanı) ---
    db = ROOT / "data/anitsayac.db"
    if db.exists():
        with sqlite3.connect(db) as con:
            n2 = con.execute("SELECT COUNT(DISTINCT case_id) FROM enriched WHERE n_models = 2").fetchone()[0]
        m["bothModelsN"] = thousands(n2)
        m["bothModelsPct"] = pct(n2 / 5593)
        # Korunma talebinde "Yok" yazan kayıtlar eksik değer değildir; doldurma oranından ayrı verilir
        with sqlite3.connect(db) as con:
            unknown = pd.read_sql(
                "SELECT e.field, e.source, c.protection_request AS label FROM enriched e JOIN cases c USING (case_id)"
                " WHERE e.original = 'bilinmiyor'", con)
        label = unknown["label"].fillna("").str.strip().str.replace("İ", "i").str.replace("I", "ı").str.lower()
        said_no = (unknown["field"] == "protection_request") & label.isin(["yok", "gerçekleşmemiş"])
        filled = unknown["source"] == "models_agree"
        m["missingN"] = thousands(int((~said_no).sum()))
        m["missingFilledN"] = thousands(int((filled & ~said_no).sum()))
        share = filled[~said_no].mean()
        m["missingFillPct"], m["missingFillPctEn"] = pct(share), pct_en(share)
        m["protNoN"] = thousands(int(said_no.sum()))
        m["protNoFoundN"] = thousands(int((filled & said_no).sum()))
        m["protNoFoundPct"] = pct(filled[said_no].mean())
        is_prot = unknown["field"] == "protection_request"
        m["protMissingN"] = thousands(int((is_prot & ~said_no).sum()))

    # --- Korunma talebi değişikliklerinin elle kontrolü ---
    if pc.CHECK_DB.exists():
        con = pc.open_db(pc.CHECK_DB)
        final = pc.final_values(con)
        model = dict(con.execute("SELECT case_id, model_value FROM items"))
        a, b = (pc.choices_of(con, c) for c in pc.CODERS)
        con.close()
        if final:
            va, vb = [a[i][0] for i in sorted(a)], [b[i][0] for i in sorted(a)]
            said_var = [c for c, v in model.items() if v == "var"]
            hits = sum(final[c] == "var" for c in said_var)
            m["protCheckN"], m["protCheckVarN"] = str(len(model)), str(len(said_var))
            m["protCheckHitN"] = str(hits)
            m["protCheckPrec"], m["protCheckPrecEn"] = pct(hits / len(said_var)), pct_en(hits / len(said_var))
            m["protCheckAgree"] = pct(sum(x == y for x, y in zip(va, vb, strict=True)) / len(va))
            m["protCheckKappa"] = num(cohen_kappa(va, vb))
            verified = sum(v == "var" for v in final.values())
            m["protVerN"] = str(verified)
            m["protVerPct"] = pct(verified / int(said_no.sum()))

    numbers = "% Otomatik üretildi: scripts/make_paper_numbers.py (elle düzenlemeyin)\n" + "\n".join(
        f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in sorted(m.items())
    )
    for out in targets:
        out.mkdir(parents=True, exist_ok=True)
        (out / "numbers.tex").write_text(numbers + "\n", encoding="utf-8")
        (out / "rq1_table.tex").write_text(rq1_table + "\n", encoding="utf-8")
        (out / "its_table.tex").write_text(its_table + "\n", encoding="utf-8")
        fig.savefig(out / "fill_heatmap.pdf")
        fig.savefig(out / "fill_heatmap.png", dpi=300)
    if TARGETS[0] in targets:
        shutil.copy(latest(RQ1, "rq1_metrics"), TARGETS[0] / "rq1_source.csv")
    print(f"{len(m)} sayı → {', '.join(str(t.relative_to(ROOT)) for t in targets)}; en iyi model: {m['bestModel']}")


if __name__ == "__main__":
    main()
