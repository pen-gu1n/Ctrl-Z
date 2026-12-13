"""指し手の表記（USI・日本語の棋譜）と入力の解釈、局面の組み立て。"""
import re

from .board import Board
from .constants import PROMOTE, SFEN_P

NAME = ["", "歩", "香", "桂", "銀", "金", "角", "飛", "玉", "と", "成香", "成桂", "成銀", "", "馬", "龍"]
KAN = ["一", "二", "三", "四", "五", "六", "七", "八", "九"]
ZEN = ["１", "２", "３", "４", "５", "６", "７", "８", "９"]
USI_P = {1: "P", 2: "L", 3: "N", 4: "S", 5: "G", 6: "B", 7: "R"}
_RANKS = "abcdefghi"


def sq_of(file_, rank):
    return (rank - 1) * 9 + (9 - file_)


def file_rank(sq):
    r, c = divmod(sq, 9)
    return 9 - c, r + 1


def usi(m):
    f, t, pr, d = m
    tf, tr = file_rank(t)
    dest = "%d%s" % (tf, _RANKS[tr - 1])
    if f < 0:
        return "%s*%s" % (USI_P[d], dest)
    ff, fr = file_rank(f)
    return "%d%s%s%s" % (ff, _RANKS[fr - 1], dest, "+" if pr else "")


def parse_usi(board, text, legal=None):
    """USI形式の指し手を合法手として解釈する。合法でなければ None。"""
    s = text.strip()
    m = re.fullmatch(r"([1-9])([a-i])([1-9])([a-i])(\+?)", s)
    if m:
        f = sq_of(int(m.group(1)), _RANKS.index(m.group(2)) + 1)
        t = sq_of(int(m.group(3)), _RANKS.index(m.group(4)) + 1)
        mv = (f, t, 1 if m.group(5) else 0, 0)
    else:
        m = re.fullmatch(r"([PLNSGBR])\*([1-9])([a-i])", s)
        if not m:
            return None
        mv = (-1, sq_of(int(m.group(2)), _RANKS.index(m.group(3)) + 1), 0, SFEN_P[m.group(1)])
    if legal is None:
        legal = board.legal_moves()
    return mv if mv in legal else None


class GameState:
    """局面と、千日手判定のための履歴"""

    def __init__(self, board):
        self.board = board
        self.moves = []
        self.rep = {board.hash: 1}
        self.last_to = -1

    def play(self, m):
        self.board.make(m)
        self.moves.append(m)
        self.last_to = m[1]
        self.rep[self.board.hash] = self.rep.get(self.board.hash, 0) + 1

    def undo(self):
        h = self.board.hash
        self.rep[h] -= 1
        if self.rep[h] <= 0:
            del self.rep[h]
        m = self.moves.pop()
        self.board.unmake(m)
        self.last_to = self.moves[-1][1] if self.moves else -1
        return m

    def repetitions(self):
        return self.rep.get(self.board.hash, 0)


def position_from(position, moves=()):
    """USIの position コマンドと同じ指定（"startpos" か SFEN と、USIの指し手列）から局面を作る。

    不正な指し手があれば ValueError。
    """
    pos = (position or "startpos").strip()
    if pos.startswith("sfen "):
        pos = pos[5:]
    g = GameState(Board.from_sfen(pos))
    for i, s in enumerate(moves):
        m = parse_usi(g.board, s)
        if m is None:
            raise ValueError("%d手目の指し手 %r は指せません" % (i + 1, s))
        g.play(m)
    return g


def move_names(pos, m, last_to):
    """(画面表示用 '▲７六歩(77)', KIF用 '７六歩(77)') を返す"""
    f, t, pr, d = m
    s = pos.side
    tf, tr = file_rank(t)
    ptype = d if f < 0 else abs(pos.b[f])
    name = NAME[ptype]
    dest = ("同" + ("　" if len(name) == 1 else "")) if t == last_to else ZEN[tf - 1] + KAN[tr - 1]
    if f < 0:
        suf, frm = "打", ""
    else:
        suf = ""
        if pr:
            suf = "成"
        elif PROMOTE[ptype]:
            fr_, r_ = f // 9, t // 9
            if (fr_ <= 2 or r_ <= 2) if s > 0 else (fr_ >= 6 or r_ >= 6):
                suf = "不成"
        ff, frr = file_rank(f)
        frm = "(%d%d)" % (ff, frr)
    body = dest + name + suf
    return ("▲" if s > 0 else "△") + body + frm, body + frm


def kan_num(n):
    u = ["", "一", "二", "三", "四", "五", "六", "七", "八", "九"]
    return u[n] if n < 10 else "十" + u[n - 10]


