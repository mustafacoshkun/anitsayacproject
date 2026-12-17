"""RQ3 doğrulama seti: 500 haber başlığı/spotunun kör kodlaması (tek kodlayıcı, tarayıcı formu).

Karar (17.12.2026): 500 haber, yalnızca makalenin yazarı kodlar (tek yazarlı; etik formu kodlamayı araştırma ekibiyle
sınırlar). Örneklem 5.250 haberden basit rastgele seçilir (sabit tohum); doğruluk ve kappa böylece tüm haberlere
genellenir. Seyrek çerçevelerde (ör. namus, tahrik) "var" sayısı az olur: tahrik için ayrıca `tahrik_check`.
Sayfada model kararı ve kanıtı gösterilmez. Her haberde sekiz alanın hepsi kodlanır: işaretli = var, boş = yok.
Yönerge prompt tanımlarıdır (framing_v1) + katletti kuralı (16.12.2026).

Kodlayıcı içi tutarlılık: 500'den rastgele RECODE_N haber, birinci tur bitip en az RECODE_DAYS gün geçtikten sonra
farklı sırayla yeniden kodlanır (`--round 2`). İkinci tur bu süre dolmadan açılmaz.

Maddeler ve yanıtlar `data/processed/review/rq3_blind.sqlite` (şifreli disk). Sunucu yalnızca 127.0.0.1'i dinler.

Kullanım:
    uv run python -m anitsayac.framing.blind_coding              # 1. tur, http://localhost:8769
    uv run python -m anitsayac.framing.blind_coding --round 2    # yeniden kodlama (≥ 14 gün sonra)
    uv run python -m anitsayac.framing.blind_coding --report     # doğruluk, kappa (yalnız toplu sayılar)
"""

from __future__ import annotations

import argparse
import html
import random
import sqlite3
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from anitsayac.analysis.coding_app import REVIEW
from anitsayac.analysis.review_kappa import cohen_kappa
from anitsayac.config import load_settings
from anitsayac.extract.prompts import load_system_prompt
from anitsayac.framing.apply_rules import RULE_VERSION
from anitsayac.framing.check_app import STYLE, definitions
from anitsayac.framing.run_framing import PROMPT_VERSION, load_news
from anitsayac.framing.schema import FRAMING_FIELDS, PRESENT
from anitsayac.store.db import DB_PATH

CHECK_DB = REVIEW / "rq3_blind.sqlite"
PORT = 8769
SEED = 20261218
SAMPLE_N = 500
RECODE_N = 50
RECODE_DAYS = 14
KATLET_RULE = ('Kural: başlıkta veya spotta "katletti", "katledildi" gibi katlet-/katled- ile başlayan bir sözcük '
               "varsa sansasyonel dil = var.")
GENERAL = """Her haber için başlığı ve spotu okuyun. Metinde bulunan her çerçeveyi işaretleyin; bulunmayanları boş
bırakın (boş = yok). Bir haberde birden çok çerçeve olabilir, hiçbiri olmayabilir. Yalnızca başlık ve spotta yazana göre
karar verin; olay hakkında bildiklerinizi katmayın. Çerçeve failin, yakınların ya da muhabirin ağzından olabilir."""

SCRIPT = """
document.addEventListener('keydown',e=>{
 if(document.activeElement.tagName==='TEXTAREA')return;
 const b=document.querySelectorAll('input[type=checkbox]')[Number(e.key)-1];
 if(b)b.checked=!b.checked;
 if(e.key==='Enter'){e.preventDefault();document.getElementById('next').click();}
});
"""


