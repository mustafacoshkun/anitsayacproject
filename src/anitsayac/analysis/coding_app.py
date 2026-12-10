"""Kör kodlama için tarayıcı formu. Veri bu makineden çıkmaz; kodlayıcılar yerel ağdan bağlanır.

- Maddeler `data/processed/review/coding_sheet.csv` dosyasından, haber metinleri şifreli diskten okunur.
- Yanıtlar `data/processed/review/answers.sqlite` içine anında yazılır (kaldığı yerden devam).
- Her kodlayıcının (A, B) kendi gizli bağlantısı vardır; biri diğerinin yanıtlarını göremez.
- Anahtar dosyası (hangi değer kime ait) sayfada hiç kullanılmaz.

Kullanım:
    # Önerilen: yalnızca bu makinede dinler, kodlayıcılar SSH tüneliyle bağlanır
    uv run python -m anitsayac.analysis.coding_app
    # Doğrudan yerel ağ (şifresiz HTTP; yalnızca güvenilen ev/kurum ağında)
    uv run python -m anitsayac.analysis.coding_app --host 0.0.0.0
    # Kodlama bitince yanıtları Excel'e aktar (review_kappa bunları okur)
    uv run python -m anitsayac.analysis.coding_app --export
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import secrets
import socket
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from openpyxl import load_workbook

from anitsayac.analysis.review_sample import CHOICES, ERROR_SOURCES
from anitsayac.config import PROJECT_ROOT
from anitsayac.extract.schema import FIELDS_BY_KEY

REVIEW = PROJECT_ROOT / "data/processed/review"
CODERS = ("A", "B")
CHOICE_LABELS = {
    "X": "X doğru",
    "Y": "Y doğru",
    "ikisi_de_degil": "İkisi de yanlış (metin bilgiyi veriyor)",
    "metinde_yok": "Metinde yok / karar verilemiyor",
}
ERROR_LABELS = {
    "": "—",
    "anitsayac_kaydi": "Anıt Sayaç kaydı",
    "model": "Model",
    "haber_belirsiz": "Haber belirsiz",
    "diger": "Diğer",
}


def load_items() -> list[dict]:
    items = []
    with (REVIEW / "coding_sheet.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            items.append({
                "item": int(row["item"]),
                "case_id": row["case_id"],
                "field": FIELDS_BY_KEY[row["field"]].label,
                "X": row["X"],
                "Y": row["Y"],
                "paths": [p for p in row["news_text_paths"].split(" | ") if p],
            })
    return items


def read_texts(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        try:
            out.append((PROJECT_ROOT / p).read_text(encoding="utf-8").strip())
        except OSError:
            out.append(f"[okunamadı: {Path(p).name}]")
    return out


def db() -> sqlite3.Connection:
    con = sqlite3.connect(REVIEW / "answers.sqlite")
    con.execute(
        "CREATE TABLE IF NOT EXISTS answers (coder TEXT, item INTEGER, choice TEXT, error_source TEXT,"
        " note TEXT, updated_at TEXT, PRIMARY KEY (coder, item))"
    )
    return con


def tokens() -> dict[str, str]:
    """Kodlayıcı bağlantı anahtarları; yeniden başlatmada aynı kalsın diye şifreli diskte tutulur."""
    path = REVIEW / "coder_tokens.json"
    tok = json.loads(path.read_text()) if path.exists() else {}
    for c in (*CODERS, "U"):  # U: iki kodlayıcının birlikte yaptığı uzlaşma
        tok.setdefault(c, secrets.token_urlsafe(12))
    path.write_text(json.dumps(tok))
    return tok


def load_disagreements() -> set[int]:
    path = REVIEW / "disagreements.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as f:
        return {int(r["item"]) for r in csv.DictReader(f)}


def coder_box(item: int) -> str:
    """Uzlaşma sayfası için A ve B'nin kararları."""
    with db() as con:
        rows = {r[0]: r[1:] for r in con.execute(
            "SELECT coder, choice, error_source, note FROM answers WHERE item = ? AND coder IN ('A', 'B')", (item,))}
    out = []
    for c in CODERS:
        choice, err, note = rows.get(c, ("", "", ""))
        extra = " · ".join(x for x in (ERROR_LABELS.get(err or "", ""), note or "") if x and x != "—")
        out.append(f"<div><b>{c}:</b> {html.escape(CHOICE_LABELS.get(choice, '—'))}"
                   f"{'<br><small>' + html.escape(extra) + '</small>' if extra else ''}</div>")
    return '<div class="coders"><small>Kodlayıcı kararları</small>' + "".join(out) + "</div>"


