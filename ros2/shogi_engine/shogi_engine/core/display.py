"""ターミナルへの盤面表示。"""
import os
import sys

from .constants import OU
from .notation import KAN, ZEN, hand_text
from .search import MATE_THRESHOLD

CH = ["", "歩", "香", "桂", "銀", "金", "角", "飛", "玉", "と", "杏", "圭", "全", "", "馬", "龍"]


def enable_vt():
    """Windowsのコンソールで色（ANSIエスケープ）を使えるようにする"""
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(h, mode.value | 0x0004))
    except Exception:
        return False


def use_color(no_color=False):
    return sys.stdout.isatty() and not no_color and "NO_COLOR" not in os.environ and enable_vt()


def render_board(pos, last_to=-1, flip=False, labels=("先手", "後手"), color=False):
    def c(code, text):
        return "\033[%sm%s\033[0m" % (code, text) if color else text

    out = []
    top_si, bot_si = (0, 1) if flip else (1, 0)
    mark = {0: "▲先手", 1: "△後手"}
    out.append("%s %s の持駒：%s" % (mark[top_si], labels[top_si], hand_text(pos, top_si)))
    files = list(range(1, 10)) if flip else list(range(9, 0, -1))
    out.append("  " + " ".join(ZEN[f - 1] for f in files))
    out.append("+---------------------------+")
    for i in range(9):
        r = 8 - i if flip else i
        row = "|"
        for j in range(9):
            col = 8 - j if flip else j
            sq = r * 9 + col
            x = pos.b[sq]
            if not x:
                cell = " ・"
            else:
                t = abs(x)
                ch = ("玉" if x > 0 else "王") if t == OU else CH[t]
                cell = (" " if x > 0 else "v") + ch
                codes = (["31"] if x < 0 else []) + (["1"] if t > 8 else [])
                if codes:
                    cell = c(";".join(codes), cell)
            if sq == last_to:
                cell = c("7", cell)
            row += cell
        out.append(row + "|" + KAN[r])
    out.append("+---------------------------+")
    out.append("%s %s の持駒：%s" % (mark[bot_si], labels[bot_si], hand_text(pos, bot_si)))
    return "\n".join(out)


def eval_text(score, viewer_is_side=True):
    """手番側（またはあなた）から見た評価値を言葉にする"""
    if score is None:
        return "—"
    if abs(score) >= MATE_THRESHOLD:
        return "勝ちを読み切り" if score > 0 else "負けを読み切られた"
    sign = "+" if score > 0 else ""
    note = "互角" if abs(score) < 150 else (("有利" if score > 0 else "不利"))
    return "%s%d（%s）" % (sign, score, note)
