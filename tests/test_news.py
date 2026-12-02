"""Haber indirici yardımcıları (sentetik; ağ yok)."""

import json

from anitsayac.sources.news import extract_text, interleave_by_host, normalize_url, wayback_raw_url

SYN_HTML = (
    "<html><head><title>Sentetik</title></head><body><nav>Menü</nav><article><h1>Sentetik haber</h1>"
    + "".join(f"<p>Paragraf {i}: yalnızca test için yazılmış sentetik bir haber metnidir, gerçek olaya dayanmaz.</p>"
              for i in range(4))
    + "</article><footer>Alt bilgi</footer></body></html>"
).encode()


def test_extract_text_and_short_page():
    assert "sentetik bir haber" in extract_text(SYN_HTML)
    assert extract_text(b"<html><body><p>Kisa.</p></body></html>") is None


def test_wayback_and_urls():
    api = {"archived_snapshots": {"closest": {"available": True, "status": "200", "timestamp": "20120101000000",
                                              "url": "http://web.archive.org/web/20120101000000/http://ornek.test/a"}}}
    assert wayback_raw_url(json.dumps(api).encode()) == "https://web.archive.org/web/20120101000000id_/http://ornek.test/a"
    assert wayback_raw_url(b'{"archived_snapshots": {}}') is None
    assert normalize_url("//ornek.test/a") == "https://ornek.test/a"
    assert normalize_url("ornek.test/a") == "http://ornek.test/a"
    assert normalize_url("javascript:void(0)") is None
    rows = [("c1", "http://a.test/1"), ("c2", "http://a.test/2"), ("c3", "http://b.test/1")]
    assert [u for _, u in interleave_by_host(rows)][:2] == ["http://a.test/1", "http://b.test/1"]
