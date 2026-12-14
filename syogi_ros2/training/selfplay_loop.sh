#!/usr/bin/env bash
# 自己対局ループ: 教師データ生成 → 学習 → 強さ比較 を世代ごとに繰り返す。
#
#   training/selfplay_loop.sh 4 8          # 第4世代〜第8世代を作る
#
# - 教師は「それまでで一番強い評価関数」（nets/best.txt に記録）
# - 学習データは直近3世代分（data/gen{g-2..g}）
# - 一番強い評価関数と200局指して、勝率が50%を超えたら入れ替える
# 結果は nets/loop.log に追記する。環境変数で調整できる:
#   GAMES(30000) NODES(30000) WORKERS(19) EPOCHS(25) WINDOW(3) MATCH_GAMES(200) MATCH_TIME(0.2)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
PY=${PY:-$ROOT/.venv/bin/python}
E=$ROOT/shogi_cengine/build/shogi_cengine
GAMES=${GAMES:-30000} NODES=${NODES:-30000} WORKERS=${WORKERS:-19} EPOCHS=${EPOCHS:-25}
WINDOW=${WINDOW:-3} MATCH_GAMES=${MATCH_GAMES:-200} MATCH_TIME=${MATCH_TIME:-0.2}
FIRST=${1:?最初の世代}; LAST=${2:?最後の世代}
LOG=$ROOT/nets/loop.log
log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }

[ -f nets/best.txt ] || echo "nets/gen$((FIRST - 1)).npz" > nets/best.txt

for ((g = FIRST; g <= LAST; g++)); do
  best=$(cat nets/best.txt)
  log "第${g}世代: 教師 $best でデータ生成を始めます"
  mkdir -p "data/gen$g"
  "$PY" training/gen_data.py --out "data/gen$g/g.tsv" --games "$GAMES" --workers "$WORKERS" \
    --engine "$E" --usi-option "WeightsPath=$ROOT/$best" --nodes "$NODES" --seed "$((g + 1))" \
    > "data/gen$g.log" 2>&1
  log "第${g}世代: $(tail -1 "data/gen$g.log")"

  files=()
  for ((k = g - WINDOW + 1; k <= g; k++)); do
    [ -d "data/gen$k" ] && files+=("data/gen$k/*.tsv")
  done
  log "第${g}世代: 学習 (${files[*]})"
  "$PY" training/train.py "${files[@]}" --out "nets/gen$g.npz" --cache "data/cache_gen$g.npz" \
    --epochs "$EPOCHS" --device cpu > "nets/gen${g}_train.log" 2>&1
  rm -f "data/cache_gen$((g - 1)).npz"   # 前の世代のキャッシュは使わないので消す
  log "第${g}世代: $(grep epoch "nets/gen${g}_train.log" | tail -1)"

  res=$("$PY" training/match.py --a "usi:$E" --a-opt "WeightsPath=$ROOT/nets/gen$g.npz" \
    --b "usi:$E" --b-opt "WeightsPath=$ROOT/$best" --games "$MATCH_GAMES" --time "$MATCH_TIME" \
    --workers "$WORKERS" --seed "$((1000 * g))" 2>&1 | tail -1)
  log "第${g}世代 vs $best: $res"
  score=$(echo "$res" | sed -E 's/.*勝ち点 ([0-9.]+) \/ ([0-9]+)局.*/\1 \2/')
  if awk -v s="${score% *}" -v n="${score#* }" 'BEGIN { exit !(s > n / 2) }'; then
    echo "nets/gen$g.npz" > nets/best.txt
    log "第${g}世代: 強くなったので教師を入れ替えます"
  else
    log "第${g}世代: 強くならなかったので、教師は $best のままにします"
  fi
done
log "完了: 一番強い評価関数は $(cat nets/best.txt)"
