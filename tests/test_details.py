"""Ayrıştırıcı ve depolama — SENTETİK sayfa (gerçek kişi değil)."""

from anitsayac.collect.details_parser import parse_details
from anitsayac.collect.run_details import save_record
from anitsayac.store.db import connect, connect_identity

HTML = """<html><body><script>var x=1;</script><table>
<tr><td>Ad Soyad:</td><td>Örnek Kişi</td></tr>
<tr><td>Maktülün yaşı:</td><td>34</td></tr>
<tr><td>İl/ilçe:</td><td>Kurgu / Merkez</td></tr>
<tr><td>Tarih: 01/02/2025</td></tr>
<tr><td>Korunma talebi:</td><td>Var</td></tr>
<tr><td>Kaynak:</td><td><a href="https://haber.example/1">link</a></td></tr>
</table><img src="https://i.anitsayac.com/ii/x.jpg"></body></html>"""


def test_parse_and_save(tmp_path):
    rec = parse_details(HTML, 42)
    assert rec.fields["full_name"] == "Örnek Kişi"
    assert rec.fields["age"] == "34"
    assert rec.fields["location"] == "Kurgu / Merkez"
    assert rec.fields["date"] == "01/02/2025"
    assert rec.fields["protection_request"] == "Var"
    assert rec.links == ["https://haber.example/1"]
    assert rec.images == ["https://i.anitsayac.com/ii/x.jpg"]

    con, idcon = connect(tmp_path / "a.db"), connect_identity(tmp_path / "id.db")
    cid = save_record(con, idcon, rec, "raw")
    assert cid == "AS000042"
    # İsim analiz DB'sinde hiçbir tabloda yok
    dump = "\n".join(con.iterdump())
    assert "Örnek Kişi" not in dump
    assert idcon.execute("SELECT full_name FROM identity").fetchone()[0] == "Örnek Kişi"
