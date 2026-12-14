from shogi_engine.core import Board, usi
from shogi_engine.vision import BoardWatcher, board_part, diff_squares, find_moves, normalize, squares

START = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL"


def after(sfen, move):
    b = Board.from_sfen(sfen)
    m = [x for x in b.legal_moves() if usi(x) == move][0]
    b.make(m)
    return b


def test_squares_order():
    cells = squares(START)
    assert len(cells) == 81
    assert cells[4] == "k"          # i=4 は５一の玉
    assert cells[9 + 1] == "r"      # ８二の飛
    assert cells[72] == "L" and cells[80] == "L"


def test_normalize():
    assert normalize("lnsgkgsnl/1r5b1/ppppppppp/45/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL") == START
    assert normalize("bad") is None


def test_find_simple_move():
    b = Board.from_sfen("startpos")
    obs = board_part(after("startpos", "7g7f"))
    assert [usi(m) for m in find_moves(b, b.legal_moves(), obs)] == ["7g7f"]
    assert find_moves(b, b.legal_moves(), START) == []


def test_find_capture_promotion_and_drop():
    sfen = "lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 1"
    b = Board.from_sfen(sfen)
    for mv in ("8h2b+", "8h2b"):
        obs = board_part(after(sfen, mv))
        assert [usi(m) for m in find_moves(b, b.legal_moves(), obs)] == [mv]
    sfen = "lnsgkgsnl/1r7/pppppp1pp/6p2/9/2P6/PP1PPPPPP/7R1/LNSGKGSNL b B 1"
    b = Board.from_sfen(sfen)
    obs = board_part(after(sfen, "B*5e"))
    assert [usi(m) for m in find_moves(b, b.legal_moves(), obs)] == ["B*5e"]


def test_diff():
    obs = board_part(after("startpos", "7g7f"))
    d = diff_squares(START, obs)
    assert len(d) == 2 and any(x.startswith("７七") for x in d) and any(x.startswith("７六") for x in d)


def test_watcher_hold():
    w = BoardWatcher(hold=1.0, min_conf=0.5)
    conf = [0.9] * 81
    assert w.update(True, START, conf, 0.0) is None
    assert w.update(True, START, conf, 0.5) is None
    assert w.update(True, START, conf, 1.1) == START
    assert w.update(True, START, conf, 2.0) is None          # 1回だけ
    other = board_part(after("startpos", "7g7f"))
    assert w.update(True, other, conf, 2.1) is None
    assert w.update(False, "", [0.0] * 81, 2.6) is None       # 認識できない → やり直し
    assert w.update(True, other, conf, 2.7) is None
    assert w.update(True, other, conf, 3.8) == other
    low = [0.9] * 80 + [0.2]
    w.reset()
    assert w.update(True, START, low, 0.0) is None
    assert w.update(True, START, low, 5.0) is None            # 確信度が低い
