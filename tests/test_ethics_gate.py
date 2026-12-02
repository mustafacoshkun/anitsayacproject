import re
from datetime import date
from pathlib import Path

import pytest

from anitsayac.collect import ethics_gate
from anitsayac.collect.ethics_gate import EthicsGateError, check_gate, record_collection_start
from anitsayac.collect.fetcher import GatedFetcher
from anitsayac.config import DEFAULT_SETTINGS, load_settings


def make_settings(tmp_path: Path, status="approved", ref='"EGEBAYEK test"'):
    text = DEFAULT_SETTINGS.read_text(encoding="utf-8")
    text = re.sub(r"^ethics_status:.*$", f"ethics_status: {status}", text, flags=re.M)
    text = re.sub(r"^ethics_decision_ref:.*$", f"ethics_decision_ref: {ref}", text, flags=re.M)
    text = re.sub(r"^data_collection_start:.*$", "data_collection_start: null", text, flags=re.M)
    p = tmp_path / "settings.yaml"
    p.write_text(text, encoding="utf-8")
    return load_settings(p)


def test_real_settings_are_approved_with_ref():
    # Onay 25.11.2026'da geldi (protokol 3584); karar referansı dolu olmalı
    s = load_settings()
    assert s.ethics_status == "approved"
    assert s.ethics_decision_ref and "3584" in s.ethics_decision_ref


def test_mount_is_encrypted_image():
    info = {
        "images": [
            {
                "image-path": "/x/plain.dmg",
                "image-encrypted": False,
                "system-entities": [{"mount-point": "/Volumes/Plain"}],
            },
            {
                "image-path": "/x/anitsayac_data.sparsebundle",
                "image-encrypted": True,
                "system-entities": [{"dev-entry": "/dev/disk5"}, {"mount-point": "/Volumes/anitsayac_data"}],
            },
        ]
    }
    assert ethics_gate.mount_is_encrypted_image(info, "/Volumes/anitsayac_data")
    assert not ethics_gate.mount_is_encrypted_image(info, "/Volumes/Plain")
    assert not ethics_gate.mount_is_encrypted_image(info, "/Volumes/None")


def test_gate_blocks_pre_approval(tmp_path):
    s = make_settings(tmp_path, status="pre_approval")
    with pytest.raises(EthicsGateError, match="onayı"):
        check_gate(s, raw_dir=tmp_path)


def test_gate_blocks_missing_decision_ref(tmp_path):
    s = make_settings(tmp_path, ref="null")
    with pytest.raises(EthicsGateError, match="ethics_decision_ref"):
        check_gate(s, raw_dir=tmp_path)


def test_gate_blocks_unencrypted_storage(tmp_path, monkeypatch):
    s = make_settings(tmp_path)
    monkeypatch.setattr(ethics_gate, "is_storage_encrypted", lambda p: False)
    with pytest.raises(EthicsGateError, match="şifreli"):
        check_gate(s, raw_dir=tmp_path)


def test_gate_passes_when_all_conditions_met(tmp_path, monkeypatch):
    s = make_settings(tmp_path)
    monkeypatch.setattr(ethics_gate, "is_storage_encrypted", lambda p: True)
    check_gate(s, raw_dir=tmp_path)


def test_fetcher_cannot_be_created_pre_approval(tmp_path):
    s = make_settings(tmp_path, status="pre_approval")
    with pytest.raises(EthicsGateError):
        GatedFetcher(s, cache_dir=tmp_path / "cache")


def test_record_collection_start_is_written_once(tmp_path):
    s = make_settings(tmp_path)
    progress = tmp_path / "PROGRESS.md"
    progress.write_text("# log\n", encoding="utf-8")
    assert record_collection_start(s, progress, today=date(2026, 11, 27))
    assert 'data_collection_start: "2026-11-27"' in s.source_path.read_text(encoding="utf-8")
    assert "Veri toplama başladı" in progress.read_text(encoding="utf-8")
    # ikinci çağrı hiçbir şey yazmaz
    assert not record_collection_start(s, progress, today=date(2026, 11, 28))
    assert progress.read_text(encoding="utf-8").count("Veri toplama başladı") == 1
