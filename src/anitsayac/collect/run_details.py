"""Anıt Sayaç kayıtlarını çeker, ayrıştırır, SQLite'a yazar. Kaldığı yerden devam eder.

Kullanım:
    uv run python -m anitsayac.collect.run_details --from-index        # ana sayfadaki tüm kayıtlar
    uv run python -m anitsayac.collect.run_details --start 1 --end 200 # id aralığı (pilot)
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime

from anitsayac.collect.details_parser import parse_details
from anitsayac.collect.fetcher import GatedFetcher
from anitsayac.config import load_settings
from anitsayac.store.db import case_id_for, connect, connect_identity

CASE_FIELDS = (
    "age", "location", "date", "reason", "perpetrator",
    "protection_request", "method", "perpetrator_status",
)


def save_record(con, idcon, rec, raw_path: str) -> str:
    cid = case_id_for(rec.source_id)
    now = datetime.now().isoformat(timespec="seconds")
    values = [rec.fields.get(f) for f in CASE_FIELDS]
    con.execute(
        f"INSERT OR REPLACE INTO cases (case_id, source_id, {', '.join(CASE_FIELDS)}, raw_path, fetched_at) "
        f"VALUES (?, ?, {', '.join('?' * len(CASE_FIELDS))}, ?, ?)",
        [cid, rec.source_id, *values, raw_path, now],
    )
    con.executemany("INSERT OR IGNORE INTO sources (case_id, url) VALUES (?, ?)", [(cid, u) for u in rec.links])
    con.executemany("INSERT OR IGNORE INTO images (case_id, url) VALUES (?, ?)", [(cid, u) for u in rec.images])
    # İsim yalnızca ayrı kimlik DB'sine gider
    idcon.execute(
        "INSERT OR REPLACE INTO identity (case_id, full_name) VALUES (?, ?)", (cid, rec.fields.get("full_name"))
    )
    return cid


def index_ids(homepage_html: str) -> list[int]:
    """Ana sayfadaki `details.aspx?id=` bağlantılarından benzersiz id listesi (sıralı)."""
    return sorted({int(x) for x in re.findall(r"details\.aspx\?id=(\d+)", homepage_html)})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-index", action="store_true", help="id listesini ana sayfadan al")
    ap.add_argument("--start", type=int)
    ap.add_argument("--end", type=int)
    args = ap.parse_args()

    settings = load_settings()
    fetcher = GatedFetcher(settings)  # etik onay + şifreli disk yoksa burada durur
    con, idcon = connect(), connect_identity()
    done = {r[0] for r in con.execute("SELECT source_id FROM fetch_log WHERE status IN ('ok', 'empty')")}

    if args.from_index:
        ids = index_ids(fetcher.get(settings.scraper.base_url + "/").decode("utf-8", "replace"))
    else:
        ids = list(range(args.start, args.end + 1))
    print(f"toplam id: {len(ids)}, zaten tamam: {len(done & set(ids))}", flush=True)

    for sid in ids:
        if sid in done:
            continue
        url = f"{settings.scraper.base_url}/details.aspx?id={sid}"
        try:
            html = fetcher.get(url).decode("utf-8", "replace")
            rec = parse_details(html, sid)
            status = "ok" if rec.fields else "empty"
            if rec.fields:
                save_record(con, idcon, rec, str(fetcher._cache_path(url)))
        except Exception as e:  # noqa: BLE001 — hata loglanır, akış sürer
            status = f"error: {type(e).__name__}"
        con.execute(
            "INSERT OR REPLACE INTO fetch_log VALUES (?, ?, ?)",
            (sid, status, datetime.now().isoformat(timespec="seconds")),
        )
        con.commit()
        idcon.commit()
        print(sid, status, flush=True)


if __name__ == "__main__":
    main()
