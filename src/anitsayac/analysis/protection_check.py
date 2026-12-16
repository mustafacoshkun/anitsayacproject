"""Korunma talebi değişikliklerinin tamamının elle kontrolü (iki bağımsız kodlayıcı, tarayıcı formu).

Anıt Sayaç'ta bilinmeyen/"yok" sayılıp iki modelin anlaşmasıyla doldurulan kayıtların hepsi kontrol edilir
(örneklem yok). Sayfada model değeri ve kanıtı gösterilmez. Kural (16.12.2026): şikâyet tek başına
korunma talebi sayılmaz.

- Maddeler ve yanıtlar `data/processed/review/protection_check.sqlite` içinde (şifreli disk); liste bir kez kurulur.
- A ve B bağlantıları kişiye özeldir. U (uzlaşma) yalnızca iki kodlayıcı da bitirince açılır.

Kullanım:
    uv run python -m anitsayac.analysis.protection_check            # yalnızca bu makinede dinler
    uv run python -m anitsayac.analysis.protection_check --report   # uyum ve kesinlik (yalnız toplu sayılar)
"""

from __future__ import annotations

import argparse
import html
import random
import secrets
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from anitsayac.analysis.coding_app import CSS, REVIEW, read_texts
from anitsayac.analysis.review_kappa import cohen_kappa
from anitsayac.store.db import DB_PATH

CHECK_DB = REVIEW / "protection_check.sqlite"
PORT = 8767
SEED = 20261216
CODERS = ("A", "B")
CHOICES = {
    "var": "Var: korunma talebi ya da koruma kararı yazıyor",
    "yok": "Yok: talep olmadığı açıkça yazıyor",
    "belirtilmemis": "Belirtilmemiş / karar verilemiyor",
}
RULES = """<b>Soru:</b> Habere göre öldürülen kadın için, öldürülmeden önce korunma talebi var mıydı?
<ul><li><b>Var:</b> koruma, uzaklaştırma ya da tedbir kararı istenmiş veya verilmiş; sığınma evi istenmiş;
polisten, jandarmadan ya da savcılıktan açıkça korunma istenmiş.</li>
<li><b>Şikâyet tek başına korunma talebi sayılmaz.</b> Yalnızca şikâyet, suç duyurusu, ifade ya da karakola
gitme yazıyorsa "Belirtilmemiş" seçin.</li>
<li><b>Yok:</b> haber talep olmadığını açıkça söylüyor.</li>
<li>Başka biri (ör. çocuğu ya da fail) için alınan karar sayılmaz.</li></ul>
Yalnızca haberde yazana göre, diğer kodlayıcıyla konuşmadan karar verin."""

JS = """
document.addEventListener('keydown',e=>{
 if(document.activeElement.tagName==='TEXTAREA')return;
 const o=document.querySelectorAll('input[name=choice]')[Number(e.key)-1];
 if(o)o.checked=true;
 if(e.key==='Enter'){e.preventDefault();document.getElementById('f').requestSubmit(document.getElementById('next'));}
});
"""