CSS = """
body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f6f6f4;color:#1d1d1b}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ddd;padding:10px 20px;display:flex;
gap:16px;align-items:center;z-index:2}
header b{font-size:15px}.bar{flex:1;height:8px;background:#e6e6e2;border-radius:4px;overflow:hidden}
.bar i{display:block;height:100%;background:#2f6f4f}
main{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:20px;padding:20px;max-width:1400px;margin:auto}
.text{background:#fff;border:1px solid #ddd;border-radius:8px;padding:18px 22px;white-space:pre-wrap;
line-height:1.55;font-size:15px;max-height:calc(100vh - 120px);overflow:auto}
.text h4{margin:18px 0 6px;color:#666;font-size:12px;text-transform:uppercase;letter-spacing:.05em}
.text h4:first-child{margin-top:0}
aside{position:sticky;top:70px;align-self:start;background:#fff;border:1px solid #ddd;border-radius:8px;padding:18px}
.field{font-size:13px;color:#666}.field b{display:block;font-size:18px;color:#1d1d1b;margin-top:2px}
.cand{display:grid;grid-template-columns:28px 1fr;gap:6px 10px;margin:14px 0;font-size:16px}
.cand span{font-weight:700}
label.opt{display:block;padding:8px 10px;border:1px solid #ddd;border-radius:6px;margin:6px 0;cursor:pointer}
label.opt:has(input:checked){border-color:#2f6f4f;background:#eef5f0}
kbd{font-size:11px;border:1px solid #bbb;border-radius:3px;padding:0 4px;color:#666;margin-right:6px}
select,textarea{width:100%;box-sizing:border-box;font:inherit;padding:6px;margin-top:4px}
button{font:inherit;padding:9px 14px;border-radius:6px;border:1px solid #2f6f4f;background:#2f6f4f;color:#fff;
cursor:pointer}button.sec{background:#fff;color:#2f6f4f}
.nav{display:flex;gap:8px;margin-top:14px}.nav button{flex:1}
.grid{display:flex;flex-wrap:wrap;gap:3px;margin-top:14px}
.grid a{width:26px;height:20px;font-size:10px;text-align:center;line-height:20px;border-radius:3px;
background:#e6e6e2;color:#555;text-decoration:none}.grid a.done{background:#2f6f4f;color:#fff}
.grid a.cur{outline:2px solid #c47f00}
small{color:#777}
.coders{background:#fbf6ea;border:1px solid #e8d9b0;border-radius:6px;padding:8px 10px;margin:10px 0}
.coders div{margin-top:4px}
"""

JS = """
document.addEventListener('keydown',e=>{
 if(['TEXTAREA','SELECT'].includes(document.activeElement.tagName))return;
 const m={'1':'X','2':'Y','3':'ikisi_de_degil','4':'metinde_yok'}[e.key];
 if(m){document.querySelector('input[value="'+m+'"]').checked=true;}
 if(e.key==='Enter'){document.getElementById('f').requestSubmit();}
});
"""


GUIDE_HTML = """
<h2>Kör kodlama: ne yapacağız?</h2>
<p>Bu çalışmada kadın cinayetlerine ait kayıtlardaki bazı bilgilerin haber metinleriyle ne kadar uyuştuğunu
kontrol ediyoruz. Bu bilgiler maktulün yaşı, öldürülme nedeni, failin kadınla ilişkisi, korunma talebi, öldürülme
şekli ve failin durumu. Bu sayfada solda bir ya da birkaç haber metni, sağda ise hangi bilginin sorulduğunu
gösteren bir alan adı ve iki aday değer (X ve Y) göreceksiniz. Bu iki değer, aynı bilgi için iki farklı kaynaktan
geliyor. Hangisinin hangi kaynaktan geldiği bilerek gizlenmiştir; amaç kaynağı tahmin etmek değil, yalnızca
habere bakarak karar vermektir. Haberi okuyun ve şu dört seçenekten birini işaretleyin:</p>
<ul>
<li><b>X doğru:</b> Habere göre X doğru.</li>
<li><b>Y doğru:</b> Habere göre Y doğru.</li>
<li><b>İkisi de yanlış:</b> Haber bilgiyi açıkça veriyor ama iki değer de yanlış.</li>
<li><b>Metinde yok:</b> Haber bu bilgiyi vermiyor ya da karar vermeye yetmiyor.</li>
</ul>
<p>Kendi bilginize ya da tahmininize göre değil, yalnızca haberde yazanlara göre karar verin. Emin değilseniz
"Metinde yok"u seçin. Altta "Hata kaynağı" ve "Not" kutuları var; bunları doldurmak isteğe bağlıdır. Seçiminizi
yaptıktan sonra "Kaydet ve ileri" düğmesine basın ya da Enter tuşunu kullanın; 1–4 tuşlarıyla da seçenek
işaretleyebilirsiniz. Her yanıt anında kaydedilir. Ara verebilirsiniz; bağlantıyı yeniden açtığınızda kaldığınız
yerden devam edersiniz. Sağ alttaki numaralı kutucuklardan istediğiniz maddeye dönüp yanıtınızı
değiştirebilirsiniz.</p>
<p>Toplam 300 madde var ve her biri ortalama 1–2 dakika sürer. Kodlama boyunca birbirinizle maddeler hakkında
konuşmayın, çünkü iki kodlayıcının birbirinden bağımsız karar vermesi ölçümün temelidir. Anlaşamadığınız maddeleri
kodlama bittikten sonra birlikte konuşup karara bağlayacağız. Bağlantınız size özeldir; başkasıyla paylaşmayın.
Ekranda gördüğünüz haber metinlerini kopyalamayın ya da kaydetmeyin.</p>
"""


