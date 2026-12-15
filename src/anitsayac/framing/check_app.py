"""Çerçeve kodlamasının erken gözle kontrolü: "var" denmiş küçük bir örneklem, tarayıcıda. Yalnızca bu Mac'ten açılır.

Sunucu 127.0.0.1'e bağlanır (ağdan erişilemez) ve dışarıdan hiçbir dosya yüklemez. Örneklem ve yanıtlar
`data/processed/review/framing_check.sqlite` içindedir (şifreli disk). Bu bir ön kontroldür; 500 haberlik
doğrulama setinin yerine geçmez ve raporlanmaz.

Kullanım:
    uv run python -m anitsayac.framing.check_app            # http://localhost:8766
    uv run python -m anitsayac.framing.check_app --summary  # alan başına doğru/yanlış sayıları
"""

from __future__ import annotations

import argparse
import html
import re
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from anitsayac.analysis.coding_app import CSS, REVIEW
from anitsayac.config import load_settings
from anitsayac.extract.prompts import load_system_prompt
from anitsayac.extract.validate import normalize_text
from anitsayac.framing.run_framing import PROMPT_VERSION, load_news
from anitsayac.framing.schema import FRAMING_FIELDS, PRESENT
from anitsayac.store.db import DB_PATH

PORT = 8766
CHECK_DB = REVIEW / "framing_check.sqlite"
# Tanımı en belirsiz alanlara daha çok yer verilir (toplam 30)
QUOTAS = {"ayrilik_talebi": 7, "tahrik": 5, "fail_perspektifi": 8, "kiskanclik": 3, "cinnet": 2, "namus": 1,
          "tartisma": 2, "sansasyonel_dil": 2}
CHOICES = {"dogru": "Doğru, bu çerçeve var", "yanlis": "Yanlış, bu çerçeve yok", "emin_degilim": "Emin değilim"}
LABELS = {f.key: f.label for f in FRAMING_FIELDS}


