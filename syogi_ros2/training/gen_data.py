#!/usr/bin/env python3
"""教師データ（局面・評価値・勝敗）を作る。

教師エンジンに自己対局させ、途中の局面と「その局面を探索した評価値」と「対局の勝敗」を記録する。
出力はTSV（1行1局面）:  SFEN <TAB> 評価値(手番から見た点) <TAB> 勝敗(手番から見て 1/0.5/0) <TAB> 教師の最善手(USI)
（最善手の列は、学習時に「駒を取る手が最善の、落ち着いていない局面」を除くのに使う）

教師の選び方
  1) USIエンジン（推奨: やねうら王 + 学習済み評価関数）
       python3 gen_data.py --out data/yane.tsv --games 2000 --workers 8 --depth 8 \
           --engine ~/YaneuraOu/YaneuraOu-by-gcc --usi-option EvalDir=~/YaneuraOu/eval \
           --usi-option BookFile=no_book --usi-option Threads=1 --usi-option USI_Hash=256
  2) このパッケージの内蔵エンジン（追加のソフトなしで試せるが、教師としては弱い）
       python3 gen_data.py --out data/self.tsv --games 100 --workers 4 --depth 4

--workers の数だけ教師を並列に起動し、ファイル名に _w0, _w1 ... を付けて書き出す。
"""
import argparse
import multiprocessing as mp
import os
import random
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shogi_engine"))
from shogi_engine.core import Board, Engine, GameState, load_model, parse_usi, usi  # noqa: E402

MATE_CP = 30000
_SCORE = re.compile(r"\bscore (cp|mate) ([+-]?\d+|[+-])")


