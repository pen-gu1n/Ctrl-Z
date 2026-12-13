"""C++版エンジン（shogi_cengine）のテスト。実行ファイルが見つからなければスキップする。

Python版と同じ局面・同じ評価関数で、合法手の数と評価値が一致することを確かめる。
  cmake -S src/shogi_cengine -B src/shogi_cengine/build && cmake --build src/shogi_cengine/build -j
"""
import random
import subprocess
import threading
import time

import pytest

from shogi_engine.cengine import UsiEngine, find_cengine
from shogi_engine.core import Board, parse_usi
from shogi_engine.core.nnue import NNUEModel

ENGINE = find_cengine()
pytestmark = pytest.mark.skipif(not ENGINE, reason="shogi_cengine がビルドされていません")

MATSURI = "l6nl/5+P1gk/2np1S3/p1p4Pp/3P2Sp1/1PPb2P1P/P5GS1/R8/LN4bKL w GR5pnsg 1"


def run(cmds, timeout=120):
    p = subprocess.run([ENGINE], input="\n".join(cmds + ["quit"]) + "\n",
                       capture_output=True, text=True, timeout=timeout)
    return [ln for ln in p.stdout.splitlines() if not ln.startswith("info") and ln not in ("readyok", "usiok")]


def random_positions(n, seed):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        b = Board.from_sfen("startpos")
        for _ in range(rng.randint(0, 150)):
            ms = b.legal_moves()
            if not ms:
                break
            b.make(rng.choice(ms))
        out.append(b)
    return out


def test_perft_known_values():
    lines = run(["perft 1", "perft 2", "perft 3", "position sfen " + MATSURI, "perft 1", "perft 2"])
    assert lines == ["30", "900", "25470", "207", "28684"]


def test_legal_move_count_matches_python():
    boards = random_positions(60, seed=11)
    cmds = []
    for b in boards:
        cmds += ["position sfen " + b.to_sfen(), "perft 1"]
    got = [int(x) for x in run(cmds)]
    assert got == [len(b.legal_moves()) for b in boards]


def test_sfen_roundtrip():
    boards = random_positions(20, seed=12)
    cmds = []
    for b in boards:
        cmds += ["position sfen " + b.to_sfen(), "d"]
    got = run(cmds)
    for b, s in zip(boards, got):
        assert Board.from_sfen(s).hash == b.hash


def test_nnue_eval_matches_python(tmp_path):
    model = NNUEModel.random(64, seed=9)
    path = str(tmp_path / "w.npz")
    model.save(path)
    boards = random_positions(30, seed=13)
    cmds = ["setoption name WeightsPath value " + path, "isready"]
    for b in boards:
        cmds += ["position sfen " + b.to_sfen(), "eval"]
    got = [int(x) for x in run(cmds)]
    for b, v in zip(boards, got):
        assert abs(v - model.evaluate_board(b)) <= 2


def test_finds_mate_in_one_and_resigns_when_mated():
    e = UsiEngine(ENGINE)
    try:
        r = e.think("7nk/9/7G1/9/9/9/9/9/K8 b G 1", time_ms=2000)
        assert r.bestmove == "G*2b" and r.mate and r.score_cp > 0
        r = e.think("7nk/7G1/7G1/9/9/9/9/9/K8 w - 1", time_ms=500)
        assert r.bestmove == "resign"
    finally:
        e.close()


def test_bestmove_is_legal_in_random_positions():
    e = UsiEngine(ENGINE)
    try:
        for b in random_positions(10, seed=14):
            if not b.legal_moves():
                continue
            r = e.think(b.to_sfen(), time_ms=100)
            assert parse_usi(b, r.bestmove) is not None, (b.to_sfen(), r.bestmove)
    finally:
        e.close()


def test_uchifuzume_is_not_generated():
    # P*1b は打ち歩詰めなので合法手に入らない（Python版と同じ数になる）
    b = Board.from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b P 1")
    assert run(["position sfen " + b.to_sfen(), "perft 1"]) == [str(len(b.legal_moves()))]


def test_stop_returns_quickly():
    e = UsiEngine(ENGINE)
    try:
        out = {}
        th = threading.Thread(target=lambda: out.setdefault("r", e.think("startpos", time_ms=0, depth=100)))
        th.start()
        time.sleep(0.5)
        t0 = time.time()
        e.stop()
        th.join(10)
        assert not th.is_alive() and time.time() - t0 < 2.0
        assert out["r"].bestmove != "resign"
    finally:
        e.close()
