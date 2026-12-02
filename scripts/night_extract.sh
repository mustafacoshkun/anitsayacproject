#!/bin/zsh
# Gece çıkarımı: haber metinleri geldikçe A ve B modelleri sırayla, 100'er vakalık partilerle (Mac, MLX).
# Haber indirme bitip bekleyen vaka kalmayınca durur. Log yalnızca sayı içerir.
cd ${0:A:h}/..
PY=.venv/bin/python
MODELS=("mlx-community/gemma-4-12B-it-4bit" "mlx-community/Qwen3.5-9B-4bit")
while true; do
  total=0
  for m in $MODELS; do
    $PY -m mlx_lm server --model $m --host 127.0.0.1 --port 8080 >/dev/null 2>&1 &
    srv=$!
    for i in {1..60}; do curl -s 127.0.0.1:8080/v1/models >/dev/null && break; sleep 5; done
    n=$($PY -W ignore -m anitsayac.extract.run_extract --model $m --limit 100 | tee /dev/stderr | awk '/^bitti:/{print $2}')
    kill $srv; wait $srv 2>/dev/null
    total=$((total + ${n:-0}))
  done
  $PY -W ignore -m anitsayac.extract.run_extract --reconcile
  echo "parti bitti $(date +%H:%M), işlenen: $total"
  if [[ $total -eq 0 ]]; then
    pgrep -f anitsayac.sources.news >/dev/null || break
    sleep 300
  fi
done
echo "gece çıkarımı bitti $(date)"
