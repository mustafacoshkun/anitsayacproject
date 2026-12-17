"""Tahrik çerçevesinin elle kontrolü (RQ3; iki model uyumu düşük: kappa 0,22, Gemma %0,8, Qwen %5,5 "var").

En az bir modelin "var" dediği haberlerin hepsi (framing_v1_r1) tek kodlayıcıya gösterilir; hangi modelin ne dediği
ve kanıtı gösterilmez. Sonuç: her modelin "var" kararlarından kaçının doğru olduğu; yalnızca bir modelin "var"
dediği haberlerde hangisinin haklı olduğu. İki modelin de "yok" dediği haberler kontrol edilmez (kaçırılan
tahrikler 500 haberlik kör kodlamadan kestirilir).

Maddeler ve yanıtlar `data/processed/review/tahrik_check.sqlite` (şifreli disk). Sunucu yalnızca 127.0.0.1'i dinler.

Kullanım:
    uv run python -m anitsayac.framing.tahrik_check            # http://localhost:8770
    uv run python -m anitsayac.framing.tahrik_check --report
"""

from __future__ import annotations

import argparse
import html
import random
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from anitsayac.analysis.coding_app import REVIEW
from anitsayac.config import load_settings
from anitsayac.extract.prompts import load_system_prompt
from anitsayac.framing.apply_rules import RULE_VERSION
from anitsayac.framing.check_app import SCRIPT, STYLE, definitions
from anitsayac.framing.run_framing import PROMPT_VERSION, load_news
from anitsayac.framing.schema import PRESENT
from anitsayac.store.db import DB_PATH

CHECK_DB = REVIEW / "tahrik_check.sqlite"
PORT = 8770
SEED = 20261218
FIELD = "tahrik"
CHOICES = {
    "var": "Var: cinayet, kadının söz veya davranışıyla failin öfkelendiği ileri sürülerek açıklanıyor",
    "yok": "Yok",
    "belirsiz": "Karar verilemiyor",
}


