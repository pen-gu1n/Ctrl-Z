"""NNUEの入力特徴量（P特徴: 手番から見た駒の位置と持ち駒）。

視点 P=0 は先手から、P=1 は後手から盤を見る（後手視点では盤を180度回し、敵味方を入れ替える）。
特徴の内訳（1視点あたり NUM_FEATURES = 2344 次元）:
  盤上の駒  : (味方/敵 2) x (駒種 14) x (マス 81) = 2268
  持ち駒    : (味方/敵 2) x 「k枚目を持っている」(歩18+香4+桂4+銀4+金4+角2+飛2 = 38) = 76
駒は全部で40枚あり、どの駒も盤上か持ち駒のどちらかで必ず1つの特徴になるので、
通常の局面では各視点でちょうど40個の特徴が1になる。
"""
from .constants import FU, KY, KE, GI, KI, KA, HI, OU, TO, NY, NK, NG, UM, RY, HAND_MAX

FEATURE_SET = "P2344"
NUM_FEATURES = 2344
MAX_ACTIVE = 40
_BOARD_FEATURES = 2 * 14 * 81
_TI = {FU: 0, KY: 1, KE: 2, GI: 3, KI: 4, KA: 5, HI: 6, OU: 7,
       TO: 8, NY: 9, NK: 10, NG: 11, UM: 12, RY: 13}
_HOFF = [0, 0, 18, 22, 26, 30, 34, 36]

# BF[P][(x+16)*81+sq]: 盤上の駒xがsqにある特徴の番号
BF = [[-1] * (33 * 81) for _ in range(2)]
for _P in range(2):
    for _t, _ti in _TI.items():
        for _sign in (1, -1):
            _x = _t * _sign
            _own = (_x > 0) if _P == 0 else (_x < 0)
            _rel = 0 if _own else 1
            for _sq in range(81):
                _s2 = _sq if _P == 0 else 80 - _sq
                BF[_P][(_x + 16) * 81 + _sq] = (_rel * 14 + _ti) * 81 + _s2

# HF[P][si][t][k]: 手番siが駒種tをk枚目として持っている特徴の番号（k=1..HAND_MAX[t]）
HF = [[[[-1] * 19 for _ in range(8)] for _ in range(2)] for _ in range(2)]
for _P in range(2):
    for _si in range(2):
        _rel = 0 if _si == _P else 1
        for _t in range(1, 8):
            for _k in range(1, HAND_MAX[_t] + 1):
                HF[_P][_si][_t][_k] = _BOARD_FEATURES + _rel * 38 + _HOFF[_t] + _k - 1


def active_features(board):
    """局面の(先手視点の特徴リスト, 後手視点の特徴リスト)を返す"""
    out = ([], [])
    b = board.b
    for sq in range(81):
        x = b[sq]
        if x:
            i = (x + 16) * 81 + sq
            out[0].append(BF[0][i])
            out[1].append(BF[1][i])
    for si in range(2):
        for t in range(1, 8):
            for k in range(1, min(board.hand[si][t], HAND_MAX[t]) + 1):
                out[0].append(HF[0][si][t][k])
                out[1].append(HF[1][si][t][k])
    return out
