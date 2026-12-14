import numpy as np
from shogi_board_recognizer_ros.core.recognizer import index_to_square, square_to_index, board_to_sfen
from shogi_board_recognizer_ros.core import board as B


def test_index_mapping():
    assert index_to_square(0) == (9, 1)
    assert index_to_square(4) == (5, 1)      # 初期配置なら後手の玉
    assert index_to_square(8) == (1, 1)
    assert index_to_square(9) == (9, 2)
    assert index_to_square(80) == (1, 9)
    for i in range(81):
        assert square_to_index(*index_to_square(i)) == i


def test_sfen_initial_position():
    sq = {}
    back = ['KY', 'KE', 'GI', 'KI', 'OU', 'KI', 'GI', 'KE', 'KY']
    for k, t in enumerate(back):
        sq[(9 - k, 1)] = (t, -1, 1.0)
        sq[(9 - k, 9)] = (t, 1, 1.0)
    for f in range(1, 10):
        sq[(f, 3)] = ('FU', -1, 1.0)
        sq[(f, 7)] = ('FU', 1, 1.0)
    sq[(8, 2)] = ('HI', -1, 1.0); sq[(2, 2)] = ('KA', -1, 1.0)
    sq[(8, 8)] = ('KA', 1, 1.0); sq[(2, 8)] = ('HI', 1, 1.0)
    assert board_to_sfen(sq) == 'lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL'


def test_sfen_promoted():
    assert board_to_sfen({(5, 5): ('TO', 1, 1.0), (1, 1): ('UM', -1, 1.0)}) == '8+b/9/9/9/4+P4/9/9/9/9'


def test_overflow_sides():
    shape = (1000, 1500, 3)
    q = np.array([[100, 0], [1400, 0], [1400, 900], [100, 900]], np.float32)
    assert B.overflow_sides(q, shape) == ['top']
    q = np.array([[100, 100], [1600, 100], [1600, 900], [100, 900]], np.float32)
    assert B.overflow_sides(q, shape) == ['right']