class UsiTeacher:
    def __init__(self, path, options, depth, nodes=0):
        path = os.path.abspath(os.path.expanduser(path))
        self.depth, self.nodes = depth, nodes
        self.p = subprocess.Popen([path], cwd=os.path.dirname(os.path.abspath(path)) or None,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._send("usi")
        self._wait("usiok")
        for opt in options:
            name, _, value = opt.partition("=")
            self._send("setoption name %s value %s" % (name, os.path.expanduser(value)))
        self._send("isready")
        self._wait("readyok")

    def _send(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def _wait(self, token):
        for line in self.p.stdout:
            if line.strip() == token:
                return
        raise RuntimeError("教師エンジンが %s を返さずに終了しました" % token)

    def new_game(self):
        self._send("usinewgame")

    def analyse(self, game_usi_moves):
        self._send("position startpos" + (" moves " + " ".join(game_usi_moves) if game_usi_moves else ""))
        self._send("go nodes %d" % self.nodes if self.nodes else "go depth %d" % self.depth)
        score = None
        for line in self.p.stdout:
            if line.startswith("info") and "score" in line:
                m = _SCORE.search(line)
                if m:
                    kind, v = m.groups()
                    if kind == "cp":
                        score = int(v)
                    else:
                        score = -MATE_CP if v.startswith("-") else MATE_CP
            elif line.startswith("bestmove"):
                return score, line.split()[1]
        raise RuntimeError("教師エンジンが bestmove を返さずに終了しました")

    def close(self):
        try:
            self._send("quit")
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


class InternalTeacher:
    def __init__(self, depth, weights=None):
        self.depth = depth
        self.engine = Engine(load_model(weights) if weights else None)
        self.game = None

    def new_game(self):
        self.engine.new_game()

    def analyse(self, game_usi_moves):
        g = GameState(Board.from_sfen("startpos"))
        for s in game_usi_moves:
            g.play(parse_usi(g.board, s))
        r = self.engine.think(g.board, time_limit=600.0, max_depth=self.depth, seen=g.rep.keys())
        if r.move is None:
            return -MATE_CP, "resign"
        score = r.score if r.score is not None else 0
        if abs(score) >= 90000:
            score = MATE_CP if score > 0 else -MATE_CP
        return score, usi(r.move)

    def close(self):
        pass


def play_game(teacher, args, rng):
    g = GameState(Board.from_sfen("startpos"))
    moves, records = [], []
    n_random = rng.randint(args.random_min, args.random_max)
    teacher.new_game()
    result = 0  # 先手から見た勝敗: 1 / -1 / 0
    for ply in range(args.max_plies):
        b = g.board
        legal = b.legal_moves()
        if not legal:
            result = -b.side
            break
        if g.repetitions() >= 4:
            break
        if ply < n_random:
            m = rng.choice(legal)
        else:
            score, best = teacher.analyse(moves)
            if best == "resign":
                result = -b.side
                break
            if best == "win":
                result = b.side
                break
            m = parse_usi(b, best, legal)
            if m is None:
                return []  # 解釈できない指し手が来たら、この対局は捨てる
            if score is not None and abs(score) >= args.adjudicate:
                result = b.side if score > 0 else -b.side
                break
            if score is not None and not b.in_check():
                records.append((b.to_sfen(ply + 1), score, b.side, best))
            if rng.random() < args.eps:
                m = rng.choice(legal)
        g.play(m)
        moves.append(usi(m))
    out = []
    for sfen, score, side, best in records:
        r = result * side
        out.append("%s\t%d\t%s\t%s" % (sfen, score, "1" if r > 0 else ("0" if r < 0 else "0.5"), best))
    return out


def worker(wid, args):
    rng = random.Random(args.seed * 1000 + wid)
    random.seed(args.seed * 1000 + wid + 7)
    if args.engine:
        teacher = UsiTeacher(args.engine, args.usi_option, args.depth, args.nodes)
    else:
        teacher = InternalTeacher(args.depth, args.teacher_weights)
    root, ext = os.path.splitext(args.out)
    path = "%s_w%d%s" % (root, wid, ext or ".tsv")
    n_games = args.games // args.workers + (1 if wid < args.games % args.workers else 0)
    total, t0 = 0, time.time()
    with open(path, "a", encoding="utf-8") as fh:
        for i in range(n_games):
            lines = play_game(teacher, args, rng)
            if lines:
                fh.write("\n".join(lines) + "\n")
                fh.flush()
            total += len(lines)
            print("[w%d] %d/%d局  累計%d局面  %.0f局面/分" % (
                wid, i + 1, n_games, total, total / max(time.time() - t0, 1e-9) * 60), flush=True)
    teacher.close()
    return total


def main():
    ap = argparse.ArgumentParser(description="NNUE学習用の教師データを作る")
    ap.add_argument("--out", required=True, help="出力ファイル（_w0 などが付く）")
    ap.add_argument("--games", type=int, default=100, help="対局数（全ワーカー合計）")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--engine", help="教師にするUSIエンジンの実行ファイル（省略時は内蔵エンジン）")
    ap.add_argument("--usi-option", action="append", default=[], metavar="NAME=VALUE",
                    help="教師エンジンに渡すUSIオプション（複数指定可）")
    ap.add_argument("--depth", type=int, default=8, help="教師の探索深さ（内蔵エンジンなら3〜5程度）")
    ap.add_argument("--nodes", type=int, default=0, help="深さの代わりに探索局面数で指定（USI教師のみ）")
    ap.add_argument("--teacher-weights", help="内蔵エンジンを教師にするとき使う評価関数ファイル（npz）")
    ap.add_argument("--random-min", type=int, default=6, help="序盤にランダムに指す手数の最小")
    ap.add_argument("--random-max", type=int, default=20, help="序盤にランダムに指す手数の最大")
    ap.add_argument("--eps", type=float, default=0.03, help="対局の途中でランダムな手を指す確率")
    ap.add_argument("--adjudicate", type=int, default=3000, help="評価値がこれを超えたら勝敗を確定させる")
    ap.add_argument("--max-plies", type=int, default=320)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if args.workers <= 1:
        total = worker(0, args)
    else:
        with mp.Pool(args.workers) as pool:
            total = sum(pool.starmap(worker, [(i, args) for i in range(args.workers)]))
    print("完了: %d局面" % total)


if __name__ == "__main__":
    main()
