#!/usr/bin/env python3
"""2つのエンジン（評価関数）を対局させて強さを比べる（学習・改良の効果の確認用）。

  python3 match.py --a nnue.npz --b handcrafted --games 40 --time 1.0 --workers 4
  python3 match.py --a "usi:../shogi_cengine/build/shogi_cengine" --b handcrafted --games 100 --time 0.2

エンジンの指定方法
  handcrafted            このパッケージのPythonエンジン（手書きの評価関数）
  path/to/nnue.npz       このパッケージのPythonエンジン + NNUE評価関数
  usi:<コマンド>          USIエンジン（C++版エンジンや、別バージョンのPythonエンジンなど）
                         オプションは --a-opt / --b-opt NAME=VALUE で渡す

序盤の数手をランダムにした局面から、先後を入れ替えて2局ずつ指す。
"""
import argparse
import math
import multiprocessing as mp
import os
import random
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shogi_engine"))
from shogi_engine.core import Board, Engine, GameState, load_model, parse_usi, usi  # noqa: E402


class PyPlayer:
    def __init__(self, spec, _opts):
        self.e = Engine(None if spec == "handcrafted" else load_model(spec))

    def new_game(self):
        self.e.new_game()

    def think(self, g, sec, nodes=0):
        r = self.e.think(g.board, sec, seen=g.rep.keys())
        return r.move

    def close(self):
        pass


class UsiPlayer:
    def __init__(self, spec, opts):
        cmd = shlex.split(spec[4:])
        cmd[0] = os.path.expanduser(cmd[0])
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._send("usi")
        self._wait("usiok")
        for o in opts:
            k, _, v = o.partition("=")
            self._send("setoption name %s value %s" % (k, v))
        self._send("isready")
        self._wait("readyok")

    def _send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def _wait(self, tok):
        for line in self.p.stdout:
            if line.strip() == tok:
                return
        raise RuntimeError("USIエンジンが %s を返しませんでした" % tok)

    def new_game(self):
        self._send("usinewgame")

    def think(self, g, sec, nodes=0):
        ms = " ".join(usi(m) for m in g.moves)
        self._send("position startpos" + (" moves " + ms if ms else ""))
        self._send("go nodes %d" % nodes if nodes else "go movetime %d" % int(sec * 1000))
        for line in self.p.stdout:
            if line.startswith("bestmove"):
                mv = line.split()[1]
                if mv in ("resign", "win"):
                    return None
                return parse_usi(g.board, mv)
        raise RuntimeError("USIエンジンが bestmove を返しませんでした")

    def close(self):
        try:
            self._send("quit")
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def make_player(spec, opts):
    return UsiPlayer(spec, opts) if spec.startswith("usi:") else PyPlayer(spec, opts)


def play(args, seed):
    """戻り値: (Aから見た2局分の勝ち点, 勝ち, 負け, 引き分け)"""
    rng = random.Random(seed)
    g0 = GameState(Board.from_sfen("startpos"))
    for _ in range(rng.randint(args.random_min, args.random_max)):
        g0.play(rng.choice(g0.board.legal_moves()))
    opening = list(g0.moves)
    pa, pb = make_player(args.a, args.a_opt), make_player(args.b, args.b_opt)
    w = l = d = 0
    try:
        for a_side in (1, -1):
            players = {a_side: pa, -a_side: pb}
            pa.new_game()
            pb.new_game()
            g = GameState(Board.from_sfen("startpos"))
            for m in opening:
                g.play(m)
            winner = 0
            for _ in range(args.max_plies):
                b = g.board
                if g.repetitions() >= 4:
                    break
                if not b.legal_moves():
                    winner = -b.side
                    break
                m = players[b.side].think(g, args.time, args.nodes)
                if m is None:
                    winner = -b.side
                    break
                g.play(m)
            if winner == a_side:
                w += 1
            elif winner == 0:
                d += 1
            else:
                l += 1
    finally:
        pa.close()
        pb.close()
    return w + 0.5 * d, w, l, d


def main():
    ap = argparse.ArgumentParser(description="2つのエンジンの対局")
    ap.add_argument("--a", required=True, help="handcrafted / 評価関数(.npz) / usi:<コマンド>")
    ap.add_argument("--b", default="handcrafted", help="handcrafted / 評価関数(.npz) / usi:<コマンド>")
    ap.add_argument("--a-opt", action="append", default=[], metavar="NAME=VALUE", help="AがUSIのときのオプション")
    ap.add_argument("--b-opt", action="append", default=[], metavar="NAME=VALUE", help="BがUSIのときのオプション")
    ap.add_argument("--games", type=int, default=20, help="対局数（偶数。先後を入れ替えて2局ずつ）")
    ap.add_argument("--time", type=float, default=1.0, help="1手あたりの思考時間 [秒]")
    ap.add_argument("--nodes", type=int, default=0, help="思考時間の代わりに1手あたりの探索局面数で揃える（USIエンジンのみ）")
    ap.add_argument("--max-plies", type=int, default=300)
    ap.add_argument("--random-min", type=int, default=4)
    ap.add_argument("--random-max", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    pairs = max(1, args.games // 2)
    with mp.Pool(min(args.workers, pairs)) as pool:
        res = pool.starmap(play, [(args, args.seed + i) for i in range(pairs)])
    score, n = sum(r[0] for r in res), 2 * pairs
    w, l, d = (sum(r[i] for r in res) for i in (1, 2, 3))
    p = min(max(score / n, 1e-3), 1 - 1e-3)
    elo = -400 * math.log10(1 / p - 1)
    # 勝率の標準誤差からレート差の95%区間の目安を出す
    se = math.sqrt(max(p * (1 - p), 1e-6) / n)
    lo, hi = (min(max(x, 1e-3), 1 - 1e-3) for x in (p - 1.96 * se, p + 1.96 * se))
    print("A = %s / B = %s" % (args.a, args.b))
    print("Aの勝ち点 %.1f / %d局（%d勝 %d敗 %d分, 勝率 %.1f%%）  レート差の目安 %+.0f  (95%%: %+.0f 〜 %+.0f)" % (
        score, n, w, l, d, 100 * score / n, elo,
        -400 * math.log10(1 / lo - 1), -400 * math.log10(1 / hi - 1)))


if __name__ == "__main__":
    main()