def guide_page(coder: str, token: str) -> str:
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Yönerge</title>
<style>{CSS} .guide{{max-width:760px;margin:30px auto;background:#fff;border:1px solid #ddd;border-radius:8px;
padding:24px 32px;line-height:1.6;font-size:16px}}</style></head><body>
<div class="guide"><p><small>Kodlayıcı {coder}</small></p>{GUIDE_HTML}
<p><a href="/?t={token}&i=-1"><button>Kodlamaya başla →</button></a></p></div></body></html>"""


def page(coder: str, token: str, items: list[dict], idx: int, answers: dict[int, tuple], extra: str = "") -> str:
    it = items[idx]
    ans = answers.get(it["item"], ("", "", ""))
    done = sum(1 for i in items if answers.get(i["item"], ("",))[0])
    e = html.escape
    texts = "".join(
        f"<h4>Haber {k}</h4>{e(t)}" for k, t in enumerate(read_texts(it["paths"]), 1)
    )
    opts = "".join(
        f'<label class="opt"><input type="radio" name="choice" value="{c}" {"checked" if ans[0] == c else ""}>'
        f" <kbd>{n}</kbd>{e(CHOICE_LABELS[c])}</label>"
        for n, c in enumerate(CHOICES, 1)
    )
    errs = "".join(
        f'<option value="{s}" {"selected" if ans[1] == s else ""}>{e(ERROR_LABELS[s])}</option>'
        for s in ERROR_SOURCES
    )
    grid = "".join(
        f'<a href="?t={token}&i={k}" class="{"done" if answers.get(i["item"], ("",))[0] else ""}'
        f'{" cur" if k == idx else ""}">{i["item"]}</a>'
        for k, i in enumerate(items)
    )
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kör kodlama {coder}</title>
<style>{CSS}</style></head><body>
<header><b>{"Uzlaşma" if coder == "U" else "Kodlayıcı " + coder}</b>
<span>Madde {it["item"]} · {idx + 1}/{len(items)}</span>
<div class="bar"><i style="width:{100 * done / len(items):.1f}%"></i></div><span>{done} tamamlandı</span>
<a href="?t={token}&g=1">Yönerge</a></header>
<main><div class="text">{texts}</div>
<aside><form id="f" method="post" action="?t={token}&i={idx}">
<div class="field">Alan<b>{e(it["field"])}</b></div>
<div class="cand"><span>X</span><div>{e(it["X"])}</div><span>Y</span><div>{e(it["Y"])}</div></div>
{extra}{opts}
<p><small>Hata kaynağı (isteğe bağlı)</small><select name="error_source">{errs}</select></p>
<p><small>Not (isteğe bağlı)</small><textarea name="note" rows="2">{e(ans[2] or "")}</textarea></p>
<div class="nav"><button type="submit" name="go" value="prev" class="sec">← Önceki</button>
<button type="submit" name="go" value="next">Kaydet ve ileri →</button></div>
<p><small>Kısayollar: 1–4 seçim, Enter kaydet ve ileri. Yanıt her kayıtta saklanır.</small></p>
</form><div class="grid">{grid}</div></aside></main><script>{JS}</script></body></html>"""


