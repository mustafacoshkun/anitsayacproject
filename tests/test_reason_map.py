from anitsayac.analysis.reason_map import map_label


def test_map_label_synthetic():
    assert map_label("Tespit Edilemyen")[0] == "bilinmiyor"
    assert map_label("Tartışma, Boşanma Talebi")[0] == "boşanma veya ayrılık isteği"
    assert map_label("Kızını Korumaya Çalışırken")[0] == "başkasını korurken"
    assert map_label("Tehdit, Kin")[0] == "düşmanlık veya intikam"
    assert map_label("Reddedilme, Namus")[2] is True
