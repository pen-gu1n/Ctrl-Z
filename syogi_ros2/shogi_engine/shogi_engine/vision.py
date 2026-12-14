"""盤面認識（shogi/board_observation）の結果から、人間の指し手を見つける。ROSに依存しない。

- BoardWatcher: 同じ盤面が hold 秒続いたら「確定」とみなす（駒を動かしている途中を拾わない）
- find_moves: 前の局面から指せる合法手のうち、指した後の盤がその盤面と一致する手
- diff_squares: 2つの盤面の違うマス（表示用）

盤面は SFEN の盤の部分だけ（例 "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL"）。
"""

KANJI_NUM = "〇一二三四五六七八九"
NAMES = {"P": "歩", "L": "香", "N": "桂", "S": "銀", "G": "金", "B": "角", "R": "飛", "K": "玉",
         "+P": "と", "+L": "杏", "+N": "圭", "+S": "全", "+B": "馬", "+R": "龍"}


def board_part(board):
    """core.Board → SFEN の盤の部分"""
    return board.to_sfen().split()[0]


def squares(sfen_board):
    """SFEN の盤の部分 → 81マスのリスト（"P", "+b", "" など）。順番は SFEN と同じ（一段目の９筋から）"""
    out = []
    rows = sfen_board.strip().split("/")
    if len(rows) != 9:
        raise ValueError("段が9つではありません: %s" % sfen_board)
    for row in rows:
        cells, pro = [], ""
        for ch in row:
            if ch.isdigit():
                cells.extend([""] * int(ch))
            elif ch == "+":
                pro = "+"
            else:
                cells.append(pro + ch)
                pro = ""
        if len(cells) != 9:
            raise ValueError("マスが9つではない段があります: %s" % row)
        out.extend(cells)
    return out


def normalize(sfen_board):
    """表記ゆれをなくした盤面（読めなければ None）"""
    try:
        cells = squares(sfen_board)
    except ValueError:
        return None
    rows = []
    for r in range(9):
        s, empty = "", 0
        for c in cells[r * 9:(r + 1) * 9]:
            if not c:
                empty += 1
                continue
            if empty:
                s += str(empty)
                empty = 0
            s += c
        rows.append(s + (str(empty) if empty else ""))
    return "/".join(rows)


def find_moves(board, legal, observed):
    """指した後の盤が observed（SFEN の盤の部分）になる合法手のリスト"""
    target = normalize(observed)
    out = []
    for m in legal:
        b = board.copy()
        b.make(m)
        if board_part(b) == target:
            out.append(m)
    return out


def piece_name(cell):
    if not cell:
        return "なし"
    owner = "▲" if cell[-1].isupper() else "△"
    return owner + NAMES[cell.upper()]


def diff_squares(expected, observed):
    """違うマスの説明のリスト（例 "７六: 予定 ▲歩 / 認識 なし"）"""
    a, b = squares(expected), squares(observed)
    out = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            f, r = 9 - i % 9, i // 9 + 1
            out.append("%s%s: 予定 %s / 認識 %s" % ("０１２３４５６７８９"[f], KANJI_NUM[r], piece_name(x), piece_name(y)))
    return out



class BoardWatcher:
    """認識結果を受け取り、同じ盤面が hold 秒続いたら1回だけ返す"""

    def __init__(self, hold=1.0, min_conf=0.5):
        self.hold = hold
        self.min_conf = min_conf
        self.reset()

    def reset(self):
        self.candidate = None
        self.since = None
        self.reported = False

    def update(self, valid, sfen_board, confidence, now):
        """確定した盤面（まだ返していないもの）か None を返す。now は秒"""
        sfen = normalize(sfen_board) if valid else None
        if sfen is None or (confidence and min(confidence) < self.min_conf):
            self.reset()
            return None
        if sfen != self.candidate:
            self.candidate, self.since, self.reported = sfen, now, False
            return None
        if not self.reported and now - self.since >= self.hold:
            self.reported = True
            return sfen
        return None
