import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def cases():
    return {
        c["case_id"]: c for c in json.loads((FIXTURES / "synthetic_cases.json").read_text(encoding="utf-8"))
    }


@pytest.fixture
def smoke_output():
    return json.loads((FIXTURES / "smoke_test_model_output.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Testlerde hiçbir canlı ağ isteği atılamaz."""
    import socket

    def guard(*args, **kwargs):
        raise AssertionError("Testte ağ erişimi denendi")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
