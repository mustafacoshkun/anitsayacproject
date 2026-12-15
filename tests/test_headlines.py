"""Başlık ve spot ayıklama (sentetik; ağ yok)."""

import hashlib
import json
from urllib.parse import quote

from anitsayac.sources.headlines import (
    HeadlineLead,
    cached_page,
    complete_lead,
    decode_html,
    extract_headline_lead,
    generic_texts,
    strip_site_name,
)
from anitsayac.sources.news import WAYBACK_API

LEAD = "Sentetik spot: yalnızca test için yazılmış, gerçek olaya dayanmayan bir cümledir."


def page(head: str = "", body: str = "") -> str:
    return f"<html><head>{head}</head><body>{body}</body></html>"


def test_h1_preferred_and_meta_lead():
    html = page(
        f'<title>Sentetik haber başlığı - Örnek Haber</title>'
        '<meta property="og:title" content="Sentetik haber başlığı">'
        f'<meta property="og:description" content="{LEAD}">',
        "<h1>Örnek Haber Sitesi</h1><h1>Sentetik <b>haber</b> başlığı</h1>",
    )
    r = extract_headline_lead(html, "ornekhaber.test")
    assert (r.headline, r.headline_source) == ("Sentetik haber başlığı", "h1")
    assert (r.lead, r.lead_source) == (LEAD, "meta")


def test_title_fallback_and_first_paragraph():
    html = page("<title>Sentetik haber başlığı | Örnek Haber</title>")
    r = extract_headline_lead(html, "ornekhaber.test", f"Sentetik haber başlığı\n{LEAD}\nİkinci paragraf.")
    assert (r.headline, r.headline_source) == ("Sentetik haber başlığı", "title")
    assert (r.lead, r.lead_source) == (LEAD, "first_paragraph")


def test_truncated_meta_completed_from_text():
    html = page(f'<title>Sentetik haber başlığı</title><meta name="description" content="{LEAD[:50]}...">')
    assert extract_headline_lead(html, "a.test", f"Giriş. {LEAD} Sonraki cümle.").lead == LEAD
    in_body = html.replace("<body>", f"<body><h2>{LEAD[:50]}...</h2><h2>{LEAD}</h2>")
    assert extract_headline_lead(in_body, "a.test", "Başka metin.").lead == LEAD
    assert complete_lead(LEAD, [LEAD + " Devam."]) == LEAD
    assert complete_lead("Metinde geçmeyen kesik bir spot...", [LEAD]) == "Metinde geçmeyen kesik bir spot..."


def test_json_ld():
    ld = json.dumps({"@graph": [{"@type": "NewsArticle", "headline": "Sentetik haber başlığı", "description": LEAD}]})
    r = extract_headline_lead(page(f'<script type="application/ld+json">{ld}</script>'), "a.test")
    assert (r.headline, r.lead) == ("Sentetik haber başlığı", LEAD)


def test_generic_texts_rejected():
    same = HeadlineLead("Örnek site ana sayfa", "title", None, None)
    generic = generic_texts([("a.test", f"u{i}", same) for i in range(3)] + [("b.test", "u", same)])
    assert generic["a.test"] and not generic["b.test"]
    r = extract_headline_lead(page("<title>Örnek site ana sayfa</title>"), "a.test", "", generic["a.test"])
    assert r.headline is None


def test_decode_and_site_name():
    text = '<meta charset="iso-8859-9"><title>Işık şöyle ğ</title>'
    assert decode_html(text.encode("cp1254")) == text
    assert decode_html(text.encode()) == text
    assert strip_site_name("Başlık - alt bölüm - Örnek Haber", "www.ornekhaber.test") == "Başlık - alt bölüm"
    assert extract_headline_lead("", "a.test").headline is None


def test_cached_page_live_and_wayback(tmp_path):
    def put(url: str, body: bytes) -> None:
        (tmp_path / f"{hashlib.sha256(url.encode()).hexdigest()}.bin").write_bytes(body)

    url = "http://ornek.test/a"
    api = {"archived_snapshots": {"closest": {"available": True, "status": "200", "timestamp": "20120101000000",
                                              "url": f"http://web.archive.org/web/20120101000000/{url}"}}}
    put(WAYBACK_API + quote(url, safe=""), json.dumps(api).encode())
    put(f"https://web.archive.org/web/20120101000000id_/{url}", b"arsiv")
    assert cached_page(url, "ok_live", tmp_path) is None
    put(url, b"canli")
    assert cached_page(url, "ok_live", tmp_path) == b"canli"
    assert cached_page(url, "ok_wayback", tmp_path) == b"arsiv"
