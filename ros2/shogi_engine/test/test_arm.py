from shogi_engine.arm import arm_fields
from shogi_engine.core import Board


def test_normal_move():
    assert arm_fields("7g7f") == dict(naruka=0, utigoma=0, take=0, pick_x=7, pick_y=7, place_x=7, place_y=6)


def test_promotion():
    assert arm_fields("8h2b+") == dict(naruka=1, utigoma=0, take=0, pick_x=8, pick_y=8, place_x=2, place_y=2)


def test_drops():
    assert arm_fields("P*5e") == dict(naruka=0, utigoma=1, take=0, pick_x=0, pick_y=0, place_x=5, place_y=5)
    assert [arm_fields("%s*1a" % p)["utigoma"] for p in "PLNSGBR"] == [1, 2, 3, 4, 5, 6, 7]


def test_unreadable():
    assert arm_fields("resign") is None
    assert arm_fields("") is None


def test_capture():
    # 76歩 34歩 のあと、22角成で相手の角を取る
    b = Board.from_sfen("lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 1")
    assert arm_fields("8h2b+", b) == dict(naruka=1, utigoma=0, take=6, pick_x=8, pick_y=8, place_x=2, place_y=2)
    assert arm_fields("2g2f", b)["take"] == 0


def test_take_promoted_piece():
    """成駒を取るときは、成る前の種類（と金なら歩）"""
    from shogi_engine.core import Board
    b2 = Board.from_sfen("4k4/9/9/4r4/4+P4/9/9/9/4K4 w - 1")
    assert arm_fields("5d5e", b2)["take"] == 1
