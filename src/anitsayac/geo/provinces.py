"""Anıt Sayaç il/ilçe alanını 81 ile eşler (RQ5 ve RQ6 il düzeyi).

Sıra: (1) il adı ya da yerleşik eski adı (Urfa, Maraş, Afyon, Dersim, İçel, Adapazarı); (2) tek bir ile ait
ilçe adı; (3) yurt dışı → ABROAD; (4) yazım hatası için yakın eşleşme (Türkçe harfler sadeleştirilerek;
difflib, benzerlik ≥ FUZZY_CUTOFF); (5) kalanlar → None (bilinmiyor). Birden çok ilde aynı adı
taşıyan ilçeler (ör. Ereğli, Aksu) bilinmiyor sayılır.
"""

from __future__ import annotations

import difflib

ABROAD = "yurt dışı"
FUZZY_CUTOFF = 0.8

# Plaka sırasıyla 81 il
PROVINCES: tuple[str, ...] = (
    "Adana", "Adıyaman", "Afyonkarahisar", "Ağrı", "Amasya", "Ankara", "Antalya", "Artvin", "Aydın", "Balıkesir",
    "Bilecik", "Bingöl", "Bitlis", "Bolu", "Burdur", "Bursa", "Çanakkale", "Çankırı", "Çorum", "Denizli",
    "Diyarbakır", "Edirne", "Elazığ", "Erzincan", "Erzurum", "Eskişehir", "Gaziantep", "Giresun", "Gümüşhane",
    "Hakkari", "Hatay", "Isparta", "Mersin", "İstanbul", "İzmir", "Kars", "Kastamonu", "Kayseri", "Kırklareli",
    "Kırşehir", "Kocaeli", "Konya", "Kütahya", "Malatya", "Manisa", "Kahramanmaraş", "Mardin", "Muğla", "Muş",
    "Nevşehir", "Niğde", "Ordu", "Rize", "Sakarya", "Samsun", "Siirt", "Sinop", "Sivas", "Tekirdağ", "Tokat",
    "Trabzon", "Tunceli", "Şanlıurfa", "Uşak", "Van", "Yozgat", "Zonguldak", "Aksaray", "Bayburt", "Karaman",
    "Kırıkkale", "Batman", "Şırnak", "Bartın", "Ardahan", "Iğdır", "Yalova", "Karabük", "Kilis", "Osmaniye",
    "Düzce",
)
ALIASES = {
    "urfa": "Şanlıurfa", "maraş": "Kahramanmaraş", "afyon": "Afyonkarahisar", "dersim": "Tunceli",
    "içel": "Mersin", "adapazarı": "Sakarya", "antep": "Gaziantep", "hakkâri": "Hakkari",
}
# Yalnızca tek bir ilde bulunan ilçeler (verideki değerlerden; gerektikçe genişletilir)
DISTRICTS = {
    "akhisar": "Manisa", "alanya": "Antalya", "bodrum": "Muğla", "izmit": "Kocaeli", "akyazı": "Sakarya",
    "arnavutköy": "İstanbul", "ayvalık": "Balıkesir", "buca": "İzmir",
    "datça": "Muğla", "devrek": "Zonguldak", "didim": "Aydın", "doğubayazıt": "Ağrı", "doğu beyazıt": "Ağrı",
    "edremit": None, "eğirdir": "Isparta", "ergani": "Diyarbakır", "fatsa": "Ordu", "fethiye": "Muğla",
    "gazipaşa": "Antalya", "gebze": "Kocaeli", "gemlik": "Bursa", "harran": "Şanlıurfa", "karamürsel": "Kocaeli",
    "kaş": "Antalya", "keşan": "Edirne", "kuşadası": "Aydın", "küçükçekmece": "İstanbul", "lapseki": "Çanakkale",
    "maltepe": "İstanbul", "marmaris": "Muğla", "mazıdağı": "Mardin", "nusaybin": "Mardin", "osmancık": "Çorum",
    "polatlı": "Ankara", "safranbolu": "Karabük", "silivri": "İstanbul", "sincan": "Ankara", "siverek": "Şanlıurfa",
    "sultangazi": "İstanbul", "torbalı": "İzmir", "tuzla": "İstanbul", "zonguldak ereğli": "Zonguldak",
    "çine": "Aydın", "çiğli": "İzmir", "çorlu": "Tekirdağ", "ödemiş": "İzmir",
}
FOREIGN = {"kıbrıs", "girne", "lefkoşa", "gürcistan", "ukrayna"}


def turkish_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


_BY_KEY = {turkish_lower(p): p for p in PROVINCES}
_FOLD = str.maketrans("çğıöşüâî", "cgiosuai")


def fold(text: str) -> str:
    """Yazım hatası karşılaştırması için Türkçe harfleri sadeleştirir (ı/i, ğ/g ...)."""
    return turkish_lower(text).translate(_FOLD)


_CANDIDATES = {fold(k): v for k, v in {**_BY_KEY, **ALIASES, **DISTRICTS}.items()}


def normalize_province(label: str | None) -> str | None:
    """İl adı, ABROAD ya da None."""
    key = " ".join(turkish_lower(label or "").replace("^", "").split())
    if not key:
        return None
    if key in _BY_KEY:
        return _BY_KEY[key]
    if key in ALIASES:
        return ALIASES[key]
    if key in DISTRICTS:
        return DISTRICTS[key]
    if key in FOREIGN:
        return ABROAD
    match = difflib.get_close_matches(fold(key), list(_CANDIDATES), n=1, cutoff=FUZZY_CUTOFF)
    return _CANDIDATES[match[0]] if match else None
