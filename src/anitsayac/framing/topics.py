"""RQ3 tamamlayıcı analiz: başlık + spot üzerinde BERTopic konu modellemesi.

Birim çerçeve analiziyle aynıdır (başlığı ve spotu olan 5.250 haber). Gömme modeli çok dilli bir
sentence-transformers modelidir ve yerelde çalışır; hiçbir metin dışarı gönderilmez (model yalnızca bir kez indirilir).
UMAP tohumu sabittir. Türkçe durak sözcükleri, site kalıp sözcükleri ve sayılar konu sözcüklerinden çıkarılır.
Kişi adları çıktıya girmesin diye özel adlar da çıkarılır: metinlerde küçük harfle değil çoğunlukla büyük harfle
başlayarak geçen sözcükler (yer adları da bu yolla düşer). Kimlik tablosu kullanılmaz.
HDBSCAN'in aykırı (-1) bıraktığı haberler gömme benzerliğiyle en yakın konuya atanır (reduce_outliers); aykırı
oranı öncesi ve sonrası yazılır.

Çıktılar:
  - reports/rq3/topics_info_<tarih>.csv: konu, haber sayısı, en belirleyici 10 sözcük (haber metni yok)
  - reports/rq3/topics_by_year_<tarih>.csv: yıl × konu payı (haberin bağlı olduğu en erken vaka tarihi)
  - reports/rq3/topics_frames_<tarih>.csv: konu × çerçeve; iki modelin de "var" dediği haber payı (framing_v1_r1)
  - data/processed/topics/: haber başına konu ve konu başına örnek başlıklar (isim içerebilir; yalnız şifreli disk)

Kullanım:
    uv run python -m anitsayac.framing.topics
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd
from bertopic import BERTopic
from hdbscan import HDBSCAN
from sentence_transformers import SentenceTransformer
from sklearn.feature_extraction.text import CountVectorizer
from umap import UMAP

from anitsayac.framing.apply_rules import RULE_VERSION, turkish_lower
from anitsayac.framing.run_framing import load_news, news_id_for
from anitsayac.framing.schema import FRAMING_FIELDS, PRESENT
from anitsayac.store.db import DB_PATH

EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MIN_TOPIC_SIZE = 30
SEED = 20261218
OUT = Path("reports/rq3")
PRIVATE_OUT = Path("data/processed/topics")
STOPWORDS = sorted(set("""
acaba ama ancak artık aslında az bana bazı belki ben beni benim beri bile bir birçok biri birkaç birşey biz bize bizi
bizim böyle böylece bu buna bunda bundan bunlar bunları bunların bunu bunun burada çok çünkü da daha dahi de defa diye
diğer dolayı edildi edilen eden ederek etti etmek gibi göre hala hangi hatta hem henüz hep hepsi her herkes hiç için ile
ilgili ise işte itibaren kadar karşın kendi kendine kez ki kim kimse mi mı mu mü nasıl ne neden nerede nereye niçin niye
o olan olarak oldu olduğu olduğunu olmak olması olup olur on ona ondan onlar onları onların onu onun öyle önce sanki
sonra sonucu şey şu şuna şunda şundan şunu tarafından tüm üzere var ve veya ya yani yapılan yaptı yine yok yüzden
dakika haber haberi haberler haberleri gündem google
""".split()))
PROPER_RATIO = 0.5


def proper_nouns(texts: list[str]) -> set[str]:
    """Çoğunlukla büyük harfle başlayan sözcükler (tümü büyük harfli yazımlar sayılmaz); küçük harfle döner."""
    upper: dict[str, int] = {}
    lower: dict[str, int] = {}
    for text in texts:
        for tok in re.findall(r"[^\W\d_]{3,}", text):
            if tok.isupper():
                continue
            key = turkish_lower(tok)
            bucket = upper if tok[0].isupper() else lower
            bucket[key] = bucket.get(key, 0) + 1
    return {k for k, u in upper.items() if u / (u + lower.get(k, 0)) > PROPER_RATIO}


def news_dates(con: sqlite3.Connection) -> dict[str, pd.Timestamp]:
    """news_id → bağlı vakaların en erken tarihi."""
    rows = con.execute("SELECT s.url, c.date FROM sources s JOIN cases c USING (case_id)").fetchall()
    df = pd.DataFrame(rows, columns=["url", "date"])
    df["news_id"] = df["url"].map(news_id_for)
    df["date"] = pd.to_datetime(df["date"], format="%d/%m/%Y", errors="coerce")
    return df.groupby("news_id")["date"].min().to_dict()


def frame_flags(con: sqlite3.Connection) -> pd.DataFrame:
    """news_id × çerçeve: iki model de "var" ise 1."""
    rows = con.execute(
        "SELECT news_id, field, SUM(value = ?) = 2 FROM framing WHERE prompt_version = ? GROUP BY news_id, field",
        (PRESENT, RULE_VERSION)).fetchall()
    return pd.DataFrame(rows, columns=["news_id", "field", "both"]).pivot(
        index="news_id", columns="field", values="both").astype(float)


def main() -> None:
    stamp = date.today().strftime("%Y%m%d")
    news = load_news()
    ids = list(news)
    raw = [t.replace("Başlık: ", "").replace("\nSpot: ", " ") for t in news.values()]
    docs = [turkish_lower(t) for t in raw]
    stop = sorted(set(STOPWORDS) | proper_nouns(raw))
    vectorizer = CountVectorizer(stop_words=stop, token_pattern=r"(?u)\b[^\W\d_]{3,}\b", min_df=5)

    embedder = SentenceTransformer(EMBEDDING_MODEL)
    embeddings = embedder.encode(docs, batch_size=64, show_progress_bar=False)
    model = BERTopic(
        embedding_model=embedder,
        umap_model=UMAP(n_neighbors=15, n_components=5, min_dist=0.0, metric="cosine", random_state=SEED),
        hdbscan_model=HDBSCAN(min_cluster_size=MIN_TOPIC_SIZE, metric="euclidean", prediction_data=True),
        vectorizer_model=vectorizer,
        min_topic_size=MIN_TOPIC_SIZE,
    )
    topics, _ = model.fit_transform(docs, embeddings)
    outlier_before = sum(t == -1 for t in topics) / len(topics)
    topics = model.reduce_outliers(docs, topics, strategy="embeddings", embeddings=embeddings)
    model.update_topics(docs, topics=topics, vectorizer_model=vectorizer)

    info = model.get_topic_info()
    info["words"] = [", ".join(w for w, _ in (model.get_topic(t) or [])[:10]) for t in info["Topic"]]
    info = info[["Topic", "Count", "words"]].rename(columns={"Topic": "topic", "Count": "n"})
    info["share"] = info["n"] / len(docs)

    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as con:
        dates = news_dates(con)
        frames = frame_flags(con)
    df = pd.DataFrame({"news_id": ids, "topic": topics})
    df["year"] = df["news_id"].map(dates).dt.year
    by_year = pd.crosstab(df["year"], df["topic"], normalize="index")
    fields = [f.key for f in FRAMING_FIELDS]
    by_frame = df.join(frames, on="news_id").groupby("topic")[fields].mean()

    OUT.mkdir(parents=True, exist_ok=True)
    info.to_csv(OUT / f"topics_info_{stamp}.csv", index=False)
    by_year.to_csv(OUT / f"topics_by_year_{stamp}.csv")
    by_frame.to_csv(OUT / f"topics_frames_{stamp}.csv")
    PRIVATE_OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(PRIVATE_OUT / f"news_topics_{stamp}.csv", index=False)
    rep = model.get_representative_docs()
    pd.DataFrame([(t, d) for t, ds in rep.items() for d in ds], columns=["topic", "doc"]).to_csv(
        PRIVATE_OUT / f"representative_docs_{stamp}.csv", index=False)

    pd.set_option("display.width", 220, "display.max_colwidth", 120)
    print(f"haber {len(docs)}; konu {info['topic'].ge(0).sum()}; aykırı (-1) {outlier_before:.1%} → "
          f"{(df['topic'] == -1).mean():.1%}; çıkarılan özel ad {len(stop) - len(STOPWORDS)}")
    print(info.round(3).to_string(index=False))
    print("\nkonu × çerçeve (iki model de var, pay)")
    print(by_frame.round(2).to_string())


if __name__ == "__main__":
    main()
