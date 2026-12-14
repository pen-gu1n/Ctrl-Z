"""エンジン本体（ROS非依存）のテスト。 python3 -m pytest test で実行できる。"""
import random

import pytest

from shogi_engine.core import Board, Engine, GameState, position_from, parse_usi, usi, MATE_THRESHOLD
from shogi_engine.core.notation import parse_move, sq_of
from shogi_engine.core.nnue import NNUEModel


def perft(b, d):
    if d == 0:
        return 1
    n = 0
    for m in b.legal_moves():
        b.make(m)
        n += perft(b, d - 1)
        b.unmake(m)
    return n


def test_perft_startpos():
    b = Board.from_sfen("startpos")
    assert [perft(b, d) for d in (1, 2, 3)] == [30, 900, 25470]


def test_sfen_roundtrip_and_hash_in_random_games():
    rng = random.Random(0)
    for _ in range(10):
        b = Board.from_sfen("startpos")
        for _ in range(120):
            ms = b.legal_moves()
            if not ms:
                break
            b.make(rng.choice(ms))
            q = Board.from_sfen(b.to_sfen())
            assert (q.hash, q.mat, q.king, q.b, q.hand) == (b.hash, b.mat, b.king, b.b, b.hand)


def test_uchifuzume_is_illegal_but_normal_pawn_drop_is_legal():
    mate = Board.from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b P 1")
    assert parse_usi(mate, "P*1b") is None
    free = Board.from_sfen("7nk/9/9/9/9/9/9/9/K8 b P 1")
    assert parse_usi(free, "P*1b") is not None


def test_nifu_is_illegal():
    b = Board.from_sfen("4k4/9/9/9/9/9/4P4/9/4K4 b P 1")
    assert parse_usi(b, "P*5e") is None
    assert parse_usi(b, "P*4e") is not None


def test_find_mate_in_one():
    b = Board.from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b G 1")
    r = Engine().think(b, time_limit=5.0)
    assert usi(r.move) == "G*2b"
    assert r.score >= MATE_THRESHOLD


def test_position_from_and_repetition_count():
    g = position_from("startpos", ["5i5h", "5a5b", "5h5i", "5b5a"])
    assert g.repetitions() == 2
    with pytest.raises(ValueError):
        position_from("startpos", ["7g7f", "7g7f"])


def test_human_input_formats():
    b = Board.from_sfen("startpos")
    legal = b.legal_moves()
    want = (sq_of(7, 7), sq_of(7, 6), 0, 0)
    for text in ("76歩", "７六歩", "7776", "7g7f"):
        cands, err = parse_move(text, b, legal, -1)
        assert err is None and cands == [want], text
    cands, err = parse_move("58金", b, legal, -1)
    assert not cands and "複数" in err


def test_nnue_incremental_matches_refresh():
    model = NNUEModel.random(64, seed=3)
    rng = random.Random(1)
    b = Board.from_sfen("startpos")
    b.attach_nnue(model)
    for _ in range(150):
        ms = b.legal_moves()
        if not ms:
            break
        m = rng.choice(ms)
        b.make(m)
        assert abs(b.evaluate() - model.evaluate_board(b)) <= 1


def test_nnue_is_symmetric_for_both_sides():
    model = NNUEModel.random(64, seed=4)
    rng = random.Random(2)
    b = Board.from_sfen("startpos")
    for _ in range(40):
        b.make(rng.choice(b.legal_moves()))
    f = Board()
    f.b = [-b.b[80 - s] for s in range(81)]
    f.hand = [b.hand[1][:], b.hand[0][:]]
    f.side = -b.side
    f.recompute()
    assert model.evaluate_board(b) == model.evaluate_board(f)


def test_nnue_save_load(tmp_path):
    model = NNUEModel.random(32, seed=5)
    p = tmp_path / "w.npz"
    model.save(str(p))
    m2 = NNUEModel.load(str(p))
    b = Board.from_sfen("startpos")
    assert model.evaluate_board(b) == m2.evaluate_board(b)


def test_search_with_nnue_returns_legal_move():
    model = NNUEModel.random(64, seed=6)
    g = GameState(Board.from_sfen("startpos"))
    r = Engine(model).think(g.board, time_limit=0.5)
    assert r.move in g.board.legal_moves()


def test_stop_flag_ends_search():
    e = Engine()
    b = Board.from_sfen("startpos")
    seen = []

    def on_iter(r):
        seen.append(r.depth)
        if r.depth >= 2:
            e.stop = True
    r = e.think(b, time_limit=30.0, on_iter=on_iter)
    assert r.move is not None and max(seen) <= 3
