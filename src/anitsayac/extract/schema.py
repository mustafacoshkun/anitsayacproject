"""Çıkarım şeması. Alanlar etik başvurusundaki kodlama formuna (06) karşılık gelir.

Her alan `{value, evidence, confidence}` döner. Değerler Türkçe tutulur (kaynak metin ve Anıt Sayaç Türkçe).
A5 (öldürülme nedeni) 02.12.2026'da Anıt Sayaç'taki sık etiketler gruplanarak eklendi (extract_v2);
v3'te Uluyol (2026) temel alınarak düşmanlık/intikam eklendi.
B7–B9 (çerçeve, RQ3) ayrı bir görev olarak sonra eklenecek; B10 çıkarım değil sayımdır.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

UNKNOWN = "bilinmiyor"
NOT_APPLICABLE = "uygulanamaz"


@dataclass(frozen=True)
class FieldSpec:
    key: str  # kod/şema anahtarı (İngilizce)
    form_code: str  # kodlama formundaki kod (A2, B3a, ...)
    label: str  # prompt'ta modele gösterilen Türkçe ad
    values: tuple[str, ...]  # izinli değerler; UNKNOWN her zaman dahil


def _spec(key: str, code: str, label: str, *values: str) -> FieldSpec:
    vals = values if UNKNOWN in values else (*values, UNKNOWN)
    return FieldSpec(key, code, label, vals)


_YES_NO = ("var", "yok")

FIELDS: tuple[FieldSpec, ...] = (
    # RQ1: Anıt Sayaç alanları
    _spec("victim_age_group", "A2", "Mağdurun yaş grubu", "reşit", "reşit değil"),
    # A5: kategoriler Uluyol (2026, s. 324) temel alınarak oluşturuldu; "nefret" Anıt Sayaç'taki
    # "Nefret Cinayeti" etiketi için eklendi. Anıt Sayaç'ın ~190 serbest etiketi analizde bu gruplara eşlenir.
    _spec(
        "killing_reason",
        "A5",
        "Öldürülme nedeni (haberde belirtilen)",
        "tartışma",
        "kıskançlık",
        "boşanma veya ayrılık isteği",
        "reddedilme",
        "kadının kendi hayatına dair kararı",
        "aldatma şüphesi",
        "namus veya töre",
        "para veya ekonomik",
        "başkasını korurken",
        "cinsel saldırı",
        "düşmanlık veya intikam",
        "nefret",
        "diğer",
    ),
    _spec(
        "perpetrator_relation",
        "A6",
        "Failin yakınlık derecesi",
        "koca",
        "eski koca",
        "sevgili",
        "eski sevgili",
        "nişanlı",
        "baba",
        "oğul",
        "kardeş",
        "diğer akraba",
        "tanıdık",
        "yabancı",
    ),
    _spec("protection_request", "A7", "Korunma talebi", *_YES_NO),
    _spec(
        "method", "A8", "Öldürülme şekli", "ateşli silah", "kesici alet", "boğma", "darp", "yakma", "diğer"
    ),
    _spec(
        "perpetrator_status",
        "A9",
        "Failin durumu",
        "tutuklandı",
        "gözaltında",
        "intihar",
        "intihar girişimi",
        "aranıyor",
        "serbest",
        "diğer",
    ),
    # Zenginleştirme alanları
    _spec("perpetrator_age_group", "B1", "Failin yaş grubu", "reşit", "reşit değil"),
    _spec("location_type", "B2", "Olay yeri türü", "ev", "sokak", "işyeri", "diğer"),
    # RQ6: kurumsal temas
    _spec("prior_complaint", "B3a", "Önceki şikâyet (kolluk/savcılık)", *_YES_NO),
    _spec("protection_order", "B3b", "Koruma veya uzaklaştırma kararı (6284)", "var", "süresi dolmuş", "yok"),
    _spec("protection_order_violation", "B3c", "Koruma kararının ihlali", "var", "yok", NOT_APPLICABLE),
    _spec("kades_use", "B3d", "KADES uygulaması kullanımı", *_YES_NO),
    _spec("prior_violence", "B3e", "Önceki tehdit veya şiddet öyküsü", *_YES_NO),
    _spec("separation_process", "B4", "Boşanma veya ayrılık süreci", *_YES_NO),
    _spec("children_present", "B5", "Çocukların olay yerinde bulunması", *_YES_NO),
    _spec("weapon_license", "B6", "Silahın ruhsat durumu", "ruhsatlı", "ruhsatsız", NOT_APPLICABLE),
)

FIELDS_BY_KEY = {f.key: f for f in FIELDS}


class FieldResult(BaseModel):
    value: str
    evidence: str | None
    confidence: float = Field(ge=0, le=1)


def response_json_schema(fields: tuple[FieldSpec, ...] = FIELDS) -> dict[str, Any]:
    """OpenAI uyumlu `response_format.json_schema` için şema (enum'lar dahil).

    Duman testi (2026-11-02): şema zorlanmadan model bu yapıyı vermedi; zorunludur.
    """

    def field_schema(spec: FieldSpec) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "value": {"type": "string", "enum": list(spec.values)},
                "evidence": {"type": ["string", "null"]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            },
            "required": ["value", "evidence", "confidence"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {f.key: field_schema(f) for f in fields},
        "required": [f.key for f in fields],
        "additionalProperties": False,
    }