def open_check_db(path: Path = CHECK_DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS items (item INTEGER PRIMARY KEY, news_id TEXT, field TEXT, evidence TEXT,"
                " choice TEXT, note TEXT, updated_at TEXT, UNIQUE (news_id, field))")
    return con


def draw_sample(check: sqlite3.Connection, main_db: sqlite3.Connection, model: str) -> int:
    """Örneklemi ilk açılışta seçer; sonra sabit kalır. news_id adresin özeti olduğu için sıra rastgeledir."""
    if not check.execute("SELECT COUNT(*) FROM items").fetchone()[0]:
        for field, quota in QUOTAS.items():
            rows = main_db.execute(
                "SELECT news_id, field, evidence FROM framing WHERE model = ? AND prompt_version = ? AND field = ?"
                " AND value = ? ORDER BY news_id LIMIT ?", (model, PROMPT_VERSION, field, PRESENT, quota)).fetchall()
            check.executemany("INSERT INTO items (news_id, field, evidence) VALUES (?, ?, ?)", rows)
        check.commit()
    return check.execute("SELECT COUNT(*) FROM items").fetchone()[0]


def definitions(prompt: str) -> dict[str, str]:
    """Prompt'taki alan tanımları ("- anahtar: ..." satırı ve girintili var/yok örnekleri)."""
    return {m[1]: m[2].strip() for m in re.finditer(r"^- (\w+): (.*(?:\n  .*)*)", prompt, re.M)}


def highlight(text: str, evidence: str | None) -> str:
    text = normalize_text(text)
    ev = normalize_text(evidence or "")
    start = text.find(ev) if ev else -1
    if start < 0:
        return html.escape(text)
    end = start + len(ev)
    return f"{html.escape(text[:start])}<mark>{html.escape(text[start:end])}</mark>{html.escape(text[end:])}"


STYLE = CSS + """
.text{white-space:normal}.text h1{font-size:22px;line-height:1.35;margin:0 0 14px}.text p{font-size:17px}
mark{background:#ffe08a;padding:0 2px}.def{white-space:pre-line;font-size:13px;line-height:1.5;color:#555;
background:#f6f6f4;border-radius:6px;padding:8px 10px;margin:10px 0}
@media(max-width:800px){main{grid-template-columns:1fr}aside{position:static}}
"""
SCRIPT = """
document.addEventListener('keydown',e=>{
 if(document.activeElement.tagName==='TEXTAREA')return;
 const r=document.querySelectorAll('input[name=choice]')[Number(e.key)-1];
 if(r)r.checked=true;
 if(e.key==='Enter'){e.preventDefault();document.getElementById('next').click();}
});
"""


def page(rows: list[tuple], idx: int, news: dict[str, str], defs: dict[str, str]) -> str:
    item, news_id, field, evidence, choice, note = rows[idx]
    e = html.escape
    headline, _, lead = news.get(news_id, "Başlık: [bulunamadı]\nSpot: ").partition("\nSpot: ")
    done = sum(bool(r[4]) for r in rows)
    options = "".join(
        f'<label class="opt"><input type="radio" name="choice" value="{k}" {"checked" if k == choice else ""}>'
        f" <kbd>{n}</kbd>{e(v)}</label>" for n, (k, v) in enumerate(CHOICES.items(), 1))
    grid = "".join(f'<a href="/?i={k}" class="{"done" if r[4] else ""}{" cur" if k == idx else ""}">{k + 1}</a>'
                   for k, r in enumerate(rows))
    finished = "<p><b>Hepsi bitti, teşekkürler.</b> Sekmeyi kapatabilirsin.</p>" if done == len(rows) else ""
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Çerçeve kontrolü</title>
<style>{STYLE}</style></head><body>
<header><b>Çerçeve kontrolü</b><span>{idx + 1}/{len(rows)}</span>
<div class="bar"><i style="width:{100 * done / len(rows):.1f}%"></i></div><span>{done} tamamlandı</span></header>
<main><div class="text"><h4>Başlık</h4><h1>{highlight(headline.removeprefix("Başlık: "), evidence)}</h1>
<h4>Spot</h4><p>{highlight(lead, evidence)}</p></div>
<aside><form method="post" action="/?i={idx}"><input type="hidden" name="item" value="{item}">
<div class="field">Model şunu buldu<b>{e(LABELS[field])}</b></div>
<div class="def">{e(defs.get(field, ""))}</div>
<p><small>Modelin kanıtı (metinde sarı)</small><br>{e(evidence or "—")}</p>{options}
<p><small>Not (isteğe bağlı)</small><textarea name="note" rows="2">{e(note or "")}</textarea></p>
<div class="nav"><button name="go" value="prev" class="sec">← Önceki</button>
<button id="next" name="go" value="next">Kaydet ve ileri →</button></div>
<p><small>Kısayollar: 1–3 seçim, Enter kaydet ve ileri.</small></p>{finished}
</form><div class="grid">{grid}</div></aside></main><script>{SCRIPT}</script></body></html>"""


def make_handler(check_path: Path, news: dict[str, str], defs: dict[str, str], port: int):
    allowed_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: str = "", location: str | None = None) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline';"
                                                        " script-src 'unsafe-inline'; form-action 'self'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _refused(self) -> bool:
            """Başka bir sitenin bu sayfayı okuması veya form göndermesi engellenir."""
            origin = self.headers.get("Origin")
            bad_origin = origin is not None and origin != "null" and urlparse(origin).netloc not in allowed_hosts
            if self.headers.get("Host") in allowed_hosts and not bad_origin:
                return False
            self._reply(403, "Erişim yok")
            return True

        def _index(self, n: int) -> int | None:
            try:
                return min(max(int(parse_qs(urlparse(self.path).query)["i"][0]), 0), n - 1)
            except (KeyError, ValueError):
                return None

        def do_GET(self):  # noqa: N802
            if self._refused():
                return
            if urlparse(self.path).path != "/":
                return self._reply(404)
            with open_check_db(check_path) as con:
                rows = con.execute(
                    "SELECT item, news_id, field, evidence, choice, note FROM items ORDER BY item").fetchall()
            idx = self._index(len(rows))
            if idx is None:
                idx = next((k for k, r in enumerate(rows) if not r[4]), 0)
            self._reply(200, page(rows, idx, news, defs))

        def do_POST(self):  # noqa: N802
            if self._refused():
                return
            form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
            choice = form.get("choice", [""])[0]
            with open_check_db(check_path) as con:
                n = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
                if choice in CHOICES:
                    con.execute("UPDATE items SET choice = ?, note = ?, updated_at = ? WHERE item = ?",
                                (choice, form.get("note", [""])[0].strip(),
                                 datetime.now().isoformat(timespec="seconds"), form.get("item", [""])[0]))
            step = -1 if form.get("go") == ["prev"] else 1
            nxt = min(max((self._index(n) or 0) + step, 0), n - 1)
            self._reply(303, location=f"/?i={nxt}")

        def log_message(self, *args):  # erişim günlüğü yazılmaz
            pass

    return Handler


def summary(con: sqlite3.Connection) -> None:
    print(f"{'alan':18}{'toplam':>7}" + "".join(f"{c:>14}" for c in CHOICES) + f"{'boş':>6}")
    for field in QUOTAS:
        got = [r[0] for r in con.execute("SELECT choice FROM items WHERE field = ?", (field,))]
        print(f"{field:18}{len(got):>7}" + "".join(f"{got.count(c):>14}" for c in CHOICES) + f"{got.count(None):>6}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    check = open_check_db()
    if args.summary:
        summary(check)
        return
    main_db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=60)
    n = draw_sample(check, main_db, load_settings().llm.extract_models[0])
    if not n:
        raise SystemExit("Henüz kodlanmış haber yok.")
    handler = make_handler(CHECK_DB, load_news(), definitions(load_system_prompt(PROMPT_VERSION)), args.port)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    print(f"{n} madde: http://localhost:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
