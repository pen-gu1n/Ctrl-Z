"""人間の入力の解釈（指せない理由の説明つき）と、KIF形式の棋譜。ROSに依存しない。

  parse_human_move(text, pos, legal, last_to) -> (候補手リスト, エラーメッセージ)
  kif_text(...)                                -> KIF形式の棋譜の文字列

指し手の表記そのもの（「▲７六歩(77)」など）は notation.move_names を使う。
"""
import re
import time

from .constants import FU, KE, KY, PROMOTE, SFEN_P, START_SFEN
from .notation import KAN, NAME, ZEN, file_rank, hand_text, parse_move, sq_of

_Z2H = str.maketrans("０１２３４５６７８９＋＊＝ａｂｃｄｅｆｇｈｉＰＬＮＳＧＢＲｐｌｎｓｇｂｒ",
                     "0123456789+*=abcdefghiPLNSGBRplnsgbr")
_KANR = {k: str(i + 1) for i, k in enumerate(KAN)}
_JP_PIECE = {"歩": 1, "香": 2, "桂": 3, "銀": 4, "金": 5, "角": 6, "飛": 7, "玉": 8, "王": 8,
             "と": 9, "成香": 10, "杏": 10, "成桂": 11, "圭": 11, "成銀": 12, "全": 12,
             "馬": 14, "龍": 15, "竜": 15}
_RANKS = "abcdefghi"
_RE_BOARD = re.compile(r"^([1-9])([a-i1-9])([1-9])([a-i1-9])([+=]?)$")
_RE_DROP = re.compile(r"^([PLNSGBRplnsgbr])\*([1-9])([a-i1-9])$")
_RE_JP = re.compile(r"^(同|[1-9][1-9])(成香|成桂|成銀|[歩香桂銀金角飛玉王と杏圭全馬龍竜])(打|成|不成|生)?(?:\(([1-9])([1-9])\))?$")


def normalize(text):
    """全角→半角、空白・先後の記号を取り除き、漢数字の段を数字にする"""
    s = text.strip().translate(_Z2H)
    for ch in " 　▲△☗☖":
        s = s.replace(ch, "")
    if len(s) >= 2 and s[1] in _KANR:
        s = s[0] + _KANR[s[1]] + s[2:]
    return s


def _rank(x):
    return int(x) if x.isdigit() else _RANKS.index(x) + 1


def _rel_rank(sq, side):
    """手番側から見た段（0 = 敵陣のいちばん奥）"""
    r = sq // 9
    return r if side > 0 else 8 - r


def _dead_end(ptype, sq, side):
    """その駒がそのマスにいると、もう動けない（行き所のない駒）か"""
    rel = _rel_rank(sq, side)
    return (ptype in (FU, KY) and rel == 0) or (ptype == KE and rel <= 1)


def _in_zone(f, t, side):
    return _rel_rank(f, side) <= 2 or _rel_rank(t, side) <= 2


def _sq_name(sq):
    f, r = file_rank(sq)
    return ZEN[f - 1] + KAN[r - 1]


def _check_reason(pos):
    return ("王手がかかっています。王手を防ぐ手を指してください（王手放置）。" if pos.in_check()
            else "自分の玉が取られる形になるので指せません（王手放置）。")


def explain_drop(pos, ptype, t):
    """駒を打てない理由。打てるなら None。"""
    s = pos.side
    si = 0 if s > 0 else 1
    if ptype not in range(1, 8):
        return "その駒は打てません。"
    if pos.hand[si][ptype] == 0:
        return "持ち駒に%sがありません。" % NAME[ptype]
    if pos.b[t]:
        return "%sには駒があるので打てません。" % _sq_name(t)
    if _dead_end(ptype, t, s):
        return "%sに%sを打つと行き所のない駒になります。" % (_sq_name(t), NAME[ptype])
    if ptype == FU and any(pos.b[r * 9 + t % 9] == FU * s for r in range(9)):
        return "二歩です（同じ筋に自分の歩があります）。"
    m = (-1, t, 0, ptype)
    pos.make(m)
    self_check = pos.attacked(pos.king[si], pos.side)
    legal = pos.legal_after(m)
    pos.unmake(m)
    if self_check:
        return _check_reason(pos)
    if not legal:
        return "打ち歩詰めです（歩を打って詰ませることはできません）。"
    return None


