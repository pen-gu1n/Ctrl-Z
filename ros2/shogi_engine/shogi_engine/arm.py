"""USI形式の指し手を、ロボットアーム用の値（syogi_interfaces/msg/ToArm）に変換する。

  x = 筋（横, 1〜9）, y = 段（縦, 1〜9）。USI の "7g" は x=7, y=7。
  7g7f   -> naruka=0, utigoma=0, pick=(7,7), place=(7,6)
  8h2b+  -> naruka=1, utigoma=0, pick=(8,8), place=(2,2)
  P*5e   -> naruka=0, utigoma=1, pick=(0,0), place=(5,5)
  take は、指す前の盤面（board）を渡したときだけ分かる。おろす位置にある相手の駒の種類
  （成駒は成る前の種類。番号は utigoma と同じ）、なければ 0。
"""
import re

from .core.constants import BASE

# 打ち駒・取る駒の番号（1:歩 2:香 3:桂 4:銀 5:金 6:角 7:飛）
UTIGOMA = {"P": 1, "L": 2, "N": 3, "S": 4, "G": 5, "B": 6, "R": 7}
_RANKS = "abcdefghi"


def arm_fields(move, board=None):
    """USIの指し手を ToArm の各フィールドの dict にする。読めない手（resign など）は None。

    board: 指す前の局面（core.Board）。渡すと、おろす位置にある駒から take を決める。
    """
    f = _parse(move)
    if f is not None:
        sq = (f["place_y"] - 1) * 9 + (9 - f["place_x"])
        p = board.b[sq] if board is not None else 0
        f["take"] = BASE[abs(p)] if p and BASE[abs(p)] <= 7 else 0
    return f


def _parse(move):
    s = move.strip()
    m = re.fullmatch(r"([1-9])([a-i])([1-9])([a-i])(\+?)", s)
    if m:
        return {
            "naruka": 1 if m.group(5) else 0,
            "utigoma": 0,
            "pick_x": int(m.group(1)),
            "pick_y": _RANKS.index(m.group(2)) + 1,
            "place_x": int(m.group(3)),
            "place_y": _RANKS.index(m.group(4)) + 1,
        }
    m = re.fullmatch(r"([PLNSGBR])\*([1-9])([a-i])", s)
    if m:
        return {
            "naruka": 0,
            "utigoma": UTIGOMA[m.group(1)],
            "pick_x": 0,
            "pick_y": 0,
            "place_x": int(m.group(2)),
            "place_y": _RANKS.index(m.group(3)) + 1,
        }
    return None


def to_arm_msg(move, board=None):
    """USIの指し手を ToArm メッセージにする。読めない手は None。"""
    from syogi_interfaces.msg import ToArm

    f = arm_fields(move, board)
    if f is None:
        return None
    msg = ToArm()
    for k, v in f.items():
        setattr(msg, k, v)
    return msg
