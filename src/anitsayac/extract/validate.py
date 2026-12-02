"""Son işlem doğrulaması: model çıktısı kanıt kurallarına göre düzeltilir ve işaretlenir.

Kurallar (kanıt zorunluluğu; duman testi, 2026-11-02):
1. Değer izinli değilse → `bilinmiyor` (invalid_value).
2. Kanıt kaynak metinde birebir yoksa → `bilinmiyor` (evidence_not_found). Uydurma/birleştirilmiş alıntıyı yakalar.
3. `bilinmiyor` dışı bir değerin kanıtı yoksa → `bilinmiyor` (missing_evidence).
4. `bilinmiyor` değere kanıt verilmişse değer korunur, yalnızca işaretlenir (evidence_without_value).

Kanıt metinde geçse de alakasız olabilir (testte "ayrılık süreci" örneği). Bunu bu katman yakalayamaz;
iki model anlaşması ve insan hakemliği gerekir.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from pydantic import BaseModel, ValidationError

from anitsayac.extract.schema import FIELDS, UNKNOWN, FieldResult, FieldSpec

# Tipografik tırnak/kesme işaretleri ve tireleri tek biçime indir
_CHAR_MAP = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "–": "-", "—": "-"})


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_CHAR_MAP)
    return re.sub(r"\s+", " ", text).strip()


def evidence_in_source(evidence: str, source_text: str) -> bool:
    ev = normalize_text(evidence)
    return bool(ev) and ev in normalize_text(source_text)


class ValidatedField(BaseModel):
    key: str
    raw_value: str | None
    value: str
    evidence: str | None
    confidence: float | None
    flags: list[str]


def validate_field(spec: FieldSpec, raw: Any, source_text: str) -> ValidatedField:
    try:
        result = FieldResult.model_validate(raw)
    except ValidationError:
        return ValidatedField(
            key=spec.key, raw_value=None, value=UNKNOWN, evidence=None, confidence=None, flags=["malformed"]
        )

    flags: list[str] = []
    value, evidence = result.value, result.evidence
    if evidence is not None and not evidence.strip():
        evidence = None

    if value not in spec.values:
        flags.append("invalid_value")
        value = UNKNOWN
    if evidence is not None and not evidence_in_source(evidence, source_text):
        flags.append("evidence_not_found")
        value, evidence = UNKNOWN, None
    if value != UNKNOWN and evidence is None and "evidence_not_found" not in flags:
        flags.append("missing_evidence")
        value = UNKNOWN
    if result.value == UNKNOWN and evidence is not None:
        flags.append("evidence_without_value")

    return ValidatedField(
        key=spec.key,
        raw_value=result.value,
        value=value,
        evidence=evidence,
        confidence=result.confidence,
        flags=flags,
    )


def validate_extraction(
    raw_output: dict[str, Any], source_text: str, fields: tuple[FieldSpec, ...] = FIELDS
) -> dict[str, ValidatedField]:
    """Tüm alanları doğrular. Çıktıda olmayan alan `bilinmiyor` + missing_field olur."""
    out: dict[str, ValidatedField] = {}
    for spec in fields:
        if spec.key not in raw_output:
            out[spec.key] = ValidatedField(
                key=spec.key,
                raw_value=None,
                value=UNKNOWN,
                evidence=None,
                confidence=None,
                flags=["missing_field"],
            )
        else:
            out[spec.key] = validate_field(spec, raw_output[spec.key], source_text)
    return out
