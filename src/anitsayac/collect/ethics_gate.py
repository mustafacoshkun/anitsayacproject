"""Ethics gate: etik onayı ve şifreli depolama olmadan canlı istek atılmaz.

Etik onay koşulları. Kapı üç koşulu birlikte arar:
1. `ethics_status == "approved"`
2. `ethics_decision_ref` dolu (karar tarihi/sayısı)
3. Ham verinin yazılacağı dizin şifreli diskte
   (Mac: AES-256 şifreli disk görüntüsü veya FileVault; Ubuntu: LUKS/dm-crypt)

Mac: FileVault açılmaz; proje verisi şifreli bir
`.sparsebundle` görüntüsünde tutulur, `data/` bu görüntünün bağlama noktasına bağlanır.
"""

from __future__ import annotations

import os
import platform
import plistlib
import re
import subprocess
from datetime import date
from pathlib import Path

from anitsayac.config import PROJECT_ROOT, Settings


class EthicsGateError(RuntimeError):
    """Etik veya depolama koşulu sağlanmadığında fırlatılır; canlı istek atılmaz."""


def is_storage_encrypted(path: Path) -> bool:
    """`path`'in bulunduğu disk şifreli mi? Belirlenemezse False (temkinli varsayılan)."""
    system = platform.system()
    try:
        if system == "Darwin":
            if _mac_path_on_encrypted_image(path):
                return True
            out = subprocess.run(["fdesetup", "status"], capture_output=True, text=True, timeout=10).stdout
            return "FileVault is On" in out
        if system == "Linux":
            return _linux_path_on_crypt_device(path)
    except (OSError, subprocess.SubprocessError):
        return False
    return False


def _mount_point(path: Path) -> Path:
    """Sembolik bağları çözerek `path`'in bağlı olduğu bağlama noktasını bulur."""
    p = path.resolve()
    while not p.exists():
        p = p.parent
    while not os.path.ismount(p):
        p = p.parent
    return p


def _mac_path_on_encrypted_image(path: Path) -> bool:
    """`path` şifreli bir disk görüntüsünün (hdiutil) bağlama noktasında mı?"""
    mount = str(_mount_point(path))
    if mount == "/":
        return False
    info = subprocess.run(["hdiutil", "info", "-plist"], capture_output=True, timeout=10).stdout
    return mount_is_encrypted_image(plistlib.loads(info), mount)


def mount_is_encrypted_image(hdiutil_info: dict, mount: str) -> bool:
    """`hdiutil info -plist` çıktısında bu bağlama noktasını sağlayan görüntü şifreli mi?"""
    for image in hdiutil_info.get("images", []):
        for entity in image.get("system-entities", []):
            if entity.get("mount-point") == mount:
                return bool(image.get("image-encrypted", False))
    return False


def _linux_path_on_crypt_device(path: Path) -> bool:
    existing = path
    while not existing.exists():
        existing = existing.parent
    source = subprocess.run(
        ["findmnt", "-n", "-o", "SOURCE", "--target", str(existing)],
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()
    if not source:
        return False
    # Kaynak aygıtın ve üst aygıtlarının türlerinde "crypt" var mı?
    types = subprocess.run(
        ["lsblk", "-s", "-n", "-o", "TYPE", source], capture_output=True, text=True, timeout=10
    ).stdout.split()
    return "crypt" in types


def check_gate(settings: Settings, raw_dir: Path | None = None) -> None:
    """Koşullardan biri sağlanmazsa EthicsGateError fırlatır."""
    if settings.ethics_status != "approved":
        raise EthicsGateError(
            f"ethics_status = {settings.ethics_status!r}. Etik kurul onayı olmadan canlı istek atılmaz "
            "(robots.txt dahil)."
        )
    if not settings.ethics_decision_ref:
        raise EthicsGateError(
            "ethics_decision_ref boş. Onay kararının tarih ve sayısı girilmeden toplama başlamaz."
        )
    raw_dir = raw_dir or PROJECT_ROOT / "data" / "raw"
    if not is_storage_encrypted(raw_dir):
        raise EthicsGateError(
            f"{raw_dir} şifreli bir diskte değil (Mac: şifreli disk görüntüsü, Ubuntu: LUKS). "
            "Ham veri şifresiz diske yazılmaz."
        )


def record_collection_start(
    settings: Settings, progress_md: Path | None = None, today: date | None = None
) -> bool:
    """İlk canlı istek tarihini settings.yaml ve PROGRESS.md'ye yazar. Zaten yazılmışsa hiçbir şey yapmaz.

    YAML yorumlarını korumak için dosya satır düzeyinde güncellenir.
    """
    if settings.data_collection_start:
        return False
    if settings.source_path is None:
        raise ValueError("Settings.source_path bilinmiyor; tarih geri yazılamaz.")
    stamp = (today or date.today()).isoformat()
    text = settings.source_path.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r"^data_collection_start:\s*null", f'data_collection_start: "{stamp}"', text, flags=re.M
    )
    if n != 1:
        raise ValueError("settings.yaml içinde 'data_collection_start: null' satırı bulunamadı.")
    settings.source_path.write_text(new_text, encoding="utf-8")
    settings.data_collection_start = stamp

    progress_md = progress_md or PROJECT_ROOT / "docs" / "PROGRESS.md"
    with progress_md.open("a", encoding="utf-8") as f:
        f.write(
            f"\n## {stamp} — Veri toplama başladı (otomatik kayıt)\n"
            f"- İlk canlı istek: {stamp}. Etik karar: {settings.ethics_decision_ref}.\n"
        )
    return True
