"""Çerçeve alanları ve doğrulaması. Anahtarlar `prompts/framing_v1.md` ile aynıdır.

Bilgi çıkarımından farkı: "yok" kanıt istemez (çerçevenin olmaması alıntılanamaz), "var" ister.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from anitsayac.extract.schema import UNKNOWN, FieldResult, FieldSpec
from anitsayac.extract.validate import ValidatedField, evidence_in_source

PRESENT, ABSENT = "var", "yok"


def _frame(key: str, label: str) -> FieldSpec:
    return FieldSpec(key, "B7-B9", label, (PRESENT, ABSENT))


JUSTIFYING_FRAMES: tuple[FieldSpec, ...] = (
    _frame("cinnet", "Cinnet veya öfke"),
    _frame("kiskanclik", "Kıskançlık veya aldatılma şüphesi"),
    _frame("namus", "Namus veya töre"),
    _frame("tartisma", "Tartışma"),
    _frame("ayrilik_talebi", "Ayrılık talebi veya reddedilme"),
    _frame("tahrik", "Tahrik"),
)
NARRATIVE_FEATURES: tuple[FieldSpec, ...] = (
    _frame("fail_perspektifi", "Fail perspektifinden anlatım"),
    _frame("sansasyonel_dil", "Sansasyonel dil"),
)
FRAMING_FIELDS = JUSTIFYING_FRAMES + NARRATIVE_FEATURES


def validate_frame(spec: FieldSpec, raw: Any, source_text: str) -> ValidatedField:
    """Kanıtı olmayan ya da metinde bulunmayan "var" → `bilinmiyor`; "yok" yanındaki kanıt atılır."""
    def result(value: str, *flags: str, raw_value=None, evidence=None, confidence=None) -> ValidatedField:
        return ValidatedField(key=spec.key, raw_value=raw_value, value=value, evidence=evidence,
                              confidence=confidence, flags=list(flags))

    try:
        r = FieldResult.model_validate(raw)
    except ValidationError:
        return result(UNKNOWN, "malformed")
    common = {"raw_value": r.value, "confidence": r.confidence}
    evidence = r.evidence if r.evidence and r.evidence.strip() else None
    if r.value not in spec.values:
        return result(UNKNOWN, "invalid_value", **common)
    if r.value == ABSENT:
        return result(ABSENT, *(["evidence_without_value"] if evidence else []), **common)
    if evidence is None:
        return result(UNKNOWN, "missing_evidence", **common)
    if not evidence_in_source(evidence, source_text):
        return result(UNKNOWN, "evidence_not_found", **common)
    return result(PRESENT, evidence=evidence, **common)


def validate_framing(raw_output: dict[str, Any], source_text: str) -> dict[str, ValidatedField]:
    return {
        spec.key: validate_frame(spec, raw_output[spec.key], source_text) if spec.key in raw_output
        else ValidatedField(key=spec.key, raw_value=None, value=UNKNOWN, evidence=None, confidence=None,
                            flags=["missing_field"])
        for spec in FRAMING_FIELDS
    }


def broken_count(validated: dict[str, ValidatedField]) -> int:
    """Biçimi bozuk veya eksik alan sayısı (düzeltme isteği gerektirir)."""
    return sum(bool({"malformed", "missing_field"} & set(v.flags)) for v in validated.values())
