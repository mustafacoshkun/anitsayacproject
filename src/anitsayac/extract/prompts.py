"""Sürümlü prompt dosyalarının (`prompts/<sürüm>.md`) yüklenmesi ve kullanıcı mesajının kurulması."""

from __future__ import annotations

import json
from pathlib import Path

from anitsayac.config import PROJECT_ROOT
from anitsayac.extract.schema import FIELDS, FieldSpec

PROMPTS_DIR = PROJECT_ROOT / "prompts"


def load_system_prompt(version: str, prompts_dir: Path = PROMPTS_DIR) -> str:
    return (prompts_dir / f"{version}.md").read_text(encoding="utf-8").strip()


def build_user_message(source_text: str, fields: tuple[FieldSpec, ...] = FIELDS) -> str:
    catalog = {f.key: {"ad": f.label, "izinli_değerler": list(f.values)} for f in fields}
    return (
        "Alanlar:\n"
        + json.dumps(catalog, ensure_ascii=False, indent=1)
        + "\n\nHaber metni:\n<<<\n"
        + source_text
        + "\n>>>"
    )
