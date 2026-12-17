"""Model kararlarına sonradan uygulanan sözcük kuralları (RQ3). LLM yeniden koşmaz; ham kararlar (framing_v1) değişmez.

Kural 1 (karar 16.12.2026): başlıkta veya spotta "katlet-/katled-" geçen haberde sansasyonel_dil = "var".
Sonuç `framing` tablosuna prompt_version = framing_v1_r1 olarak yazılır (tüm alanlar kopyalanır, kuralın değiştirdiği
satırların flags alanında `rule_katlet` bulunur). Yeniden çalıştırmak aynı sonucu verir.

Kullanım:
    uv run python -m anitsayac.framing.apply_rules
"""

from __future__ import annotations

import re

from anitsayac.config import load_settings
from anitsayac.framing import run_framing as rf
from anitsayac.framing.schema import PRESENT
from anitsayac.store.db import connect

RULE_VERSION = rf.PROMPT_VERSION + "_r1"
KATLET = re.compile(r"\bkatle[td]\w*")


def turkish_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def katlet_evidence(text: str) -> str | None:
    """Metinde katlet-/katled- ile başlayan ilk sözcük (küçük harfle), yoksa None."""
    m = KATLET.search(turkish_lower(text))
    return m.group(0) if m else None


def apply_rules(con, news: dict[str, str]) -> dict[tuple[str, str], int]:
    """framing_v1 → framing_v1_r1. Model başına (önceki değer → var) değişiklik sayılarını döner."""
    con.execute("DELETE FROM framing WHERE prompt_version = ?", (RULE_VERSION,))
    con.execute(
        "INSERT INTO framing SELECT news_id, model, ?, field, value, evidence, confidence, flags"
        " FROM framing WHERE prompt_version = ?",
        (RULE_VERSION, rf.PROMPT_VERSION),
    )
    changed: dict[tuple[str, str], int] = {}
    rows = con.execute(
        "SELECT news_id, model, value, flags FROM framing WHERE prompt_version = ? AND field = 'sansasyonel_dil'",
        (RULE_VERSION,),
    ).fetchall()
    for news_id, model, value, flags in rows:
        word = katlet_evidence(news.get(news_id, ""))
        if word is None or value == PRESENT:
            continue
        changed[(model, value)] = changed.get((model, value), 0) + 1
        con.execute(
            "UPDATE framing SET value = ?, evidence = ?, confidence = NULL, flags = ?"
            " WHERE news_id = ? AND model = ? AND prompt_version = ? AND field = 'sansasyonel_dil'",
            (PRESENT, word, ",".join(filter(None, [flags, "rule_katlet"])), news_id, model, RULE_VERSION),
        )
    con.commit()
    return changed


def main() -> None:
    s = load_settings()
    con = connect()
    news = rf.load_news()
    hits = sum(katlet_evidence(t) is not None for t in news.values())
    changed = apply_rules(con, news)
    print(f"katlet-/katled- geçen haber: {hits} / {len(news)}")
    for (model, before), n in sorted(changed.items()):
        print(f"  {model.split('/')[-1]}: {before} → var  {n}")
    print("\nKURALDAN ÖNCE (framing_v1)")
    rf.print_agreement(con, s.llm.extract_models)
    print(f"\nKURALDAN SONRA ({RULE_VERSION})")
    rf.print_agreement(con, s.llm.extract_models, RULE_VERSION)


if __name__ == "__main__":
    main()
