#!/bin/zsh
# RQ5 sağlamlık: ili bilinmeyen vakalarda ili haber metninden çıkarır; iki model sırayla (Mac, MLX), sonunda özet.
# Kesilirse aynı komutla devam eder.
# Kullanim: nohup caffeinate -i scripts/run_province.sh [limit] > reports/logs/province_<tarih>.log 2>&1 &
cd ${0:A:h}/..
PY=.venv/bin/python
LIMIT=${1:-100000}
if curl -s -m 3 127.0.0.1:8080/v1/models >/dev/null; then echo "8080 portu dolu, durduruldu"; exit 1; fi
for m in "mlx-community/gemma-4-12B-it-4bit" "mlx-community/Qwen3.5-9B-4bit"; do
  $PY -m mlx_lm server --model $m --host 127.0.0.1 --port 8080 >/dev/null 2>&1 &
  srv=$!
  for i in {1..60}; do curl -s 127.0.0.1:8080/v1/models >/dev/null && break; sleep 5; done
  $PY -W ignore -m anitsayac.geo.run_province --model $m --limit $LIMIT
  kill $srv; wait $srv 2>/dev/null
done
$PY -W ignore -m anitsayac.geo.run_province --summary
echo "il çıkarımı bitti $(date)"
