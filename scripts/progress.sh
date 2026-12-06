#!/usr/bin/env bash
# Live % progress bars for the INAPROC crawl (read-only; parses crawler/status.py).
# Env: PY (python with the crawler deps), INAPROC_PROJECT (holding jev/full).
cd "$(cd "$(dirname "$0")/.." && pwd)/crawler" || exit 1
PY=${PY:-python3}
PROJECT=${INAPROC_PROJECT:-$HOME/handoffs/inaproc-realisasi}
while true; do
  out=$($PY status.py 2>/dev/null | grep -v "not planned")
  clear
  echo "INAPROC progress   $(date '+%Y-%m-%d %H:%M:%S WIB')"
  echo
  echo "$out" | awk -v W=30 '
    function bar(p,  n,s,i){n=int(p/100*W+0.5); s=""; for(i=0;i<W;i++) s=s (i<n?"█":"░"); return s}
    $NF !~ /%$/ {next}
    { v=$(NF-6); y=$(NF-5); saved=$(NF-2); tot=$(NF-1); sv=saved; st=tot; gsub(",","",saved); gsub(",","",tot);
      p=(tot>0)?saved*100/tot:0;
      printf "%-14s %s  %s %5.1f%%  %12s / %-12s\n", v, y, bar(p), p, sv, st;
      S[v]+=saved; T[v]+=tot; AS+=saved; AT+=tot }
    END{ print "";
      for(v in S){p=(T[v]>0)?S[v]*100/T[v]:0; printf "%-14s total %s %5.1f%%  %\047d / %\047d\n", v, bar(p), p, S[v], T[v]}
      p=(AT>0)?AS*100/AT:0; print ""; printf "ALL            %s %5.1f%%  %\047d / %\047d rows\n", bar(p), p, AS, AT }'
  echo
  echo "JEV (kategori + relevansi)"
  J=$PROJECT/jev/full
  L=$(ls -t $J/score_run*.log 2>/dev/null | head -1)
  if [ -n "$L" ]; then
    last=$(tail -1 "$L")
    if echo "$last" | grep -q "^done calls"; then
      n=$(echo "$last" | awk '{print $3}'); c=$(echo "$last" | grep -o '\$[0-9.]*'); d=$n; t=$n
    else
      d=$(echo "$last" | grep -o '^[0-9]*'); t=$(echo "$last" | grep -o '/[0-9]*' | tr -d /); c=$(echo "$last" | grep -o '\$[0-9.]*')
    fi
    awk -v d="${d:-0}" -v t="${t:-1}" -v c="$c" -v W=30 'BEGIN{p=d*100/t; n=int(p/100*W+0.5); s=""; for(i=0;i<W;i++) s=s (i<n?"█":"░");
      printf "scoring nama    %s %5.1f%%  %d / %d batch  biaya %s\n", s, p, d, t, c}'
  else
    echo "scoring nama    belum mulai"
  fi
  for f in names.csv:"daftar nama unik" name_scores.parquet:"skor per nama" packages_scored.parquet:"skor per paket" top_relevant.csv:"paket relevan" summary.md:"ringkasan"; do
    fn=${f%%:*}; lb=${f#*:}
    if [ -f "$J/$fn" ]; then printf "  ✓ %-18s %s\n" "$lb" "$(date -r $J/$fn '+%H:%M')"; else printf "  ○ %s\n" "$lb"; fi
  done
  sleep 15
done
