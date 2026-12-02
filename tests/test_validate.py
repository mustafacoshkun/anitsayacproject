from anitsayac.extract.schema import FIELDS, FIELDS_BY_KEY, UNKNOWN, response_json_schema
from anitsayac.extract.validate import evidence_in_source, validate_extraction, validate_field


def test_every_field_allows_unknown():
    assert all(UNKNOWN in f.values for f in FIELDS)


def test_schema_has_enums_and_requires_all_fields():
    schema = response_json_schema()
    assert schema["required"] == [f.key for f in FIELDS]
    assert UNKNOWN in schema["properties"]["method"]["properties"]["value"]["enum"]


def test_evidence_matching_ignores_line_breaks_and_quote_styles():
    src = "A.K., iki ay önce eşi hakkında karakola şikâyette\nbulunmuş ve “uzaklaştırma” kararı"
    assert evidence_in_source('karakola şikâyette bulunmuş ve "uzaklaştırma"', src)
    assert not evidence_in_source("karakola şikâyet etmiş", src)
    assert not evidence_in_source("   ", src)


def test_smoke_output_fabricated_evidence_is_rejected(cases, smoke_output):
    text = cases["syn-001"]["text"]
    res = validate_extraction(smoke_output, text)
    rel = res["perpetrator_relation"]
    assert rel.raw_value == "eski koca"
    assert rel.value == UNKNOWN and "evidence_not_found" in rel.flags


def test_smoke_output_value_without_evidence_is_rejected(cases, smoke_output):
    res = validate_extraction(smoke_output, cases["syn-001"]["text"])
    v = res["protection_order_violation"]
    assert v.raw_value == "yok" and v.value == UNKNOWN and v.flags == ["missing_evidence"]


def test_smoke_output_irrelevant_evidence_is_not_caught(cases, smoke_output):
    # Bilinen sınırlılık: kanıt metinde geçiyor ama değeri desteklemiyor. Bu katman yakalayamaz.
    res = validate_extraction(smoke_output, cases["syn-001"]["text"])
    assert res["separation_process"].value == "var" and res["separation_process"].flags == []


def test_smoke_output_correct_fields_survive(cases, smoke_output):
    case = cases["syn-001"]
    res = validate_extraction(smoke_output, case["text"])
    for key in [
        "victim_age_group",
        "method",
        "perpetrator_status",
        "prior_complaint",
        "protection_order",
        "children_present",
    ]:
        assert res[key].value == case["expected"][key] and res[key].flags == [], key


def test_fields_missing_from_output_become_unknown(cases, smoke_output):
    res = validate_extraction(smoke_output, cases["syn-001"]["text"])
    assert res["weapon_license"].value == UNKNOWN and res["weapon_license"].flags == ["missing_field"]


def test_invalid_value_and_malformed():
    spec = FIELDS_BY_KEY["method"]
    v = validate_field(spec, {"value": "zehir", "evidence": None, "confidence": 0.4}, "metin")
    assert v.value == UNKNOWN and "invalid_value" in v.flags
    m = validate_field(spec, {"value": "darp"}, "metin")
    assert m.value == UNKNOWN and m.flags == ["malformed"]


def test_unknown_with_evidence_is_flagged_but_kept_unknown(cases):
    text = cases["syn-002"]["text"]
    v = validate_field(
        FIELDS_BY_KEY["method"], {"value": UNKNOWN, "evidence": "ölü bulundu", "confidence": 0.3}, text
    )
    assert v.value == UNKNOWN and v.flags == ["evidence_without_value"]
