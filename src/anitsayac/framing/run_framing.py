"""Haber başlığı ve spotunda çerçeve kodlaması (RQ3). Kaldığı yerden devam eder; ekrana yalnızca sayılar basılır.

Kullanım (mlx_lm.server çalışırken, tek model; iki model için scripts/run_framing.sh):
    uv run python -m anitsayac.framing.run_framing --model mlx-community/gemma-4-12B-it-4bit [--limit 40]
    uv run python -m anitsayac.framing.run_framing --agreement

Birim haberdir (tekil adres): birden çok vakaya bağlı haber bir kez kodlanır. Başlığı veya spotu eksik haberler
dışarıda kalır (karar 15.12.2026). Sıra adresin özetine göredir, yani `--limit` rastgele bir örneklem verir.
`llm_runs` kaydında task = 'framing' ve case_id sütununda haber kimliği (news_id) bulunur.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from anitsayac.config import load_settings
from anitsayac.extract.llm_client import ExtractionFailedError, LocalLLMClient
from anitsayac.framing.schema import FRAMING_FIELDS, PRESENT, broken_count, validate_framing
from anitsayac.sources.headlines import OUT_PATH as HEADLINES_PATH
from anitsayac.store.db import connect

TASK = "framing"
PROMPT_VERSION = "framing_v1"
MAX_TOKENS = 1000
MAX_FAILED_RUNS = 3
CORRECTION = (
    "Yanıtın eksik ya da istenen biçimde değil. Tek bir JSON nesnesi döndür; anahtarları tam olarak şunlar olsun: "
    + ", ".join(f.key for f in FRAMING_FIELDS)
    + '. Her anahtarın değeri {"value": "var" veya "yok", "evidence": ..., "confidence": ...} nesnesidir. '
    '"var" için kanıtı metinden birebir alıntıla; "yok" için evidence=null ver. Yalnızca JSON döndür.'
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS framing (
    news_id TEXT, model TEXT, prompt_version TEXT, field TEXT,
    value TEXT, evidence TEXT, confidence REAL, flags TEXT,
    PRIMARY KEY (news_id, model, prompt_version, field)
);
"""


def news_id_for(url: str) -> str:
    return "N" + hashlib.sha256(url.encode()).hexdigest()[:15]


def load_news(path: Path = HEADLINES_PATH) -> dict[str, str]:
    """news_id → modele verilen metin; yalnızca başlığı ve spotu olan haberler, news_id sırasıyla."""
    news = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["headline"] and r["lead"]:
                news[news_id_for(r["url"])] = f"Başlık: {r['headline']}\nSpot: {r['lead']}"
    return dict(sorted(news.items()))


def pending_news(con, news: dict[str, str], model: str) -> list[str]:
    """Henüz kodlanmamış haberler; sıcaklık 0'da hata yinelendiği için 3 kez başarısız olan atlanır."""
    ok, failed = set(), Counter()
    for news_id, success in con.execute(
        "SELECT case_id, ok FROM llm_runs WHERE task = ? AND model = ? AND prompt_version = ?",
        (TASK, model, PROMPT_VERSION),
    ):
        if success:
            ok.add(news_id)
        else:
            failed[news_id] += 1
    return [n for n in news if n not in ok and failed[n] < MAX_FAILED_RUNS]


def code_news(client: LocalLLMClient, text: str, temperature: float):
    """Bir haberi kodlar; biçim bozuksa bir kez düzeltme ister. (ham çıktı, doğrulanmış alanlar) döner."""
    options = {"fields": FRAMING_FIELDS, "temperature": temperature, "max_tokens": MAX_TOKENS}
    output = client.extract(text, PROMPT_VERSION, **options).output
    validated = validate_framing(output, text)
    if broken_count(validated):
        try:
            fixed = client.correct(text, PROMPT_VERSION, output, message=CORRECTION, **options).output
        except ExtractionFailedError:
            return output, validated
        fixed_validated = validate_framing(fixed, text)
        if broken_count(fixed_validated) < broken_count(validated):
            return fixed, fixed_validated
    return output, validated


