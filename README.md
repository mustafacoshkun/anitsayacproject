# anitsayacproject

Anıt Sayaç (anitsayac.com) kadın cinayeti kayıtlarının, kaynak gösterilen haber metinleri üzerinden yerel
büyük dil modelleriyle zenginleştirilmesi ve zamansal analizi.

Bu depoda yalnızca kod bulunur. Veri, haber metinleri, model çıktıları ve sonuçlar paylaşılmaz.

## Etik

Çalışma bir üniversite etik kurulu tarafından onaylanmıştır (kurul bilgisi kör hakemlik nedeniyle
gizlenmiştir). Kod bu onaya göre çalışır:

- `ethics_status: approved` olmadan ve ham veri dizini şifreli diskte değilse hiçbir canlı istek atılmaz.
- Öldürülen kadınların adları analiz veritabanına girmez; her kayıt bir vaka numarasıyla (`case_id`) izlenir.
- Tüm model çıkarımı yerel bilgisayarda yapılır; hiçbir veri bulut hizmetine gönderilmez.
- Testler yalnızca sentetik örneklerle çalışır.

## Hat

1. `collect/`: Anıt Sayaç kayıt sayfaları (robots.txt, istekler arası ≥3 sn, önbellek).
2. `sources/`: kaynak haberlerin metni (Trafilatura; erişilemeyenler için Wayback Machine).
3. `extract/` ve `prompts/`: sürümlü istemlerle (`extract_v1`–`extract_v3`) kanıt zorunlu bilgi çıkarımı. Her alan `{value, evidence, confidence}` döner; kanıt haber
   metninde birebir yoksa değer `bilinmiyor` olur. İki model bağımsız çalışır, anlaşmazlıklar inceleme
   kuyruğuna düşer.
4. `store/`: SQLite.

## Kurulum

```bash
uv sync --all-groups
cp config/settings.example.yaml config/settings.yaml   # iletişim adresi ve etik karar bilgisi doldurulur
uv run python -m pytest
```

## Kullanım

```bash
uv run python -m anitsayac.collect.run_details --from-index   # kayıtlar
uv run python -m anitsayac.sources.news --follow              # haber metinleri
scripts/night_extract.sh                                      # iki modelle çıkarım (MLX)
```
