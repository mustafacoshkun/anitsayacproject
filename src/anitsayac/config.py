"""`config/settings.yaml` okuyucu."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS = PROJECT_ROOT / "config" / "settings.yaml"


class ScraperSettings(BaseModel):
    base_url: str
    delay_seconds: float = 3
    user_agent: str


class LLMSettings(BaseModel):
    base_url: str
    base_url_secondary: str | None = None
    extract_models: list[str] = []
    vlm_model: str | None = None
    temperature: float = 0
    prompt_version: str


class Settings(BaseModel):
    ethics_status: Literal["pre_approval", "approved"]
    ethics_decision_ref: str | None = None
    data_collection_start: str | None = None
    pilot_max_records: int = 200
    local_only: bool = True
    scraper: ScraperSettings
    llm: LLMSettings

    # Ayar dosyasının yolu (tarih kaydı için geri yazmada kullanılır)
    source_path: Path | None = None


def load_settings(path: Path = DEFAULT_SETTINGS) -> Settings:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Settings(**data, source_path=path)