def run_model(con, client: LocalLLMClient, news: dict[str, str], temperature: float, limit: int | None) -> int:
    todo = pending_news(con, news, client.model)[:limit]
    done = failed = 0
    t0 = time.monotonic()

    def log(news_id: str, started: str, output: dict, ok: int) -> None:
        con.execute(
            "INSERT INTO llm_runs (case_id, task, model, prompt_version, temperature, started_at, output_json, ok)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (news_id, TASK, client.model, PROMPT_VERSION, temperature, started,
             json.dumps(output, ensure_ascii=False), ok),
        )

    for i, news_id in enumerate(todo, 1):
        started = datetime.now().isoformat(timespec="seconds")
        try:
            output, validated = code_news(client, news[news_id], temperature)
        except ExtractionFailedError as e:
            failed += 1
            log(news_id, started, {"error": str(e)[:300]}, 0)
        else:
            done += 1
            log(news_id, started, output, 1)
            con.executemany(
                "INSERT OR REPLACE INTO framing VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(news_id, client.model, PROMPT_VERSION, v.key, v.value, v.evidence, v.confidence, ",".join(v.flags))
                 for v in validated.values()],
            )
        con.commit()
        if i % 20 == 0 or i == len(todo):
            print(f"{client.model.split('/')[-1]}: {i}/{len(todo)} haber, {failed} başarısız, "
                  f"{(time.monotonic() - t0) / i:.1f} sn/haber", flush=True)
    return done


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """İki kodlayıcı için kappa; beklenen uyum 1 ise (iki model de tek değer vermişse) tanımsız."""
    n = len(pairs)
    if not n:
        return None
    observed = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(ca[v] * cb[v] for v in ca) / n**2
    return None if expected == 1 else (observed - expected) / (1 - expected)


def print_agreement(con, models: list[str], version: str = PROMPT_VERSION) -> None:
    """Alan başına iki modelin "var" oranı ve uyumu; biri `bilinmiyor` olan haberler uyuma girmez."""
    a, b = models[:2]
    print(f"{'alan':18}{'n':>6}{'A var':>8}{'B var':>8}{'uyum':>8}{'kappa':>8}{'bilinmiyor A/B':>17}")
    for spec in FRAMING_FIELDS:
        rows = con.execute(
            """SELECT x.value, y.value FROM framing x JOIN framing y
               ON x.news_id = y.news_id AND x.field = y.field AND x.prompt_version = y.prompt_version
               WHERE x.model = ? AND y.model = ? AND x.prompt_version = ? AND x.field = ?""",
            (a, b, version, spec.key),
        ).fetchall()
        pairs = [(x, y) for x, y in rows if x in spec.values and y in spec.values]
        unknown = "/".join(str(sum(r[i] not in spec.values for r in rows)) for i in (0, 1))
        if not pairs:
            print(f"{spec.key:18}{0:>6}")
            continue
        share = [sum(p[i] == PRESENT for p in pairs) / len(pairs) for i in (0, 1)]
        kappa = cohen_kappa(pairs)
        agree = sum(x == y for x, y in pairs) / len(pairs)
        print(f"{spec.key:18}{len(pairs):>6}{share[0]:>8.1%}{share[1]:>8.1%}{agree:>8.1%}"
              f"{'-' if kappa is None else f'{kappa:.2f}':>8}{unknown:>17}")


def main() -> None:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--model")
    mode.add_argument("--agreement", action="store_true", help="iki modelin uyumunu yazdır")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    s = load_settings()
    con = connect()
    con.executescript(SCHEMA)
    if args.agreement:
        print_agreement(con, s.llm.extract_models)
        return
    client = LocalLLMClient(s.llm.base_url, args.model, local_only=s.local_only)
    n = run_model(con, client, load_news(), s.llm.temperature, args.limit)
    print(f"bitti: {n} haber", flush=True)


if __name__ == "__main__":
    main()
