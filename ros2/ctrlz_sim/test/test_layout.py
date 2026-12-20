import math

import pytest
from shogi_engine.core import parse_usi

from ctrlz_sim.layout import Layout
from ctrlz_sim.pieces import board_from_sfen, make_pieces, plan_sync


@pytest.mark.parametrize("side", ["sente", "gote"])
def test_square_roundtrip(side):
    L = Layout(side)
    for f in range(1, 10):
        for r in range(1, 10):
            assert L.nearest_square(*L.square(f, r)) == (f, r)


def test_orientation():
    g, s = Layout("gote"), Layout("sente")
    # ロボットに近い段: 後手側なら一段目、先手側なら九段目
    assert g.square(5, 1)[0] < g.square(5, 9)[0]
    assert s.square(5, 9)[0] < s.square(5, 1)[0]
    # 後手から見て１筋は左（+Y）、先手から見て１筋は右（-Y）
    assert g.square(1, 5)[1] > 0 > s.square(1, 5)[1]


def test_start_position():
    L = Layout("gote")
    ps = make_pieces(board_from_sfen("startpos"), L)
    assert len(ps) == 40
    assert plan_sync(ps, board_from_sfen("startpos"), L) == []


def test_capture_moves_the_right_pieces():
    L = Layout("gote")
    b = board_from_sfen("startpos")
    ps = make_pieces(b, L)
    for mv in ["7g7f", "3c3d", "8h2b+"]:
        b.make(parse_usi(b, mv))
    plan = {p.name: (pr, x, y, yaw) for p, pr, x, y, z, yaw in plan_sync(ps, b, L)}
    bishops = [p for p in ps if p.kind == "B"]
    human_b = min(bishops, key=lambda p: abs(p.yaw - math.pi))
    robot_b = min(bishops, key=lambda p: abs(p.yaw))
    # 人間（先手）の角が 2b に成って入り、ロボットの角は人間の駒台へ
    assert plan[human_b.name][0] is True
    assert (round(plan[human_b.name][1], 4), round(plan[human_b.name][2], 4)) == tuple(round(v, 4) for v in L.square(2, 2))
    assert L.surface_z(*plan[robot_b.name][1:3]) > 0 and abs(plan[robot_b.name][3] - math.pi) < 1e-9


@pytest.mark.parametrize("side", ["sente", "gote"])
def test_observe(side):
    from ctrlz_sim.pieces import observe
    sfen = "lnsgkgsnl/1r5+B1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/7R1/LNSGKGSNL w B 1"
    L = Layout(side)
    pieces = make_pieces(board_from_sfen(sfen), L)
    assert observe(pieces, L) == sfen.split()[0]
    pieces[0].z += 0.01   # 持ち上げた駒は数えない
    assert observe(pieces, L) != sfen.split()[0]