def explain_board_move(pos, f, t, promo=None):
    """盤上の駒を f から t へ動かせない理由。promo: 1=成る, 0=成らない, None=指定なし。指せるなら None。"""
    s = pos.side
    x = pos.b[f]
    if x * s <= 0:
        return "%sに動かせる自分の駒がありません。" % _sq_name(f)
    ptype = abs(x)
    if pos.b[t] * s > 0:
        return "%sには自分の駒があります。" % _sq_name(t)
    pseudo = [m for m in pos.gen(False, False) if m[0] == f and m[1] == t]
    if not pseudo:
        return "%sの%sは%sへ動けません。" % (_sq_name(f), NAME[ptype], _sq_name(t))
    if promo == 1 and not any(m[2] for m in pseudo):
        if not PROMOTE[ptype]:
            return "%sは成れない駒です。" % NAME[ptype]
        return "敵陣に入る・敵陣から出る手でないと成れません。"
    if promo == 0 and all(m[2] for m in pseudo):
        return "成らないと%sが行き所のない駒になります。" % NAME[ptype]
    if promo is not None:
        pseudo = [m for m in pseudo if m[2] == promo]
    si = 0 if s > 0 else 1
    for m in pseudo:
        pos.make(m)
        ok = not pos.attacked(pos.king[si], pos.side)
        pos.unmake(m)
        if ok:
            return None
    return _check_reason(pos)


def _explain(s, pos, last_to):
    """入力の形から意図を読み取り、指せない理由を返す。形が読めなければ None。"""
    m = _RE_BOARD.match(s)
    if m:
        ff, fr, tf, tr, p = m.groups()
        return explain_board_move(pos, sq_of(int(ff), _rank(fr)), sq_of(int(tf), _rank(tr)),
                                  {"+": 1, "=": 0}.get(p))
    m = _RE_DROP.match(s)
    if m:
        pl, tf, tr = m.groups()
        return explain_drop(pos, SFEN_P[pl.upper()], sq_of(int(tf), _rank(tr)))
    m = _RE_JP.match(s)
    if not m:
        return None
    dest, pname, suf, ff, fr = m.groups()
    if dest == "同":
        if last_to < 0:
            return "「同」は直前の手があるときだけ使えます。"
        t = last_to
    else:
        t = sq_of(int(dest[0]), int(dest[1]))
    ptype = _JP_PIECE[pname]
    promo = {"成": 1, "不成": 0, "生": 0}.get(suf)
    if ff:
        return explain_board_move(pos, sq_of(int(ff), int(fr)), t, promo)
    s_ = pos.side
    si = 0 if s_ > 0 else 1
    if suf == "打":
        return explain_drop(pos, ptype, t)
    # その種類の自分の駒のうち、t へ動けるもの
    froms = sorted({mv[0] for mv in pos.gen(False, False)
                    if mv[0] >= 0 and mv[1] == t and abs(pos.b[mv[0]]) == ptype})
    if froms:
        reasons = [explain_board_move(pos, f, t, promo) for f in froms]
        if any(r is None for r in reasons):
            return None
        return reasons[0]
    if suf is None and ptype <= 7 and pos.hand[si][ptype]:
        return explain_drop(pos, ptype, t)
    if pos.b[t] * s_ > 0:
        return "%sには自分の駒があります。" % _sq_name(t)
    if not any(pos.b[q] == ptype * s_ for q in range(81)):
        if ptype <= 7:
            return "盤上にも持ち駒にも%sがありません。" % NAME[ptype]
        return "盤上に%sがありません。" % NAME[ptype]
    return "%sへ動ける%sがありません。" % (_sq_name(t), NAME[ptype])