def open_db(path: Path = CHECK_DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (item INTEGER PRIMARY KEY, news_id TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS answers (item INTEGER PRIMARY KEY, choice TEXT, note TEXT, updated_at TEXT);
    """)
    return con


def build_items(con: sqlite3.Connection, main_db: sqlite3.Connection) -> int:
    if not (n := con.execute("SELECT COUNT(*) FROM items").fetchone()[0]):
        ids = [nid for (nid,) in main_db.execute(
            "SELECT DISTINCT news_id FROM framing WHERE prompt_version = ? AND field = ? AND value = ?"
            " ORDER BY news_id", (RULE_VERSION, FIELD, PRESENT))]
        random.Random(SEED).shuffle(ids)
        con.executemany("INSERT INTO items VALUES (?, ?)", list(enumerate(ids, 1)))
        con.commit()
        n = len(ids)
    return n


def page(rows: list[tuple], idx: int, answers: dict[int, tuple[str, str]], news: dict[str, str],
         definition: str) -> str:
    e = html.escape
    item, news_id = rows[idx]
    choice, note = answers.get(item, ("", ""))
    headline, _, lead = news[news_id].partition("\nSpot: ")
    done = len(answers)
    options = "".join(
        f'<label class="opt"><input type="radio" name="choice" value="{k}" required {"checked" if k == choice else ""}>'
        f" <kbd>{n}</kbd>{e(v)}</label>" for n, (k, v) in enumerate(CHOICES.items(), 1))
    grid = "".join(
        f'<a href="/?i={k}" class="{"done" if i in answers else ""}{" cur" if k == idx else ""}">{k + 1}</a>'
        for k, (i, _) in enumerate(rows))
    finished = "<p><b>Hepsi bitti, teşekkürler.</b></p>" if done == len(rows) else ""
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Tahrik kontrolü</title>
<style>{STYLE}</style></head><body>
<header><b>Tahrik kontrolü</b><span>{idx + 1}/{len(rows)}</span>
<div class="bar"><i style="width:{100 * done / len(rows):.1f}%"></i></div><span>{done} tamamlandı</span></header>
<main><div class="text"><h4>Başlık</h4><h1>{e(headline.removeprefix("Başlık: "))}</h1>
<h4>Spot</h4><p>{e(lead)}</p></div>
<aside><form method="post" action="/?i={idx}">
<div class="field">Bu haberde <b>tahrik çerçevesi</b> var mı?</div><div class="def">{e(definition)}</div>{options}
<p><small>Not (isteğe bağlı)</small><textarea name="note" rows="2">{e(note or "")}</textarea></p>
<div class="nav"><a href="/?i={max(idx - 1, 0)}"><button type="button" class="sec">← Önceki</button></a>
<button id="next" type="submit">Kaydet ve ileri →</button></div>
<p><small>Kısayollar: 1–3 seçim, Enter kaydet ve ileri.</small></p>{finished}
</form><div class="grid">{grid}</div></aside></main><script>{SCRIPT}</script></body></html>"""


def make_handler(path: Path, news: dict[str, str], definition: str):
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
                rows = con.execute("SELECT item, news_id FROM items ORDER BY item").fetchall()
                answers = {i: (c, n) for i, c, n in con.execute("SELECT item, choice, note FROM answers")}
                raw = q.get("i", [""])[0]
                if raw.isdecimal():
                    idx = min(int(raw), len(rows) - 1)
                else:
                    idx = next((k for k, (i, _) in enumerate(rows) if i not in answers), 0)
                if not post:
                    return self._send(page(rows, idx, answers, news, definition))
                form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                choice = form.get("choice", [""])[0]
                if choice not in CHOICES:
                    return self._send("<h3>Bir seçenek işaretleyin (1–3), sonra Enter.</h3>"
                                      f'<p><a href="/?i={idx}">Geri dön</a></p>', 400)
                con.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)", (
                    rows[idx][0], choice, form.get("note", [""])[0].strip(),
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

        def log_message(self, *args):
            pass

    return Handler


def report(con: sqlite3.Connection, main_db: sqlite3.Connection, models: list[str]) -> str:
    human = dict(con.execute("SELECT i.news_id, a.choice FROM answers a JOIN items i USING (item)"))
    n = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    lines = [f"kodlanan {len(human)}/{n}"]
    says = {m: {nid for (nid,) in main_db.execute(
        "SELECT news_id FROM framing WHERE model = ? AND prompt_version = ? AND field = ? AND value = ?",
        (m, RULE_VERSION, FIELD, PRESENT))} for m in models}
    a, b = models[:2]
    groups = {
        f"yalnız {a.split('/')[-1]}": says[a] - says[b], f"yalnız {b.split('/')[-1]}": says[b] - says[a],
        "ikisi de": says[a] & says[b],
        **{f"tüm {m.split('/')[-1]} var": says[m] for m in models},
    }
    for name, ids in groups.items():
        got = [human[i] for i in ids if i in human]
        var, yok, bel = (got.count(k) for k in CHOICES)
        acc = f"%{100 * var / (var + yok):.1f}" if var + yok else "-"
        lines.append(f"{name:28} n {len(ids):>4}  kodlanan {len(got):>4}  var {var:>4}  yok {yok:>4}  "
                     f"belirsiz {bel:>3}  doğruluk {acc}")
    lines.append("doğruluk = var / (var + yok)")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    con = open_db()
    main_db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    n = build_items(con, main_db)
    if args.report:
        print(report(con, main_db, load_settings().llm.extract_models))
        return
    main_db.close()
    con.close()
    definition = definitions(load_system_prompt(PROMPT_VERSION))[FIELD]
    print(f"{n} haber: http://localhost:{args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(CHECK_DB, load_news(), definition)).serve_forever()


if __name__ == "__main__":
    main()
