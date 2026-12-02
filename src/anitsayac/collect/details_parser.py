"""anitsayac.com `details.aspx?id=<int>` sayfasının ayrıştırıcısı.

Etiket tabanlı: sayfadaki metin parçaları sırayla taranır; etiket "Etiket: değer" biçiminde
aynı parçada ya da etiketten sonraki parçada değer olarak aranır. Sayfa yapısı ilk gerçek
sayfalarla doğrulanacak; etiket listesi gerekirse burada güncellenir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

# Sitedeki etiket → iç alan adı
LABELS: dict[str, str] = {
    "ad soyad": "full_name",
    "maktülün yaşı": "age",
    "il/ilçe": "location",
    "tarih": "date",
    "neden öldürüldü": "reason",
    "kim tarafından öldürüldü": "perpetrator",
    "korunma talebi": "protection_request",
    "öldürülme şekli": "method",
    "failin durumu": "perpetrator_status",
    "kaynak": "source",
}


@dataclass
class DetailRecord:
    source_id: int
    fields: dict[str, str] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: list[str] = []
        self.links: list[str] = []
        self.images: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a" and a.get("href", "").startswith("http"):
            self.links.append(a["href"])
        elif tag == "img" and a.get("src"):
            self.images.append(a["src"])

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            t = re.sub(r"\s+", " ", data).strip()
            if t:
                self.texts.append(t)


def _norm(s: str) -> str:
    return s.casefold().replace("i̇", "i").strip().rstrip(":").strip()


def parse_details(html: str, source_id: int) -> DetailRecord:
    c = _Collector()
    c.feed(html)
    rec = DetailRecord(source_id=source_id)
    texts = c.texts
    labels = {_norm(k): v for k, v in LABELS.items()}
    for i, t in enumerate(texts):
        head, sep, tail = t.partition(":")
        key = labels.get(_norm(head)) if sep else labels.get(_norm(t))
        if not key or key in rec.fields:
            continue
        value = tail.strip() if sep else ""
        if not value and i + 1 < len(texts) and _norm(texts[i + 1]) not in labels:
            value = texts[i + 1].strip()
        rec.fields[key] = value
    rec.links = [u for u in c.links if "anitsayac.com" not in u]
    rec.images = [u for u in c.images if "i.anitsayac.com" in u]
    return rec