def hand_text(pos, si):
    items = []
    for t in (7, 6, 5, 4, 3, 2, 1):
        n = pos.hand[si][t]
        if n:
            items.append(NAME[t] + (kan_num(n) if n > 1 else ""))
    return "　".join(items) if items else "なし"


# ---- 人間の入力 ----
_Z2H = str.maketrans("０１２３４５６７８９＋＊＝ａｂｃｄｅｆｇｈｉＰＬＮＳＧＢＲ",
                     "0123456789+*=abcdefghiPLNSGBR")
_KANR = {k: str(i + 1) for i, k in enumerate(KAN)}
_JP_PIECE = {"歩": 1, "香": 2, "桂": 3, "銀": 4, "金": 5, "角": 6, "飛": 7, "玉": 8, "王": 8,
             "と": 9, "成香": 10, "杏": 10, "成桂": 11, "圭": 11, "成銀": 12, "全": 12,
             "馬": 14, "龍": 15, "竜": 15}
_RE_USI = re.compile(r"^([1-9])([a-i])([1-9])([a-i])([+=]?)$")
_RE_NUM = re.compile(r"^([1-9])([1-9])([1-9])([1-9])([+=]?)$")
_RE_DROP = re.compile(r"^([PLNSGBRplnsgbr])\*([1-9])([a-i1-9])$")
_RE_JP = re.compile(r"^(同|[1-9][1-9])\s*(成香|成桂|成銀|[歩香桂銀金角飛玉王と杏圭全馬龍竜])(打|成|不成|生)?$")


def parse_move(text, pos, legal, last_to):
    """人間の入力を解釈する。戻り値: (候補手リスト, エラーメッセージ)。

    候補が2つ（成る/成らない）のときは呼び出し側で確認する。
    受け付ける形: 76歩 / 同歩 / 55角打 / 22角成 / 7776 / 8822+ / 7g7f / P*5e
    """
    s = text.strip().translate(_Z2H).replace(" ", "").replace("　", "")
    m = _RE_USI.match(s) or _RE_NUM.match(s)
    if m:
        ff, fr, tf, tr, p = m.groups()

        def conv(x):
            return int(x) if x.isdigit() else _RANKS.index(x) + 1
        f = sq_of(int(ff), conv(fr))
        t = sq_of(int(tf), conv(tr))
        pr_req = {"+": 1, "=": 0}.get(p)
        if pos.b[f] * pos.side <= 0:
            return [], "%s%d に動かせる自分の駒がありません。" % (ff, conv(fr))
        c = [x for x in legal if x[0] == f and x[1] == t]
        if not c:
            return [], "その駒はそこへ動けません（または王手を放置する手です）。"
        if pr_req is not None:
            c = [x for x in c if x[2] == pr_req]
            if not c:
                return [], "その手は成り／不成の指定どおりには指せません。"
        return c, None
    m = _RE_DROP.match(s)
    if m:
        pl, tf, tr = m.groups()
        d = SFEN_P[pl.upper()]
        r = int(tr) if tr.isdigit() else _RANKS.index(tr) + 1
        t = sq_of(int(tf), r)
        c = [x for x in legal if x[0] < 0 and x[3] == d and x[1] == t]
        if not c:
            if pos.hand[0 if pos.side > 0 else 1][d] == 0:
                return [], "持ち駒に%sがありません。" % NAME[d]
            return [], "そこには打てません（二歩・行き所のない駒・打ち歩詰め・王手放置など）。"
        return c, None
    if len(s) >= 2 and s[1] in _KANR:
        s = s[0] + _KANR[s[1]] + s[2:]
    m = _RE_JP.match(s)
    if m:
        dest, pname, suf = m.groups()
        if dest == "同":
            if last_to < 0:
                return [], "「同」は直前の手がある時だけ使えます。"
            t = last_to
        else:
            t = sq_of(int(dest[0]), int(dest[1]))
        ptype = _JP_PIECE[pname]
        c = [x for x in legal if x[1] == t and (x[3] if x[0] < 0 else abs(pos.b[x[0]])) == ptype]
        drops = [x for x in c if x[0] < 0]
        board = [x for x in c if x[0] >= 0]
        c = drops if suf == "打" else (board if board else drops)
        if suf == "成":
            c = [x for x in c if x[2] == 1]
        elif suf in ("不成", "生"):
            c = [x for x in c if x[2] == 0 and any(y[0] == x[0] and y[2] == 1 for y in board)]
        if not c:
            return [], "その手は指せません。"
        froms = sorted({x[0] for x in c})
        if len(froms) > 1:
            tf, tr = file_rank(t)
            alts = ["%d%d%d%d" % (file_rank(f) + (tf, tr)) for f in froms]
            return [], "動ける%sが複数あります。%s のように元のマスも入力してください。" % (NAME[ptype], " / ".join(alts))
        return c, None
    return [], None
