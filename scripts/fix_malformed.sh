#!/bin/zsh
# Biçimi bozuk (malformed) çıktıları düzeltme isteğiyle yeniden işler (her vaka bir kez). Bitince analizleri yeniden koşar.
# Kullanim: nohup caffeinate -i scripts/fix_malformed.sh [limit] > reports/logs/fix_malformed_<tarih>.log 2>&1 &
cd ${0:A:h}/..
PY=.venv/bin/python
LIMIT=${1:-100000}
for m in "mlx-community/gemma-4-12B-it-4bit" "mlx-community/Qwen3.5-9B-4bit"; do
  $PY -m mlx_lm server --model $m --host 127.0.0.1 --port 8080 >/dev/null 2>&1 &
  srv=$!
  for i in {1..60}; do curl -s 127.0.0.1:8080/v1/models >/dev/null && break; sleep 5; done
  $PY -W ignore -m anitsayac.extract.run_extract --model $m --redo-malformed --limit $LIMIT
  kill $srv; wait $srv 2>/dev/null
done
$PY -W ignore -m anitsayac.extract.run_extract --reconcile
echo "düzeltme bitti $(date)"