def open_db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=30)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (item INTEGER PRIMARY KEY, case_id TEXT UNIQUE, model_value TEXT, paths TEXT);
        CREATE TABLE IF NOT EXISTS answers (coder TEXT, item INTEGER, choice TEXT, note TEXT, updated_at TEXT,
            PRIMARY KEY (coder, item));
        CREATE TABLE IF NOT EXISTS tokens (coder TEXT PRIMARY KEY, token TEXT);
    """)
    for c in (*CODERS, "U"):
        con.execute("INSERT OR IGNORE INTO tokens VALUES (?, ?)", (c, secrets.token_urlsafe(12)))
    con.commit()
    return con


def build_items(con: sqlite3.Connection, main_db: sqlite3.Connection) -> int:
    """Liste boşsa kurar; doluysa dokunmaz (yanıtlar maddelere bağlı kalsın)."""
    if not (n := con.execute("SELECT COUNT(*) FROM items").fetchone()[0]):
        rows = main_db.execute(
            "SELECT case_id, enriched FROM enriched WHERE field = 'protection_request' AND source = 'models_agree'"
            " ORDER BY case_id").fetchall()
        random.Random(SEED).shuffle(rows)
        for i, (case_id, value) in enumerate(rows, 1):
            paths = [p for (p,) in main_db.execute(
                "SELECT text_path FROM sources WHERE case_id = ? AND text_path IS NOT NULL ORDER BY url", (case_id,))]
            con.execute("INSERT INTO items VALUES (?, ?, ?, ?)", (i, case_id, value, "\n".join(paths)))
        con.commit()
        n = len(rows)
    return n


def choices_of(con: sqlite3.Connection, coder: str) -> dict[int, tuple[str, str]]:
    return {i: (c, n) for i, c, n in con.execute("SELECT item, choice, note FROM answers WHERE coder = ?", (coder,))}


def items_for(con: sqlite3.Connection, coder: str) -> list[tuple[int, str]]:
    items = con.execute("SELECT item, paths FROM items ORDER BY item").fetchall()
    if coder != "U":
        return items
    a, b = (choices_of(con, c) for c in CODERS)
    if len(a) < len(items) or len(b) < len(items):
        return []
    return [it for it in items if a[it[0]][0] != b[it[0]][0]]


def page(con: sqlite3.Connection, coder: str, token: str, items: list[tuple[int, str]], idx: int) -> str:
    e = html.escape
    item, paths = items[idx]
    answers = choices_of(con, coder)
    choice, note = answers.get(item, ("", ""))
    done = sum(i in answers for i, _ in items)
    texts = "".join(f"<h4>Haber {k}</h4>{e(t)}" for k, t in enumerate(read_texts(paths.split("\n")), 1))
    opts = "".join(
        f'<label class="opt"><input type="radio" name="choice" value="{c}" required {"checked" if c == choice else ""}>'
        f" <kbd>{n}</kbd>{e(label)}</label>" for n, (c, label) in enumerate(CHOICES.items(), 1))
    box = ""
    if coder == "U":
        for c in CODERS:
            ch, nt = choices_of(con, c)[item]
            box += f"<div><b>{c}:</b> {e(CHOICES[ch])}{'<br><small>' + e(nt) + '</small>' if nt else ''}</div>"
        box = f'<div class="coders">{box}</div>'
    grid = "".join(
        f'<a href="?t={token}&i={k}" class="{"done" if i in answers else ""}{" cur" if k == idx else ""}">{i}</a>'
        for k, (i, _) in enumerate(items))
    finished = "<p><b>Hepsi tamamlandı, teşekkürler.</b></p>" if done == len(items) else ""
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Korunma talebi kontrolü</title>
<style>{CSS} .rules{{font-size:13px;line-height:1.45}} .rules ul{{padding-left:18px;margin:6px 0}}</style></head><body>
<header><b>{"Uzlaşma" if coder == "U" else "Kodlayıcı " + coder}</b><span>{idx + 1}/{len(items)}</span>
<div class="bar"><i style="width:{100 * done / len(items):.1f}%"></i></div><span>{done} tamamlandı</span></header>
<main><div class="text">{texts}</div><aside><div class="rules">{RULES}</div>{box}{finished}
<form id="f" method="post" action="?t={token}&i={idx}">{opts}
<p><small>Not (isteğe bağlı)</small><textarea name="note" rows="2">{e(note or "")}</textarea></p>
<div class="nav"><a href="?t={token}&i={max(idx - 1, 0)}"><button type="button" class="sec">← Önceki</button></a>
<button id="next" type="submit">Kaydet ve ileri →</button></div>
<p><small>Kısayollar: 1–3 seçim, Enter kaydet ve ileri.</small></p></form>
<div class="grid">{grid}</div></aside></main><script>{JS}</script></body></html>"""


