"""Kaynak haberlerin indirilmesi ve metin ayıklama (Trafilatura). Canlı bağlantı çalışmazsa Wayback Machine.

Kullanım:
    uv run python -m anitsayac.sources.news            # bekleyen tüm bağlantılar
    uv run python -m anitsayac.sources.news --follow   # toplama sürdükçe yeni kayıtları da bekler

`sources.status`: pending | ok_live | ok_wayback | no_text | error: <Tür>
Metinler `data/interim/news_text/` altına yazılır (şifreli disk). Çıktıya yalnızca sayılar basılır.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlsplit

import trafilatura

from anitsayac.collect.fetcher import GatedFetcher
from anitsayac.config import PROJECT_ROOT, load_settings
from anitsayac.store.db import connect

TEXT_DIR = PROJECT_ROOT / "data" / "interim" / "news_text"
MIN_TEXT_CHARS = 200  # bundan kısa metin "haber" sayılmaz (menü, hata sayfası vb.)
WAYBACK_API = "https://archive.org/wayback/available?url="
WORKERS = 8  # farklı sitelere paralel; aynı siteye istekler fetcher'da sıraya girer (≥3 sn)


def normalize_url(url: str) -> str | None:
    url = url.strip()
    if not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if not urlsplit(url).scheme:
        return "http://" + url
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    return url


def extract_text(body: bytes) -> str | None:
    text = trafilatura.extract(body, include_comments=False, include_tables=False)
    if text and len(text.strip()) >= MIN_TEXT_CHARS:
        return text.strip()
    return None


def wayback_raw_url(api_json: bytes) -> str | None:
    """Wayback 'available' yanıtından ham (araç çubuğu olmayan, `id_`) anlık görüntü adresi."""
    try:
        snap = json.loads(api_json)["archived_snapshots"]["closest"]
    except (ValueError, KeyError, TypeError):
        return None
    if not snap.get("available") or not str(snap.get("status", "")).startswith("2"):
        return None
    ts = snap["timestamp"]
    original = snap["url"].split(f"/web/{ts}/", 1)[-1]
    return f"https://web.archive.org/web/{ts}id_/{original}"


def fetch_article(fetcher: GatedFetcher, url: str) -> tuple[str, str | None]:
    """(durum, metin) döner. Önce canlı, olmazsa Wayback."""
    live_error = None
    try:
        text = extract_text(fetcher.get(url))
        if text:
            return "ok_live", text
    except Exception as e:  # noqa: BLE001
        live_error = type(e).__name__
    try:
        snap = wayback_raw_url(fetcher.get(WAYBACK_API + quote(url, safe="")))
        if snap:
            text = extract_text(fetcher.get(snap))
            if text:
                return "ok_wayback", text
    except Exception as e:  # noqa: BLE001
        return f"error: {live_error or type(e).__name__}", None
    return (f"error: {live_error}" if live_error else "no_text"), None


def interleave_by_host(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Aynı siteye art arda gitmemek için bağlantıları alan adlarına göre sırayla dağıtır."""
    groups: dict[str, deque] = defaultdict(deque)
    for case_id, url in rows:
        groups[urlsplit(normalize_url(url) or url).netloc].append((case_id, url))
    out: list[tuple[str, str]] = []
    while groups:
        for host in list(groups):
            out.append(groups[host].popleft())
            if not groups[host]:
                del groups[host]
    return out


def text_path_for(case_id: str, url: str) -> Path:
    return TEXT_DIR / f"{case_id}__{hashlib.sha256(url.encode()).hexdigest()[:10]}.txt"


def collection_running() -> bool:
    return subprocess.run(["pgrep", "-f", "anitsayac.collect.run_details"], capture_output=True).returncode == 0


def run_pending(con, fetcher: GatedFetcher, retry_errors: bool) -> int:
    where = "status = 'pending'" + (" OR status LIKE 'error%'" if retry_errors else "")
    rows = interleave_by_host(con.execute(f"SELECT case_id, url FROM sources WHERE {where}").fetchall())
    counts: dict[str, int] = defaultdict(int)
    t0 = time.monotonic()
    def work(row: tuple[str, str]) -> tuple[str, str, str, str | None]:
        norm = normalize_url(row[1])
        status, text = fetch_article(fetcher, norm) if norm else ("error: BadURL", None)
        return row[0], row[1], status, text

    with ThreadPoolExecutor(WORKERS) as pool:
        for i, (case_id, url, status, text) in enumerate(pool.map(work, rows), 1):
            path = None
            if text:
                p = text_path_for(case_id, url)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
                path = str(p.relative_to(PROJECT_ROOT))
            con.execute("UPDATE sources SET status = ?, text_path = ? WHERE case_id = ? AND url = ?",
                        (status, path, case_id, url))
            con.commit()
            counts[status.split(":")[0]] += 1
            if i % 50 == 0 or i == len(rows):
                print(f"{i}/{len(rows)} {dict(counts)} {time.monotonic() - t0:.0f}s", flush=True)
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--follow", action="store_true", help="toplama sürdükçe yeni kayıtları bekle")
    ap.add_argument("--retry-errors", action="store_true")
    args = ap.parse_args()
    fetcher = GatedFetcher(load_settings(), timeout=20)  # etik onay + şifreli disk yoksa durur
    con = connect()
    first = True
    while True:
        n = run_pending(con, fetcher, args.retry_errors and first)
        first = False
        if not args.follow or (n == 0 and not collection_running()):
            break
        if n == 0:
            time.sleep(300)
    print("haber indirme bitti", flush=True)


if __name__ == "__main__":
    main()
