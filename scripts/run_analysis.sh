#!/bin/zsh
# Çıkarım bittikten sonra tüm analizleri sırayla koşar: RQ1, zenginleştirme, RQ2, kör kodlama örneklemi.
cd ${0:A:h}/..
PY=.venv/bin/python
$PY -W ignore -m anitsayac.analysis.reason_map
$PY -W ignore -m anitsayac.analysis.rq1
$PY -W ignore -m anitsayac.analysis.malformed
$PY -W ignore -m anitsayac.analysis.enrich
$PY -W ignore -m anitsayac.analysis.rq2
$PY -W ignore -m anitsayac.analysis.review_sample