def make_handler(items_by_coder: dict[str, list[dict]], tok: dict[str, str]):
    by_token = {v: k for k, v in tok.items()}

    class Handler(BaseHTTPRequestHandler):
        def _ctx(self):
            q = parse_qs(urlparse(self.path).query)
            token = q.get("t", [""])[0]
            coder = by_token.get(token)
            items = items_by_coder.get(coder, [])
            if not items:
                return None, token, -1
            try:
                idx = min(max(int(q.get("i", ["-1"])[0]), -1), len(items) - 1)
            except ValueError:
                idx = -1
            return coder, token, idx

        def _answers(self, coder: str) -> dict[int, tuple]:
            with db() as con:
                return {r[0]: r[1:] for r in con.execute(
                    "SELECT item, choice, error_source, note FROM answers WHERE coder = ?", (coder,))}

        def _send(self, body: str, status: int = 200) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            coder, token, idx = self._ctx()
            if coder is None:
                return self._send("<h3>Erişim yok</h3>", 403)
            items = items_by_coder[coder]
            answers = self._answers(coder)
            q = parse_qs(urlparse(self.path).query)
            if coder != "U" and ("g" in q or (not answers and "i" not in q)):
                return self._send(guide_page(coder, token))
            if idx < 0:  # ilk boş maddeye git
                idx = next((k for k, i in enumerate(items) if not answers.get(i["item"], ("",))[0]), 0)
            extra = coder_box(items[idx]["item"]) if coder == "U" else ""
            self._send(page(coder, token, items, idx, answers, extra))

        def do_POST(self):  # noqa: N802
            coder, token, idx = self._ctx()
            if coder is None or idx < 0:
                return self._send("<h3>Erişim yok</h3>", 403)
            items = items_by_coder[coder]
            n = int(self.headers.get("Content-Length", 0))
            form = parse_qs(self.rfile.read(n).decode("utf-8"))
            choice = form.get("choice", [""])[0]
            err = form.get("error_source", [""])[0]
            note = form.get("note", [""])[0].strip()
            if choice in CHOICES and err in ERROR_SOURCES:
                with db() as con:
                    con.execute(
                        "INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?, ?)",
                        (coder, items[idx]["item"], choice, err, note, datetime.now().isoformat(timespec="seconds")),
                    )
            nxt = idx - 1 if form.get("go", ["next"])[0] == "prev" else idx + 1
            nxt = min(max(nxt, 0), len(items) - 1)
            self.send_response(303)
            self.send_header("Location", f"/?t={token}&i={nxt}")
            self.end_headers()

        def log_message(self, *args):  # erişim günlüğü yazılmaz
            pass

    return Handler


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # paket gönderilmez; yalnızca yerel arayüz seçilir
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def export() -> None:
    """Yanıtları kodlayıcı Excel dosyalarının Seçim/Hata kaynağı/Not sütunlarına yazar."""
    with db() as con:
        for coder in CODERS:
            ans = {r[0]: r[1:] for r in con.execute(
                "SELECT item, choice, error_source, note FROM answers WHERE coder = ?", (coder,))}
            path = REVIEW / f"coding_sheet_{coder}.xlsx"
            wb = load_workbook(path)
            ws = wb["Kodlama"]
            for row in ws.iter_rows(min_row=2):
                if row[0].value is not None and int(row[0].value) in ans:
                    choice, err, note = ans[int(row[0].value)]
                    row[6].value, row[7].value, row[8].value = choice, err or None, note or None
            wb.save(path)
            print(f"{coder}: {len(ans)} yanıt → {path.name}")
        adj = con.execute("SELECT item, choice FROM answers WHERE coder = 'U' ORDER BY item").fetchall()
        if adj:
            with (REVIEW / "adjudicated.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["item", "choice"])
                w.writerows(adj)
            print(f"uzlaşma: {len(adj)} madde → adjudicated.csv")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 = yerel ağdan doğrudan erişim")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--export", action="store_true", help="yanıtları Excel'e aktar ve çık")
    args = ap.parse_args()
    if args.export:
        export()
        return
    items = load_items()
    tok = tokens()
    dis = load_disagreements()
    items_by_coder = {"A": items, "B": items, "U": [i for i in items if i["item"] in dis]}
    host_shown = lan_ip() if args.host == "0.0.0.0" else "localhost"
    print(f"{len(items)} madde. Bağlantılar (kişiye özel, paylaşmayın):")
    for c in (*CODERS, "U"):
        if items_by_coder[c]:
            print(f"  {c} ({len(items_by_coder[c])} madde): http://{host_shown}:{args.port}/?t={tok[c]}")
    ThreadingHTTPServer((args.host, args.port), make_handler(items_by_coder, tok)).serve_forever()


if __name__ == "__main__":
    main()
