"""Çerçeve kodlaması (sentetik; ağ ve model yok)."""

import json

import pytest

from anitsayac.extract.llm_client import LocalLLMClient
from anitsayac.extract.prompts import load_system_prompt
from anitsayac.framing import run_framing as rf
from anitsayac.framing.schema import FRAMING_FIELDS, validate_framing
from anitsayac.store.db import connect

TEXT = "Başlık: Sentetik başlık: çıkan tartışma kanlı bitti\nSpot: Test için yazılmış, gerçek olmayan bir spot."


def output(**present: str) -> dict:
    return {f.key: {"value": "var" if f.key in present else "yok", "evidence": present.get(f.key), "confidence": 0.9}
            for f in FRAMING_FIELDS}


def test_prompt_defines_every_field():
    prompt = load_system_prompt(rf.PROMPT_VERSION)
    assert all(f"- {f.key}:" in prompt for f in FRAMING_FIELDS)


def test_validation_rules():
    raw = output(tartisma="çıkan tartışma", cinnet="cinnet getirdi")
    raw["namus"] = {"value": "var", "evidence": None, "confidence": 0.5}
    raw["tahrik"] = "yok"
    raw["sansasyonel_dil"] = {"value": "yok", "evidence": "kanlı bitti", "confidence": 0.5}
    del raw["kiskanclik"]
    got = {k: (v.value, v.flags) for k, v in validate_framing(raw, TEXT).items()}
    assert got["tartisma"] == ("var", [])
    assert got["cinnet"] == ("bilinmiyor", ["evidence_not_found"])
    assert got["namus"] == ("bilinmiyor", ["missing_evidence"])
    assert got["tahrik"] == ("bilinmiyor", ["malformed"])
    assert got["sansasyonel_dil"] == ("yok", ["evidence_without_value"])
    assert got["kiskanclik"] == ("bilinmiyor", ["missing_field"])
    assert got["ayrilik_talebi"] == ("yok", [])


def test_load_news_drops_incomplete_and_duplicates(tmp_path):
    rows = [
        {"case_id": "c1", "url": "u1", "headline": "Başlık", "lead": "Spot"},
        {"case_id": "c2", "url": "u1", "headline": "Başlık", "lead": "Spot"},
        {"case_id": "c3", "url": "u2", "headline": None, "lead": "Spot"},
    ]
    path = tmp_path / "h.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert rf.load_news(path) == {rf.news_id_for("u1"): "Başlık: Başlık\nSpot: Spot"}


def test_run_corrects_resumes_and_stores(tmp_path, monkeypatch, capsys):
    replies = [{f.key: "yok" for f in FRAMING_FIELDS}, output(tartisma="çıkan tartışma"), output()]
    sent = []

    def fake_post(self, path, payload):
        sent.append(payload)
        return {"choices": [{"message": {"content": json.dumps(replies.pop(0))}}]}

    monkeypatch.setattr(LocalLLMClient, "_post", fake_post)
    con = connect(tmp_path / "t.db")
    con.executescript(rf.SCHEMA)
    news = {"N1": TEXT, "N2": TEXT}
    client = LocalLLMClient("http://localhost:8080/v1", "a")
    assert rf.run_model(con, client, news, 0, 1) == 1
    assert sent[1]["messages"][-1]["content"] == rf.CORRECTION
    assert rf.pending_news(con, news, "a") == ["N2"]
    assert rf.run_model(con, client, news, 0, None) == 1
    assert con.execute("SELECT news_id FROM framing WHERE value = 'var'").fetchall() == [("N1",)]
    con.execute("INSERT INTO framing SELECT news_id, 'b', prompt_version, field, value, evidence, confidence, flags"
                " FROM framing")
    rf.print_agreement(con, ["a", "b"])
    assert "1.00" in capsys.readouterr().out


def test_failed_news_skipped_after_three_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(LocalLLMClient, "_post", lambda *a: {"choices": [{"message": {"content": "bozuk"}}]})
    con = connect(tmp_path / "t.db")
    con.executescript(rf.SCHEMA)
    for _ in range(rf.MAX_FAILED_RUNS):
        assert rf.run_model(con, LocalLLMClient("http://localhost:8080/v1", "a"), {"N1": TEXT}, 0, None) == 0
    assert rf.pending_news(con, {"N1": TEXT}, "a") == []


def test_kappa():
    assert rf.cohen_kappa([("var", "var"), ("yok", "yok")]) == 1
    assert rf.cohen_kappa([("yok", "yok")]) is None
    assert rf.cohen_kappa([("var", "var"), ("var", "yok"), ("yok", "var"), ("yok", "yok")]) == pytest.approx(0)


def test_katlet_rule_matches_turkish_forms():
    from anitsayac.framing.apply_rules import katlet_evidence

    assert katlet_evidence("Başlık: Eşini KATLEDİLDİ sandılar") == "katledildi"
    assert katlet_evidence("Spot: Kadını katletti") == "katletti"
    assert katlet_evidence("Spot: Katliam gibi kaza") is None
    assert katlet_evidence("Spot: Tartışma çıktı") is None
