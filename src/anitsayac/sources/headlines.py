"""Haberlerin başlık ve spotunu önbellekteki ham HTML'den ayıklar (RQ3). Ağa istek ATMAZ.

Kullanım:
    uv run python -m anitsayac.sources.headlines

Çıktı: `data/interim/headlines.jsonl` (şifreli disk; başlıklarda isim geçebildiği için analiz veritabanına yazılmaz).
Her koşuda dosya baştan üretilir. Ekrana yalnızca sayılar basılır.
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import zlib
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from lxml import html as lxml_html
from lxml.etree import ParserError

from anitsayac.config import PROJECT_ROOT
from anitsayac.sources.news import WAYBACK_API, normalize_url, wayback_raw_url
from anitsayac.store.db import connect

CACHE_DIR = PROJECT_ROOT / "data" / "raw" / "http_cache"
OUT_PATH = PROJECT_ROOT / "data" / "interim" / "headlines.jsonl"
MIN_HEADLINE_CHARS = 10
MIN_LEAD_CHARS = 40
MAX_LEAD_CHARS = 500
GENERIC_MIN_URLS = 3  # aynı sitede bu kadar farklı adreste yinelenen metin site geneline aittir

_CHARSET = re.compile(rb"charset\s*=\s*[\"']?\s*([\w-]+)", re.I)
_SEPARATOR = re.compile(r"\s+[|\-–—»:]\s+|\s*\|\s*")
_TR_ASCII = str.maketrans("çğıöşüâîû", "cgiosuaiu")


@dataclass
class HeadlineLead:
    headline: str | None
    headline_source: str | None  # h1 | meta | title
    lead: str | None
    lead_source: str | None  # meta | first_paragraph


def decode_html(body: bytes) -> str:
    """Önce UTF-8, olmazsa sayfada bildirilen kodlama, o da yoksa Windows-1254 (eski Türkçe siteler)."""
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error):
            pass
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        pass
    m = _CHARSET.search(body[:4096])
    declared = m.group(1).decode("ascii", "ignore").lower() if m else ""
    if declared in ("utf-8", "utf8"):
        text = body.decode("utf-8", "replace")
        if text.count("�") <= 20:  # birkaç bozuk bayt; kodlama gerçekten UTF-8
            return text
        declared = ""
    if declared in ("", "iso-8859-9", "latin5", "iso-8859-1", "windows-1252"):
        declared = "cp1254"
    try:
        return body.decode(declared, "replace")
    except LookupError:
        return body.decode("cp1254", "replace")


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(text)))
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str) -> str:
    """Karşılaştırma anahtarı: küçük harf, Türkçe karaktersiz, yalnızca harf/rakam ve boşluk."""
    text = text.replace("İ", "i").replace("I", "ı").lower().translate(_TR_ASCII)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def strip_site_name(title: str, host: str) -> str:
    """'Başlık - Site Adı' biçimindeki site adını atar (parça alan adıyla örtüşüyorsa)."""
    core = re.sub(r"[^a-z0-9]", "", host.lower().removeprefix("www.").split(":")[0].split(".")[0])
    while True:
        seps = list(_SEPARATOR.finditer(title))
        if not seps or not core:
            return title
        head, tail = title[: seps[0].start()], title[seps[-1].end():]

        def is_site(part: str) -> bool:
            p = fold(part).replace(" ", "")
            return len(p) >= 3 and (p in core or core in p) and len(part) <= 60

        if is_site(tail):
            title = title[: seps[-1].start()].strip()
        elif is_site(head):
            title = title[seps[0].end():].strip()
        else:
            return title


def _overlap(a: str, b: str) -> float:
    ta, tb = set(fold(a).split()), set(fold(b).split())
    return len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0


def _json_ld(tree) -> tuple[list[str], list[str]]:
    headlines, descriptions = [], []

    def walk(node) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            kind = str(node.get("@type", ""))
            if "Article" in kind or "BlogPosting" in kind:
                for key, out in (("headline", headlines), ("description", descriptions)):
                    if isinstance(node.get(key), str):
                        out.append(node[key])
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)

    for raw in tree.xpath('//script[contains(@type, "ld+json")]/text()'):
        try:
            walk(json.loads(raw, strict=False))
        except (ValueError, RecursionError):
            continue
    return headlines, descriptions


def _metas(tree, *names: str) -> list[str]:
    out = []
    for name in names:
        out += tree.xpath("//meta[@property=$n or @name=$n or @itemprop=$n]/@content", n=name)
    return out


def _shorten(text: str) -> str:
    """Uzun ilk paragrafı MAX_LEAD_CHARS içindeki son cümle sonunda keser."""
    if len(text) <= MAX_LEAD_CHARS:
        return text
    cut = text[:MAX_LEAD_CHARS]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end >= MIN_LEAD_CHARS else cut.rsplit(" ", 1)[0]


def _body_blocks(tree) -> list[str]:
    """Gövdedeki metin blokları, kısadan uzuna (en dar blok önce denensin diye)."""
    blocks = {clean(e.text_content()) for e in tree.xpath(
        "//body//*[self::h2 or self::h3 or self::h4 or self::p or self::span or self::strong or self::div]"
        "[not(.//script or .//style)]")}
    return sorted((b for b in blocks if MIN_LEAD_CHARS <= len(b) <= 5000), key=len)


def complete_lead(lead: str, paragraphs: list[str]) -> str:
    """Sitenin yarıda kestiği spotu, haber metninde aynen geçiyorsa cümle sonuna kadar tamamlar."""
    if re.search(r"(?<!\.)[.!?][\"'”’]?$", lead):
        return lead
    prefix = lead.rstrip(".… ")
    if prefix != lead or len(prefix) > 100:
        prefix = prefix.rsplit(" ", 1)[0]  # son sözcük yarım olabilir
    if len(prefix) < MIN_LEAD_CHARS // 2:
        return lead
    for p in paragraphs:
        start = p.find(prefix)
        if start >= 0:
            end = re.compile(r"[.!?][\"'”’]?(?=\s|$)").search(p, start + len(prefix))
            full = p[start: end.end() if end else len(p)]
            if len(full) >= len(prefix) + 1 and not full.endswith(("...", "…")):
                return full
    return lead


def extract_headline_lead(
    page: str, host: str, article_text: str = "", generic: frozenset[str] = frozenset()
) -> HeadlineLead:
    """`generic`: aynı sitede yinelendiği için haber başlığı/spotu sayılmayan metinlerin `fold` anahtarları."""
    paragraphs = [p for p in (clean(x) for x in article_text.splitlines()) if p]
    metas: list[str] = []
    titles: list[str] = []
    h1s: list[str] = []
    descriptions: list[str] = []
    try:
        # XML bildirimi olan sayfalarda lxml str kabul etmez; UTF-8 bayt olarak verilir
        tree = lxml_html.document_fromstring(page.encode("utf-8"), parser=lxml_html.HTMLParser(encoding="utf-8"))
    except (ParserError, ValueError):
        tree = None
    if tree is not None:
        ld_headlines, ld_descriptions = _json_ld(tree)
        metas = _metas(tree, "og:title", "twitter:title") + ld_headlines
        titles = [t.text_content() for t in tree.xpath("//head/title | //title[not(ancestor::svg)]")][:1]
        h1s = [h.text_content() for h in tree.xpath("//h1")]
        descriptions = _metas(tree, "og:description", "twitter:description") + ld_descriptions + _metas(
            tree, "description")

    def usable(items: list[str], min_chars: int) -> list[str]:
        out = [strip_site_name(clean(i), host) for i in items]
        return [i for i in out if len(i) >= min_chars and fold(i) not in generic]

    metas, titles, h1s = (usable(x, MIN_HEADLINE_CHARS) for x in (metas, titles, h1s))
    headline = source = None
    reference = (metas + titles)[:1]
    if h1s and reference:
        best = max(h1s, key=lambda h: _overlap(h, reference[0]))
        if _overlap(best, reference[0]) >= 0.5:
            headline, source = best, "h1"
    if headline is None:
        for items, name in ((metas, "meta"), (titles, "title"), (h1s if len(h1s) == 1 else [], "h1")):
            if items:
                headline, source = items[0], name
                break

    def is_headline(text: str) -> bool:
        return headline is not None and fold(text) == fold(headline)

    lead = lead_source = None
    for d in (clean(x) for x in descriptions):
        if len(d) < MIN_LEAD_CHARS or fold(d) in generic or is_headline(d):
            continue
        lead, lead_source = complete_lead(d, paragraphs), "meta"
        if lead == d and tree is not None:  # spot çoğu sitede ayıklanmış metinde değil, sayfa gövdesindedir
            lead = complete_lead(d, _body_blocks(tree))
        break
    if lead is None:
        lead = next((p for p in paragraphs
                     if len(p) >= MIN_LEAD_CHARS and not is_headline(p) and fold(p) not in generic), None)
        lead_source = "first_paragraph" if lead else None
    return HeadlineLead(headline, source, _shorten(lead) if lead else None, lead_source)


def cached_page(url: str, status: str, cache_dir: Path = CACHE_DIR) -> bytes | None:
    """Metnin alındığı sayfanın ham baytları (canlı ya da Wayback); önbellekte yoksa None."""
    def read(u: str) -> bytes | None:
        p = cache_dir / f"{hashlib.sha256(u.encode()).hexdigest()}.bin"
        return p.read_bytes() if p.exists() else None

    norm = normalize_url(url)
    if norm is None:
        return None
    if status == "ok_live":
        return read(norm)
    api = read(WAYBACK_API + quote(norm, safe=""))
    snap = wayback_raw_url(api) if api else None
    return read(snap) if snap else None


def generic_texts(rows: list[tuple[str, str, HeadlineLead]]) -> dict[str, frozenset[str]]:
    """Site başına, en az GENERIC_MIN_URLS farklı adreste yinelenen başlık ve spotlar. rows: (host, url, sonuç)."""
    seen: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for host, url, r in rows:
        for text in (r.headline, r.lead):
            if text:
                seen[host][fold(text)].add(url)
    return {h: frozenset(k for k, urls in texts.items() if len(urls) >= GENERIC_MIN_URLS)
            for h, texts in seen.items()}


def main() -> None:
    con = connect()
    sources = con.execute(
        "SELECT case_id, url, status, text_path FROM sources WHERE text_path IS NOT NULL ORDER BY case_id, url"
    ).fetchall()
    missing = 0
    inputs = []
    for case_id, url, status, text_path in sources:
        body = cached_page(url, status)
        missing += body is None
        host = urlsplit(normalize_url(url) or url).netloc.lower().removeprefix("www.")
        text = (PROJECT_ROOT / text_path).read_text(encoding="utf-8")
        inputs.append((case_id, url, host, decode_html(body) if body else "", text))

    results = [extract_headline_lead(page, host, text) for _, _, host, page, text in inputs]
    generic: dict[str, frozenset[str]] = {}
    for _ in range(5):  # elenen genel metnin yerine gelen aday da genel olabilir
        found = generic_texts([(i[2], i[1], r) for i, r in zip(inputs, results, strict=True)])
        merged = {h: generic.get(h, frozenset()) | g for h, g in found.items()}
        if merged == generic:
            break
        generic = merged
        results = [extract_headline_lead(page, host, text, generic.get(host, frozenset()))
                   for _, _, host, page, text in inputs]

    tmp = OUT_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for (case_id, url, host, _, _), r in zip(inputs, results, strict=True):
            f.write(json.dumps({"case_id": case_id, "url": url, "host": host, **asdict(r)}, ensure_ascii=False) + "\n")
    tmp.replace(OUT_PATH)
    print(f"{len(results)} haber, önbellekte bulunamayan {missing}")
    print("başlık:", dict(Counter(r.headline_source for r in results)))
    print("spot:", dict(Counter(r.lead_source for r in results)))
    print("ikisi de var:", sum(bool(r.headline and r.lead) for r in results))
    print("sitede yinelendiği için elenen metin:", sum(map(len, generic.values())))


if __name__ == "__main__":
    main()
