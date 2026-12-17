"""Anıt Sayaç'ın serbest "Neden öldürüldü" etiketlerini A5 gruplarına eşler.

Gruplar `extract.schema` içindeki A5 değerleridir (Uluyol 2026, s. 324 temel alındı).
Kurallar anahtar sözcükle ve sırayla uygulanır (ilk eşleşen kazanır); yazım hataları kök
eşleşmesiyle yakalanır. Birden fazla neden içeren etiketlerde ("Tartışma, Boşanma Talebi")
"tartışma" dışındaki ilk özgül neden seçilir; iki farklı özgül neden varsa satır gözden
geçirmeye işaretlenir.

Kullanım:
    uv run python -m anitsayac.analysis.reason_map   # data/processed/a5_reason_map.csv
"""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

from anitsayac.extract.schema import UNKNOWN

OTHER = "diğer"
ARGUMENT = "tartışma"

# (grup, desen) — sıra önemlidir: koruma ve bilinmiyor önce, tartışma en sonda.
RULES: tuple[tuple[str, str], ...] = (
    (UNKNOWN, r"^te[sp]{1,2}i|^tepsit|bilinmiyor|belirtilmemi|^gümüşhane$|^boğularak$|^kocası$|olası kast"),
    ("başkasını korurken", r"koru|kavgayı (ayır|önle)|engel olmaya|engellemeye|ikna etmeye|çatışmanın içinde"),
    ("nefret", r"nefret"),
    ("cinsel saldırı", r"tecavüz|cinsel saldır|taciz"),
    ("namus veya töre", r"namus|namas|töre|aile meclisi|bakire|evlilik dışı hamile"),
    ("aldatma şüphesi", r"aldat|ihanet|yasak ilişki|ilişkisi|sevgilisinin olması|erkek arkadaşının olması"
     r"|başka erkek|erkeklerle görüş|kardeşinin eşinin karısıyla"),
    ("kıskançlık", r"kıskan|kışkan|mesaj|arkadaşlık ettiği"),
    ("kadının kendi hayatına dair kararı", r"hayatın|hayatına|giyinme|dansöz|yurdundan kaçtığı|izinsiz evlendi"),
    ("boşanma veya ayrılık isteği", r"boşan|ayrıl|ayrı yaşa|terk|nişan|velay|nafaka|evden kaçma|evden kaçtığı"),
    ("reddedilme", r"red|barışm|aşk|teklif|evlenme talebi|evlenmek istememe|kuma|kız isteme|erkeğin istediği"
     r"|evlendiği|evlenmesi|evlenicek|düğünün ertelenmesi|annesine bakmayı"),
    ("para veya ekonomik", r"para|gasp|hırsız|miras|mal pay|mal tart|alacak|alıcak|borç|kriz|işsiz|maddi"
     r"|ziynet|harçlık|kira"),
    ("düşmanlık veya intikam", r"husumet|husemet|intikam|kan davası|öç|kin|cezalandır|husumetli|çete"
     r"|kızlarını öldür|acı çektir|şantaj"),
    (ARGUMENT, r"tar[tış]*[ıi]?[şs]|tatış|tarış|kavga|anlaşmazlık|geçimsizlik|hakaret|yüksek ses|gürültü"
     r"|sinir|öfke|sofra|eve geç|yemek|küfür|ailevi|şiddet"),
)

# Yorum gerektiren eşlemeler: otomatik grup verilir ama araştırmacının gözden geçirmesine düşer.
JUDGMENT_CALLS = re.compile(
    r"erkeğin istediği|^kriz$|sofra|yemek|eve geç|tedbir|şiddet|evlendiği|evlenmesi|evlenicek|kuma|kız kaçırma"
)


def normalize(label: str) -> str:
    s = label.replace("İ", "i").replace("I", "ı").lower()
    return re.sub(r"\s+", " ", s).strip(" .-")


def map_part(part: str) -> str:
    p = normalize(part)
    for group, pattern in RULES:
        if re.search(pattern, p):
            return group
    return OTHER


def map_label(label: str) -> tuple[str, list[str], bool]:
    """Etiketi (grup, parça grupları, gözden_geçir) olarak döndürür."""
    parts = [p for p in re.split(r"[,/;]| - ", label) if p.strip()] or [label]
    groups = [map_part(p) for p in parts]
    specific = [g for g in groups if g not in (ARGUMENT, UNKNOWN)]
    if specific:
        # "diğer" yalnızca başka özgül neden yoksa seçilir
        group = next((g for g in specific if g != OTHER), specific[0])
    elif ARGUMENT in groups:
        group = ARGUMENT
    else:
        group = UNKNOWN
    review = (
        len(set(specific)) > 1
        or group == OTHER
        or bool(JUDGMENT_CALLS.search(normalize(label)))
    )
    return group, groups, review


def build(db_path: Path, out_path: Path) -> list[dict[str, str]]:
    with sqlite3.connect(db_path) as con:
        rows = con.execute(
            "SELECT COALESCE(reason, ''), COUNT(*) FROM cases GROUP BY reason ORDER BY COUNT(*) DESC"
        ).fetchall()
    table = []
    for label, n in rows:
        group, parts, review = map_label(label) if label else (UNKNOWN, [UNKNOWN], False)
        table.append({
            "anitsayac_label": label, "n": str(n), "a5_group": group,
            "part_groups": " | ".join(parts), "needs_review": "evet" if review else "",
        })
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    return table


if __name__ == "__main__":
    t = build(Path("data/anitsayac.db"), Path("data/processed/a5_reason_map.csv"))
    totals: dict[str, int] = {}
    for r in t:
        totals[r["a5_group"]] = totals.get(r["a5_group"], 0) + int(r["n"])
    for g, n in sorted(totals.items(), key=lambda x: -x[1]):
        print(f"{g}: {n}")
    rev = [r for r in t if r["needs_review"]]
    print(f"etiket: {len(t)}, gözden geçirilecek: {len(rev)} etiket / {sum(int(r['n']) for r in rev)} vaka")
