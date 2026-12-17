"""RQ6 elle kontrolü: iki modelin de "var" dediği kurumsal temas kararlarının doğruluğu (tek kodlayıcı, tarayıcı formu).

Makale tek yazarlı olduğundan tek kodlayıcı kodlar (RQ3 kararıyla aynı). Madde = (vaka, alan). Alan başına en fazla
PER_FIELD madde rastgele seçilir; daha az "var" varsa hepsi alınır. Sayfada modelin kararı ve kanıtı gösterilmez;
kodlayıcı yalnızca haber metnine göre karar verir. Sonuç: alan başına modelin "var" kararlarının doğruluk oranı.

- Maddeler ve yanıtlar `data/processed/review/rq6_check.sqlite` içinde (şifreli disk); liste bir kez kurulur.
- Sunucu yalnızca 127.0.0.1'i dinler; bağlantı kişiye özel anahtar içerir.

Kullanım:
    uv run python -m anitsayac.analysis.rq6_check            # http://localhost:8768/?t=...
    uv run python -m anitsayac.analysis.rq6_check --report   # alan başına doğruluk (yalnız toplu sayılar)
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
from anitsayac.analysis.protection_check import JS
from anitsayac.analysis.rq6 import FIELDS, PROMPT_VERSION
from anitsayac.store.db import DB_PATH

CHECK_DB = REVIEW / "rq6_check.sqlite"
PORT = 8768
SEED = 20261217
PER_FIELD = 40
CHOICES = {
    "var": "Var: haberde açıkça yazıyor",
    "yok": "Yok: haberde yazmıyor ya da başka bir şey yazıyor",
    "belirsiz": "Karar verilemiyor",
}
QUESTIONS = {
    "prior_complaint": "Kadın (ya da ailesi) öldürülmeden önce faili polise, jandarmaya veya savcılığa şikâyet "
                       "etmiş mi (şikâyet, suç duyurusu, ihbar)?",
    "protection_order": "Öldürülmeden önce kadın lehine, faile karşı koruma, uzaklaştırma ya da tedbir kararı "
                        "verilmiş mi? Yalnızca talep edilmesi yetmez. Süresi dolmuş karar da Var sayılır; nota "
                        "\"süresi dolmuş\" yazın.",
    "protection_order_violation": "Fail, kadın hakkındaki koruma/uzaklaştırma kararını çiğnemiş mi (karara rağmen "
                                  "yaklaşmış, eve gelmiş, iletişim kurmuş)?",
    "kades_use": "Kadın öldürülmeden önce ya da olay sırasında KADES uygulamasını kullanmış mı?",
    "prior_violence": "Öldürülmeden önce failin kadına yönelik tehdit, darp veya başka şiddet öyküsü var mı? "
                      "Cinayet anındaki şiddet sayılmaz.",
}
RULES = """Yalnızca haberde yazana göre karar verin; tahmin etmeyin. Başka bir kişiye (ör. çocuğa, başka bir
kadına) ait bilgi sayılmaz. Birden çok haber varsa herhangi birinde yazması yeterlidir."""


def open_db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=30)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (item INTEGER PRIMARY KEY, case_id TEXT, field TEXT, paths TEXT,
            UNIQUE (case_id, field));
        CREATE TABLE IF NOT EXISTS answers (item INTEGER PRIMARY KEY, choice TEXT, note TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    con.execute("INSERT OR IGNORE INTO meta VALUES ('token', ?)", (secrets.token_urlsafe(12),))
    con.commit()
    return con


def build_items(con: sqlite3.Connection, main_db: sqlite3.Connection) -> int:
    """Liste boşsa kurar; doluysa dokunmaz (yanıtlar maddelere bağlı kalsın)."""
    if n := con.execute("SELECT COUNT(*) FROM items").fetchone()[0]:
        return n
    rng = random.Random(SEED)
    rows = []
    for field in FIELDS:
        cases = [c for (c,) in main_db.execute(
            "SELECT case_id FROM extractions WHERE prompt_version = ? AND field = ? AND value = 'var'"
            " GROUP BY case_id HAVING COUNT(DISTINCT model) = 2 ORDER BY case_id", (PROMPT_VERSION, field))]
        rows += [(c, field) for c in (rng.sample(cases, PER_FIELD) if len(cases) > PER_FIELD else cases)]
    rng.shuffle(rows)
    for i, (case_id, field) in enumerate(rows, 1):
        paths = [p for (p,) in main_db.execute(
            "SELECT text_path FROM sources WHERE case_id = ? AND text_path IS NOT NULL ORDER BY url", (case_id,))]
        con.execute("INSERT INTO items VALUES (?, ?, ?, ?)", (i, case_id, field, "\n".join(paths)))
    con.commit()
    return len(rows)


def answers_of(con: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    return {i: (c, n) for i, c, n in con.execute("SELECT item, choice, note FROM answers")}


def page(con: sqlite3.Connection, token: str, items: list[tuple[int, str, str]], idx: int) -> str:
    e = html.escape
    item, field, paths = items[idx]
    answers = answers_of(con)
    choice, note = answers.get(item, ("", ""))
    done = len(answers)
    texts = "".join(f"<h4>Haber {k}</h4>{e(t)}" for k, t in enumerate(read_texts(paths.split("\n")), 1))
    opts = "".join(
        f'<label class="opt"><input type="radio" name="choice" value="{c}" required {"checked" if c == choice else ""}>'
        f" <kbd>{n}</kbd>{e(label)}</label>" for n, (c, label) in enumerate(CHOICES.items(), 1))
    grid = "".join(
        f'<a href="?t={token}&i={k}" class="{"done" if i in answers else ""}{" cur" if k == idx else ""}">{i}</a>'
        for k, (i, _, _) in enumerate(items))
    finished = "<p><b>Hepsi tamamlandı, teşekkürler.</b></p>" if done == len(items) else ""
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kurumsal temas kontrolü</title>
<style>{CSS} .rules{{font-size:13px;line-height:1.45}} .q{{font-size:15px;margin:8px 0}}</style></head><body>
<header><b>Kurumsal temas kontrolü</b><span>{idx + 1}/{len(items)}</span>
<div class="bar"><i style="width:{100 * done / len(items):.1f}%"></i></div><span>{done} tamamlandı</span></header>
<main><div class="text">{texts}</div><aside>
<div class="q"><b>{e(FIELDS[field])}</b><br>{e(QUESTIONS[field])}</div><div class="rules">{e(RULES)}</div>{finished}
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
                if not secrets.compare_digest(token, con.execute("SELECT value FROM meta WHERE key = 'token'")
                                              .fetchone()[0]):
                    return self._send("<h3>Erişim yok</h3>", 403)
                items = con.execute("SELECT item, field, paths FROM items ORDER BY item").fetchall()
                raw = q.get("i", [""])[0]
                if raw.isdecimal():
                    idx = min(int(raw), len(items) - 1)
                else:  # ilk boş madde
                    answered = answers_of(con)
                    idx = next((k for k, (i, _, _) in enumerate(items) if i not in answered), 0)
                if not post:
                    return self._send(page(con, token, items, idx))
                form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
                choice = form.get("choice", [""])[0]
                if choice not in CHOICES:
                    return self._send("<h3>Geçersiz seçim</h3>", 400)
                con.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)", (
                    items[idx][0], choice, form.get("note", [""])[0].strip(),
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


def report(con: sqlite3.Connection) -> str:
    items = con.execute("SELECT item, field FROM items").fetchall()
    answers = answers_of(con)
    lines = [f"kodlanan {len(answers)}/{len(items)}",
             f"{'alan':28}{'n':>4}{'var':>5}{'yok':>5}{'belirsiz':>9}{'doğruluk':>10}"]
    for field in FIELDS:
        got = [answers[i][0] for i, f in items if f == field and i in answers]
        n_items = sum(f == field for _, f in items)
        c = {k: got.count(k) for k in CHOICES}
        decided = c["var"] + c["yok"]
        acc = f"%{100 * c['var'] / decided:.1f}" if decided else "-"
        lines.append(f"{field:28}{n_items:>4}{c['var']:>5}{c['yok']:>5}{c['belirsiz']:>9}{acc:>10}"
                     + ("" if len(got) == n_items else "  (bitmedi)"))
    lines.append("doğruluk = var / (var + yok); belirsizler paydada değil")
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
    token = con.execute("SELECT value FROM meta WHERE key = 'token'").fetchone()[0]
    con.close()
    print(f"{n} madde. Bağlantı: http://localhost:{args.port}/?t={token}")
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(CHECK_DB)).serve_forever()


if __name__ == "__main__":
    main()
