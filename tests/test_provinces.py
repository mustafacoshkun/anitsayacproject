"""İl eşleştirme testleri (sentetik değerler)."""

from anitsayac.geo.provinces import ABROAD, PROVINCES, normalize_province


def test_all_provinces_map_to_themselves():
    assert len(set(PROVINCES)) == 81
    assert all(normalize_province(p) == p for p in PROVINCES)


def test_case_aliases_districts_and_typos():
    assert normalize_province("istanbul") == "İstanbul"
    assert normalize_province("Urfa") == "Şanlıurfa"
    assert normalize_province("Çorlu") == "Tekirdağ"
    assert normalize_province("Kastomonu") == "Kastamonu"
    assert normalize_province("Agrı") == "Ağrı"


def test_abroad_ambiguous_and_empty():
    assert normalize_province("Kıbrıs") == ABROAD
    assert normalize_province("Ereğli") is None
    assert normalize_province("Edremit") is None
    assert normalize_province("") is None
    assert normalize_province(None) is None
    assert normalize_province("Tespit Edilemeyen") is None