def make_handler(path: Path):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str, status: int = 200) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self, post: bool) -> None:
            q = parse_qs(urlparse(self.path).query)
            token = q.get("t", [""])[0]
            con = open_db(path)
            try:
                row = con.execute("SELECT coder FROM tokens WHERE token = ?", (token,)).fetchone()
                if not row:
                    return self._send("<h3>Erişim yok</h3>", 403)
                coder = row[0]
                items = items_for(con, coder)
                if not items:
                    return self._send("<h3>Gösterilecek madde yok (uzlaşma, iki kodlayıcı da bitirince açılır).</h3>")
                raw = q.get("i", [""])[0]
                if raw.isdecimal():
                    idx = min(int(raw), len(items) - 1)
                else:  # ilk boş madde
                    answered = choices_of(con, coder)
                    idx = next((k for k, (i, _) in enumerate(items) if i not in answered), 0)
                if not post:
                    return self._send(page(con, coder, token, items, idx))
                form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                choice = form.get("choice", [""])[0]
                if choice not in CHOICES:
                    return self._send("<h3>Geçersiz seçim</h3>", 400)
                con.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?)", (
                    coder, items[idx][0], choice, form.get("note", [""])[0].strip(),
                    datetime.now().isoformat(timespec="seconds")))
                con.commit()
                self.send_response(303)
                self.send_header("Location", f"/?t={token}&i={min(idx + 1, len(items) - 1)}")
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


def final_values(con: sqlite3.Connection) -> dict[str, str]:
    """Uzlaşılmış kararlar (case_id → değer); kodlama ya da uzlaşma bitmediyse boş sözlük."""
    items = con.execute("SELECT item, case_id FROM items").fetchall()
    a, b, u = (choices_of(con, c) for c in (*CODERS, "U"))
    out = {}
    for i, case_id in items:
        if i not in a or i not in b:
            return {}
        value = a[i][0] if a[i][0] == b[i][0] else u.get(i, ("",))[0]
        if not value:
            return {}
        out[case_id] = value
    return out


def report(con: sqlite3.Connection) -> str:
    items = dict(con.execute("SELECT item, model_value FROM items"))
    a, b, u = (choices_of(con, c) for c in (*CODERS, "U"))
    lines = [f"A {len(a)}/{len(items)}, B {len(b)}/{len(items)}"]
    both = sorted(set(a) & set(b))
    if len(both) < len(items) or not items:
        return "\n".join([*lines, "Kodlama bitmedi; uyum ve kesinlik iki kodlayıcı da bitirince hesaplanır."])
    va, vb = [a[i][0] for i in both], [b[i][0] for i in both]
    agree = sum(x == y for x, y in zip(va, vb, strict=True))
    lines.append(f"yüzde uyum {100 * agree / len(both):.1f}; kappa {cohen_kappa(va, vb):.3f}")
    final = {i: a[i][0] if a[i][0] == b[i][0] else u.get(i, ("",))[0] for i in both}
    if pending := sum(not v for v in final.values()):
        return "\n".join([*lines, f"uzlaşma bekleyen: {pending}"])
    for value in ("var", "yok"):
        rows = [i for i in both if items[i] == value]
        if rows:
            ok = sum(final[i] == value for i in rows)
            lines.append(f"model '{value}': {ok}/{len(rows)} doğrulandı (%{100 * ok / len(rows):.1f})")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--report", action="store_true", help="toplu sonucu yaz ve çık")
    args = ap.parse_args()
    con = open_db(CHECK_DB)
    if args.report:
        print(report(con))
        return
    main_db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    n = build_items(con, main_db)
    main_db.close()
    print(f"{n} madde. Bağlantılar (kişiye özel):")
    for coder, token in con.execute("SELECT coder, token FROM tokens ORDER BY coder"):
        print(f"  {coder}: http://localhost:{args.port}/?t={token}")
    con.close()
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(CHECK_DB)).serve_forever()


if __name__ == "__main__":
    main()