def open_db(path: Path = CHECK_DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (round INTEGER, item INTEGER, news_id TEXT,
            PRIMARY KEY (round, item), UNIQUE (round, news_id));
        CREATE TABLE IF NOT EXISTS answers (round INTEGER, item INTEGER, present TEXT, note TEXT, updated_at TEXT,
            PRIMARY KEY (round, item));
    """)
    return con


def build_items(con: sqlite3.Connection, news_ids: list[str]) -> int:
    """İki turun listesini bir kez kurar; sonra dokunmaz."""
    if not con.execute("SELECT COUNT(*) FROM items").fetchone()[0]:
        rng = random.Random(SEED)
        sample = rng.sample(sorted(news_ids), SAMPLE_N)
        recode = rng.sample(sample, RECODE_N)
        con.executemany("INSERT INTO items VALUES (1, ?, ?)", list(enumerate(sample, 1)))
        con.executemany("INSERT INTO items VALUES (2, ?, ?)", list(enumerate(recode, 1)))
        con.commit()
    return con.execute("SELECT COUNT(*) FROM items WHERE round = 1").fetchone()[0]


def round2_opens(con: sqlite3.Connection) -> datetime | None:
    """İkinci turun açılacağı an; birinci tur bitmediyse None."""
    n1 = con.execute("SELECT COUNT(*) FROM items WHERE round = 1").fetchone()[0]
    done, last = con.execute("SELECT COUNT(*), MAX(updated_at) FROM answers WHERE round = 1").fetchone()
    if done < n1:
        return None
    return datetime.fromisoformat(last) + timedelta(days=RECODE_DAYS)


def page(rows: list[tuple], idx: int, answers: dict[int, tuple[str, str]], news: dict[str, str],
         defs: dict[str, str], rnd: int) -> str:
    e = html.escape
    item, news_id = rows[idx]
    present, note = answers.get(item, (None, ""))
    checked = set((present or "").split(",")) - {""}
    headline, _, lead = news[news_id].partition("\nSpot: ")
    done = len(answers)
    boxes = "".join(
        f'<label class="opt" title="{e(defs.get(f.key, ""))}"><input type="checkbox" name="present" value="{f.key}"'
        f' {"checked" if f.key in checked else ""}> <kbd>{n}</kbd>{e(f.label)}</label>'
        for n, f in enumerate(FRAMING_FIELDS, 1))
    guide = "".join(
        f"<p><b>{e(f.label)}</b>: {e(defs.get(f.key, ''))}"
        + (f"<br><i>{e(KATLET_RULE)}</i>" if f.key == "sansasyonel_dil" else "") + "</p>"
        for f in FRAMING_FIELDS)
    grid = "".join(
        f'<a href="/?i={k}" class="{"done" if i in answers else ""}{" cur" if k == idx else ""}">{k + 1}</a>'
        for k, (i, _) in enumerate(rows))
    finished = "<p><b>Bu tur bitti, teşekkürler.</b></p>" if done == len(rows) else ""
    title = "Kör kodlama" + (" — yeniden kodlama (2. tur)" if rnd == 2 else "")
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>{STYLE} .guide p{{font-size:12.5px;line-height:1.45;margin:4px 0}}
.guide{{max-height:38vh;overflow:auto;border-top:1px solid #ddd;margin-top:10px;padding-top:6px}}</style></head><body>
<header><b>{title}</b><span>{idx + 1}/{len(rows)}</span>
<div class="bar"><i style="width:{100 * done / len(rows):.1f}%"></i></div><span>{done} tamamlandı</span></header>
<main><div class="text"><h4>Başlık</h4><h1>{e(headline.removeprefix("Başlık: "))}</h1>
<h4>Spot</h4><p>{e(lead)}</p></div>
<aside><form method="post" action="/?i={idx}"><p><small>{e(GENERAL)}</small></p>{boxes}
<p><small>Not (isteğe bağlı)</small><textarea name="note" rows="2">{e(note or "")}</textarea></p>
<div class="nav"><a href="/?i={max(idx - 1, 0)}"><button type="button" class="sec">← Önceki</button></a>
<button id="next" type="submit">Kaydet ve ileri →</button></div>
<p><small>Kısayollar: 1–8 işaretle/kaldır, Enter kaydet ve ileri. Hiçbiri yoksa doğrudan Enter.</small></p>
{finished}</form><div class="guide"><b>Yönerge</b>{guide}</div><div class="grid">{grid}</div></aside></main>
<script>{SCRIPT}</script></body></html>"""


def make_handler(path: Path, news: dict[str, str], defs: dict[str, str], rnd: int):
    valid = {f.key for f in FRAMING_FIELDS}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str, status: int = 200) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self, post: bool) -> None:
            q = parse_qs(urlparse(self.path).query)
            con = open_db(path)
            try:
                rows = con.execute("SELECT item, news_id FROM items WHERE round = ? ORDER BY item", (rnd,)).fetchall()
                answers = {i: (p, n) for i, p, n in con.execute(
                    "SELECT item, present, note FROM answers WHERE round = ?", (rnd,))}
                raw = q.get("i", [""])[0]
                if raw.isdecimal():
                    idx = min(int(raw), len(rows) - 1)
                else:  # ilk boş madde
                    idx = next((k for k, (i, _) in enumerate(rows) if i not in answers), 0)
                if not post:
                    return self._send(page(rows, idx, answers, news, defs, rnd))
                form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"),
                                keep_blank_values=True)
                present = [p for p in form.get("present", []) if p in valid]
                con.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?)", (
                    rnd, rows[idx][0], ",".join(sorted(present)), form.get("note", [""])[0].strip(),
                    datetime.now().isoformat(timespec="seconds")))
                con.commit()
                self.send_response(303)
                self.send_header("Location", f"/?i={min(idx + 1, len(rows) - 1)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
            finally:
                con.close()

        def do_GET(self):  # noqa: N802
            self._handle(post=False)

        def do_POST(self):  # noqa: N802
            self._handle(post=True)

        def log_message(self, *args):  # erişim günlüğü yazılmaz
            pass

    return Handler


def coded(con: sqlite3.Connection, rnd: int) -> dict[str, set[str]]:
    """news_id → kodlayıcının "var" dediği alanlar (yalnızca kaydedilmiş maddeler)."""
    return {nid: set(p.split(",")) - {""} for nid, p in con.execute(
        "SELECT i.news_id, a.present FROM answers a JOIN items i USING (round, item) WHERE a.round = ?", (rnd,))}


def report(con: sqlite3.Connection, main_db: sqlite3.Connection, models: list[str]) -> str:
    first = coded(con, 1)
    n1 = con.execute("SELECT COUNT(*) FROM items WHERE round = 1").fetchone()[0]
    lines = [f"1. tur: {len(first)}/{n1}"]
    if len(first) < n1:
        return "\n".join([*lines, "Birinci tur bitmedi; sonuçlar tur bitince hesaplanır."])
    model_values = {}
    for m in models:
        rows = main_db.execute(
            "SELECT news_id, field, value FROM framing WHERE model = ? AND prompt_version = ?", (m, RULE_VERSION))
        model_values[m] = {(nid, f): v == PRESENT for nid, f, v in rows}
    header = f"{'alan':18}{'kodlayıcı var':>14}" + "".join(
        f"{m.split('/')[-1][:10] + ' doğru':>18}{'kappa':>7}" for m in models)
    lines.append(header)
    for f in FRAMING_FIELDS:
        human = [f.key in first[nid] for nid in first]
        line = f"{f.label[:17]:18}{sum(human):>14}"
        for m in models:
            pred = [model_values[m].get((nid, f.key), False) for nid in first]
            acc = sum(h == p for h, p in zip(human, pred, strict=True)) / len(human)
            k = cohen_kappa(human, pred)
            line += f"{acc:>18.1%}{k if k is not None else float('nan'):>7.2f}"
        lines.append(line)
    second = coded(con, 2)
    if second:
        lines.append(f"\n2. tur (kodlayıcı içi): {len(second)}/{RECODE_N}")
        if len(second) == RECODE_N:
            for f in FRAMING_FIELDS:
                a = [f.key in first[nid] for nid in second]
                b = [f.key in second[nid] for nid in second]
                agree = sum(x == y for x, y in zip(a, b, strict=True)) / len(a)
                k = cohen_kappa(a, b)
                lines.append(f"{f.label[:17]:18}uyum {agree:.1%}  kappa "
                             + (f"{k:.2f}" if k is not None else "-"))
    lines.append("model değerleri: " + RULE_VERSION + " (katletti kuralı uygulanmış); bilinmiyor = yok sayıldı")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--round", type=int, choices=(1, 2), default=1)
    ap.add_argument("--report", action="store_true", help="toplu sonucu yaz ve çık")
    args = ap.parse_args()
    con = open_db()
    news = load_news()
    n = build_items(con, list(news))
    if args.report:
        main_db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        print(report(con, main_db, load_settings().llm.extract_models))
        return
    if args.round == 2:
        opens = round2_opens(con)
        if opens is None or datetime.now() < opens:
            con.close()
            raise SystemExit("2. tur henüz açılmaz: " + ("1. tur bitmedi." if opens is None
                                                         else f"{opens:%d.%m.%Y %H:%M} sonrasında açılır."))
    con.close()
    defs = definitions(load_system_prompt(PROMPT_VERSION))
    print(f"{n} haber ({args.round}. tur): http://localhost:{args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(CHECK_DB, news, defs, args.round)).serve_forever()


if __name__ == "__main__":
    main()
