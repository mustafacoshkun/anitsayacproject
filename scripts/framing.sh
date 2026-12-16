#!/bin/zsh
# RQ3 koşusunu yönetir: scripts/framing.sh start | stop | status
# Her haber bitince kaydedilir; stop en fazla o an işlenen haberi kaybettirir, start kaldığı yerden sürer.
cd ${0:A:h}/..
DB=data/anitsayac.db
runner() { LC_ALL=C pgrep -f '^/bin/zsh scripts/run_framing.sh' }
tree() { local c; for c in $(LC_ALL=C pgrep -P $1); do tree $c; done; echo $1 }
counts() {
  sqlite3 "file:$DB?mode=ro" "SELECT '  ' || model || ': ' || COUNT(DISTINCT case_id) || ' haber' FROM llm_runs
    WHERE task = 'framing' AND ok = 1 GROUP BY model"
}
case $1 in
  start)
    [[ -n $(runner) ]] && { echo "zaten çalışıyor"; exit 1; }
    [[ -f $DB ]] || { echo "şifreli disk bağlı değil: hdiutil attach anitsayac_data.sparsebundle"; exit 1; }
    log=reports/logs/framing_$(date +%Y%m%d_%H%M).log
    nohup caffeinate -i scripts/run_framing.sh > $log 2>&1 &!
    sleep 5
    [[ -n $(runner) ]] && echo "başladı, log: $log" || { echo "başlamadı:"; cat $log; exit 1; } ;;
  stop)
    root=($(runner))
    [[ -z $root ]] && { echo "çalışmıyor"; exit 0; }
    pids=($(for p in $root; do tree $p; done | sort -u))
    kill $root 2>/dev/null   # önce ana betik: sıradaki modele geçmesin
    kill $pids 2>/dev/null
    for i in {1..20}; do kill -0 $pids 2>/dev/null || break; sleep 1; done
    for p in $pids; do kill -0 $p 2>/dev/null && kill -9 $p; done
    echo "durduruldu"; counts ;;
  status)
    [[ -n $(runner) ]] && echo "çalışıyor" || echo "çalışmıyor"
    counts ;;
  *) echo "kullanım: scripts/framing.sh start | stop | status"; exit 1 ;;
esac