def parse_human_move(text, pos, legal, last_to=-1):
    """人間の入力を解釈する。戻り値: (候補手リスト, エラーメッセージ)。

    候補が2つ（成る/成らない）のときは呼び出し側で「成りますか？」と確認する。
    どちらも空なら、指し手として読み取れなかった（コマンドなど）。
    受け付ける形: 76歩 / ７六歩 / 同歩 / 55角打 / 22角成 / 23銀不成 / 7776 / 8822+ / 2324= / 7g7f / 8h2b+ / P*5e
    """
    s = normalize(text)
    m = _RE_JP.match(s)
    if m and m.group(4):  # 「７六歩(77)」のように元のマスが付いている（棋譜からの貼り付けなど）
        dest, pname, suf, ff, fr = m.groups()
        t = last_to if dest == "同" else sq_of(int(dest[0]), int(dest[1]))
        promo = {"成": 1, "不成": 0, "生": 0}.get(suf)
        f = sq_of(int(ff), int(fr))
        c = [x for x in legal if x[0] == f and x[1] == t and (promo is None or x[2] == promo)]
        if c and t >= 0 and abs(pos.b[f]) == _JP_PIECE[pname]:
            return c, None
        return [], _explain(s, pos, last_to) or "その手は指せません。"
    cands, err = parse_move(s, pos, legal, last_to)
    if cands:
        return cands, None
    if err and ("複数" in err or "「同」" in err):
        return [], err
    reason = _explain(s, pos, last_to)
    return [], reason or err


# ---- KIF形式 ----
_KIF_PIECE = ["", "歩", "香", "桂", "銀", "金", "角", "飛", "玉", "と", "杏", "圭", "全", "", "馬", "龍"]


def bod(pos):
    """局面図（KIFの開始局面の書き方）"""
    out = ["後手の持駒：%s" % hand_text(pos, 1),
           "  ９ ８ ７ ６ ５ ４ ３ ２ １",
           "+---------------------------+"]
    for r in range(9):
        row = "|"
        for c in range(9):
            x = pos.b[r * 9 + c]
            row += " ・" if not x else ((" " if x > 0 else "v") + _KIF_PIECE[abs(x)])
        out.append(row + "|" + KAN[r])
    out.append("+---------------------------+")
    out.append("先手の持駒：%s" % hand_text(pos, 0))
    if pos.side < 0:
        out.append("後手番")
    return out


def _hms(sec):
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60)


def kif_text(records, start_sfen, sente, gote, result=None, start_board=None, title="shogi_ros 棋譜ファイル"):
    """records: [{"kif": "７六歩(77)", "sec": 消費秒, "total": その側の累計秒}, ...]
    result: None か (勝った側 1/-1/0, 理由 "詰み"/"投了"/"千日手"/...)"""
    lines = ["# ---- %s ----" % title,
             "開始日時：" + time.strftime("%Y/%m/%d %H:%M:%S")]
    if start_sfen.strip() == "startpos" or start_sfen.split()[:3] == START_SFEN.split()[:3]:
        lines.append("手合割：平手")
    elif start_board is not None:
        lines += bod(start_board)
    lines += ["先手：" + sente, "後手：" + gote, "手数----指手---------消費時間--"]
    for i, r in enumerate(records):
        s = int(r["sec"])
        lines.append("%4d %s(%2d:%02d/%s)" % (i + 1, _pad(r["kif"], 12), s // 60, s % 60, _hms(r["total"])))
    if result:
        why = result[1]
        lines.append("%4d %s" % (len(records) + 1, why if why in ("投了", "千日手", "中断", "持将棋") else "詰み"))
        if result[0]:
            lines.append("まで%d手で%sの勝ち" % (len(records), "先手" if result[0] > 0 else "後手"))
        else:
            lines.append("まで%d手で%s" % (len(records), why))
    return "\n".join(lines) + "\n"


def _pad(s, width):
    """全角を2文字分として width に揃える"""
    w = sum(2 if ord(ch) > 0x7F else 1 for ch in s)
    return s + " " * max(0, width - w)
