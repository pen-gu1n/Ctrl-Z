"""駒・方向・利きの定数と事前計算テーブル。

盤のマス番号: sq = 段(0=一段目) * 9 + 列(0=９筋 … 8=１筋)
駒は符号付き整数: 正=先手, 負=後手
"""
import random

FU, KY, KE, GI, KI, KA, HI, OU = 1, 2, 3, 4, 5, 6, 7, 8
TO, NY, NK, NG, UM, RY = 9, 10, 11, 12, 14, 15
PROMOTE = [0, 9, 10, 11, 12, 0, 14, 15, 0, 0, 0, 0, 0, 0, 0, 0]
BASE = [0, 1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 0, 6, 7]
VAL = [0, 100, 430, 450, 640, 690, 890, 1040, 0, 420, 630, 640, 670, 0, 1150, 1300]
HVAL = [0, 115, 480, 510, 720, 760, 1050, 1250, 0]
HAND_MAX = [0, 18, 4, 4, 4, 4, 2, 2]

SFEN_P = {"P": 1, "L": 2, "N": 3, "S": 4, "G": 5, "B": 6, "R": 7, "K": 8}
SFEN_C = {1: "P", 2: "L", 3: "N", 4: "S", 5: "G", 6: "B", 7: "R", 8: "K"}
START_SFEN = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"

DIRS8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
_GOLD = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, 0)]
_ORTH = [(-1, 0), (1, 0), (0, -1), (0, 1)]
_DIAG = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
_STEP0 = {FU: [(-1, 0)], KE: [(-2, -1), (-2, 1)],
          GI: [(-1, -1), (-1, 0), (-1, 1), (1, -1), (1, 1)],
          KI: _GOLD, OU: DIRS8, TO: _GOLD, NY: _GOLD, NK: _GOLD, NG: _GOLD,
          UM: _ORTH, RY: _DIAG}
_SLIDE0 = {KY: [(-1, 0)], KA: _DIAG, HI: _ORTH, UM: _DIAG, RY: _ORTH}


def _on(r, c):
    return 0 <= r < 9 and 0 <= c < 9


# STEPS[si][type][sq] = 1マス移動先のリスト, RAYS[si][type][sq] = 走り駒の方向ごとのマス列
STEPS = [[[[] for _ in range(81)] for _ in range(16)] for _ in range(2)]
RAYS = [[[[] for _ in range(81)] for _ in range(16)] for _ in range(2)]
_STEPDIR = [[set() for _ in range(16)] for _ in range(2)]
_SLIDEDIR = [[set() for _ in range(16)] for _ in range(2)]
for _si in range(2):
    _f = 1 if _si == 0 else -1
    for _t in range(16):
        _st = [(dr * _f, dc) for dr, dc in _STEP0.get(_t, [])]
        _sl = [(dr * _f, dc) for dr, dc in _SLIDE0.get(_t, [])]
        _STEPDIR[_si][_t] = set(_st)
        _SLIDEDIR[_si][_t] = set(_sl)
        for _sq in range(81):
            _r, _c = divmod(_sq, 9)
            STEPS[_si][_t][_sq] = [(_r + dr) * 9 + _c + dc for dr, dc in _st if _on(_r + dr, _c + dc)]
            _rays = []
            for dr, dc in _sl:
                ray, rr, cc = [], _r + dr, _c + dc
                while _on(rr, cc):
                    ray.append(rr * 9 + cc)
                    rr += dr
                    cc += dc
                if ray:
                    _rays.append(ray)
            RAYS[_si][_t][_sq] = _rays

# 王手判定用: マスから方向kに伸びるマス列と、その方向から利いてくる駒種
RAY8 = [[[] for _ in range(8)] for _ in range(81)]
for _sq in range(81):
    _r, _c = divmod(_sq, 9)
    for _k, (dr, dc) in enumerate(DIRS8):
        rr, cc = _r + dr, _c + dc
        while _on(rr, cc):
            RAY8[_sq][_k].append(rr * 9 + cc)
            rr += dr
            cc += dc
ATK_ADJ = [[set() for _ in range(8)] for _ in range(2)]
ATK_FAR = [[set() for _ in range(8)] for _ in range(2)]
for _si in range(2):
    for _k, (dr, dc) in enumerate(DIRS8):
        _back = (-dr, -dc)
        for _t in range(1, 16):
            if _back in _STEPDIR[_si][_t] or _back in _SLIDEDIR[_si][_t]:
                ATK_ADJ[_si][_k].add(_t)
            if _back in _SLIDEDIR[_si][_t]:
                ATK_FAR[_si][_k].add(_t)
KN_SRC = [[[] for _ in range(81)] for _ in range(2)]
for _sq in range(81):
    _r, _c = divmod(_sq, 9)
    for _si, dr in ((0, 2), (1, -2)):
        for dc in (-1, 1):
            if _on(_r + dr, _c + dc):
                KN_SRC[_si][_sq].append((_r + dr) * 9 + _c + dc)

_rng = random.Random(20261026)
Z_P = [_rng.getrandbits(64) for _ in range(33 * 81)]
Z_H = [_rng.getrandbits(64) for _ in range(2 * 9 * 20)]
Z_SIDE = _rng.getrandbits(64)
