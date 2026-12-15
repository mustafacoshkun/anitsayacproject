"""Çerçeve kontrol sayfası (sentetik; sunucu açılmaz)."""

from anitsayac.extract.prompts import load_system_prompt
from anitsayac.framing import check_app as ca
from anitsayac.framing.run_framing import PROMPT_VERSION, SCHEMA
from anitsayac.framing.schema import FRAMING_FIELDS
from anitsayac.store.db import connect

NEWS = {f"N{i}": f"Başlık: Sentetik <b> tartışma {i}\nSpot: Gerçek olmayan spot." for i in range(4)}


def test_definitions_cover_all_fields():
    defs = ca.definitions(load_system_prompt(PROMPT_VERSION))
    assert set(defs) == {f.key for f in FRAMING_FIELDS} == set(ca.QUOTAS)
    assert all("var:" in d and "yok:" in d for d in defs.values())


def test_sample_is_fixed_and_page_escapes(tmp_path):
    main_db = connect(tmp_path / "main.db")
    main_db.executescript(SCHEMA)
    main_db.executemany("INSERT INTO framing VALUES (?, 'm', ?, 'tartisma', ?, 'tartışma', 1, '')",
                        [(n, PROMPT_VERSION, "yok" if n == "N0" else "var") for n in NEWS])
    path = tmp_path / "check.sqlite"
    con = ca.open_check_db(path)
    assert ca.draw_sample(con, main_db, "m") == 2  # kota
    main_db.execute("DELETE FROM framing")
    assert ca.draw_sample(con, main_db, "m") == 2

    rows = con.execute("SELECT item, news_id, field, evidence, choice, note FROM items ORDER BY item").fetchall()
    body = ca.page(rows, 0, NEWS, {})
    assert "Sentetik &lt;b&gt; <mark>tartışma</mark> 1" in body
    assert "1/2" in body and "0 tamamland" in body
