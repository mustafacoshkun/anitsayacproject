"""Korunma talebi kontrol sayfası (sentetik; sunucu açılmaz)."""

import sqlite3

import pandas as pd
import pytest

from anitsayac.analysis import protection_check as pc
from anitsayac.analysis.rq2 import add_verified


def make_dbs(tmp_path):
    text = tmp_path / "t.txt"
    text.write_text("Sentetik <b> haber", encoding="utf-8")
    main_db = sqlite3.connect(":memory:")
    main_db.execute("CREATE TABLE enriched (case_id TEXT, field TEXT, enriched TEXT, source TEXT)")
    main_db.execute("CREATE TABLE sources (case_id TEXT, url TEXT, text_path TEXT)")
    main_db.executemany("INSERT INTO enriched VALUES (?, 'protection_request', ?, ?)", [
        ("c1", "var", "models_agree"), ("c2", "var", "models_agree"), ("c3", "yok", "models_agree"),
        ("c4", "var", "anitsayac"), ("c5", "bilinmiyor", "none")])
    main_db.executemany("INSERT INTO sources VALUES (?, 'u', ?)", [(f"c{i}", str(text)) for i in range(1, 6)])
    return pc.open_db(tmp_path / "check.sqlite"), main_db


def test_items_are_all_changes_and_page_hides_model_value(tmp_path):
    con, main_db = make_dbs(tmp_path)
    assert pc.build_items(con, main_db) == 3
    main_db.execute("DELETE FROM enriched")
    assert pc.build_items(con, main_db) == 3  # liste sabit
    body = pc.page(con, "A", "tok", pc.items_for(con, "A"), 0)
    assert "Sentetik &lt;b&gt; haber" in body and "models_agree" not in body and " checked" not in body
    assert pc.items_for(con, "U") == []


def test_adjudication_and_report(tmp_path):
    con, main_db = make_dbs(tmp_path)
    pc.build_items(con, main_db)
    values = dict(con.execute("SELECT item, model_value FROM items"))
    first_var = min(i for i, v in values.items() if v == "var")
    for i, v in values.items():
        con.execute("INSERT INTO answers VALUES ('A', ?, ?, '', '')", (i, v))
    assert "bitmedi" in pc.report(con)
    for i, v in values.items():
        con.execute("INSERT INTO answers VALUES ('B', ?, ?, '', '')", (i, "belirtilmemis" if i == first_var else v))
    assert [i for i, _ in pc.items_for(con, "U")] == [first_var]
    assert "uzlaşma bekleyen: 1" in pc.report(con)
    con.execute("INSERT INTO answers VALUES ('U', ?, 'belirtilmemis', '', '')", (first_var,))
    assert "model 'var': 1/2" in pc.report(con) and "model 'yok': 1/1" in pc.report(con)
    assert sorted(pc.final_values(con).values()) == ["belirtilmemis", "var", "yok"]


def test_verified_series_replaces_only_checked_changes():
    df = pd.DataFrame({
        "case_id": ["c1", "c2", "c4", "c1"],
        "field": ["protection_request"] * 3 + ["method"],
        "source": ["models_agree", "models_agree", "anitsayac", "models_agree"],
        "enriched": ["var", "var", "var", "boğma"],
    })
    out = add_verified(df, {"c1": "belirtilmemis", "c2": "var"})
    assert out["verified"].tolist() == ["bilinmiyor", "var", "var", "boğma"]
    with pytest.raises(ValueError):
        add_verified(df, {"c1": "var"})
