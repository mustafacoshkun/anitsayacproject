"""Anıt Sayaç alanlarını çıkarım şemasının değerlerine eşler (RQ1 referansı).

Her eşleme bir değer kümesi döndürür: çoklu etiketlerde ("Kesici Alet, Darp") modelin
verdiği değer kümedeki herhangi biriyse doğru sayılır. Boş, "Tespit Edilemeyen" ve
benzerleri `bilinmiyor` olur. Hiçbir kurala uymayan etiket için boş küme döner
(analiz dışı; listesi raporlanır).
"""

from __future__ import annotations

import re
from collections.abc import Callable

from anitsayac.analysis.reason_map import map_label, normalize
from anitsayac.extract.schema import UNKNOWN

Rules = tuple[tuple[str, str], ...]

UNKNOWN_RE = re.compile(r"^$|^te[sp]{1,2}i|^tepsit|bilinmiyor|belirtilmemi")


def _split(label: str) -> list[str]:
    return [p for p in re.split(r"[,/;]| - ", label) if p.strip()] or [label]


def _by_rules(rules: Rules) -> Callable[[str], frozenset[str]]:
    def mapper(label: str) -> frozenset[str]:
        if UNKNOWN_RE.search(normalize(label or "")):
            return frozenset({UNKNOWN})
        out = set()
        for part in _split(label):
            p = normalize(part)
            for group, pattern in rules:
                if re.search(pattern, p):
                    out.add(group)
                    break
        return frozenset(out)

    return mapper


RELATION: Rules = (
    ("eski koca", r"eski (koca|eş)|boşandığı"),
    ("eski sevgili", r"eski (sevgili|nişanlı|erkek arkadaş)"),
    ("koca", r"koca|dini nikah|imam nikah|^eşi"),
    ("nişanlı", r"nişanlı"),
    ("sevgili", r"sevgili|erkek arkadaş"),
    ("baba", r"baba"),
    ("oğul", r"oğlu|oğul"),
    ("kardeş", r"kardeş|abi|ağabey"),
    ("diğer akraba", r"dama[td]|aile meclisi|enişte|kayın|torun|akraba|amca|dayı|kuzen|yeğen|dede|bacanak|görüm|üvey"),
    ("tanıdık", r"tanıdığı|arkadaş|iş ortağı|evlenmek isteyen|komşu|müşteri|patron|işveren|ev sahibi|kiracı"),
    ("yabancı", r"tanımadığı|yabancı"),
)

# Anıt Sayaç'ın "Yok" değeri "haberde belirtilmemiş" olarak yorumlanır (araştırmacı kararı, 04.12.2026):
# referans dışı kalır; yalnızca "var" değerleri değerlendirilir.
PROTECTION: Rules = (
    (UNKNOWN, r"^yok|^yo$|^yol$|gerçekleşmemiş"),
    ("var", r"var|uzaklaştırma|korunma|şikayet|sığınma"),
)

METHOD: Rules = (
    ("ateşli silah", r"ateş|tüfek|tabanca|kurşun|^silah"),
    ("kesici alet", r"kesici|bıçak|balta|satır|boğazı kesil"),
    ("boğma", r"boğ|asıl|asma"),
    ("darp", r"darp|dövül|dövme|vurucu|işkence|tekme|yumruk|taş"),
    ("yakma", r"yak|yan"),
    ("diğer", r"."),
)

STATUS: Rules = (
    ("intihar girişimi", r"intihar(a)? teşebbüs|intihar giri"),
    ("intihar", r"intihar"),
    ("tutuklandı", r"tutuk"),
    ("gözaltında", r"gözaltı|yakalandı|teslim"),
    ("aranıyor", r"aran|kaçak|firari|yakalanamadı|yakalama kararı"),
    ("serbest", r"serbest|adli kontrol"),
    ("diğer", r"soruştu|araştırıl|yargılan|öldü|itiraf|yok"),
)


def map_age(label: str) -> frozenset[str]:
    s = normalize(label or "")
    if s.isdigit():
        return frozenset({"reşit değil" if int(s) < 18 else "reşit"})
    if s == "reşit değil":
        return frozenset({"reşit değil"})
    if s == "reşit":
        return frozenset({"reşit"})
    return frozenset({UNKNOWN}) if UNKNOWN_RE.search(s) else frozenset()


def map_reason(label: str) -> frozenset[str]:
    return frozenset({map_label(label)[0]}) if label else frozenset({UNKNOWN})


# şema alanı -> (cases sütunu, eşleyici)
FIELD_MAP: dict[str, tuple[str, Callable[[str], frozenset[str]]]] = {
    "victim_age_group": ("age", map_age),
    "killing_reason": ("reason", map_reason),
    "perpetrator_relation": ("perpetrator", _by_rules(RELATION)),
    "protection_request": ("protection_request", _by_rules(PROTECTION)),
    "method": ("method", _by_rules(METHOD)),
    "perpetrator_status": ("perpetrator_status", _by_rules(STATUS)),
}
