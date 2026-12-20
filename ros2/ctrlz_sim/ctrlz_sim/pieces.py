"""シミュレーションの駒（Gazeboのモデル）と、局面（SFEN）との対応付け。ROSに依存しない。

駒1枚ごとに Gazebo のモデルを2つ用意する（表 "koma_NN" と、成ったときの裏 "koma_NN_pro"）。
見えていない方は机の下に隠しておき、成る・戻るときに入れ替える。
"""
import math

from shogi_engine.core import Board
from shogi_engine.core.constants import BASE
from shogi_engine.core.notation import file_rank

from .layout import BOARD_T, HAND_KINDS

LETTERS = "PLNSGBRK"           # core の駒番号 1〜8 → 文字
PROMOTABLE = set("PLNSBR")
HIDDEN_Z = -2.0                # 隠すときの高さ（机の下）


class Piece:
    """Gazebo の駒1枚"""

    def __init__(self, index, kind):
        self.name = "koma_%02d" % index
        self.kind = kind                 # 成る前の種類（"P" など）
        self.promoted = False
        self.x = self.y = 0.0
        self.z = HIDDEN_Z
        self.yaw = 0.0

    @property
    def pro_name(self):
        return self.name + "_pro" if self.kind in PROMOTABLE else None

    @property
    def visible_name(self):
        return self.pro_name if self.promoted else self.name

    def hidden_pose(self, promoted):
        i = int(self.name[5:])
        return (-1.0 - 0.05 * i, -1.0 - (0.05 if promoted else 0.0), HIDDEN_Z, 0.0)

    def __repr__(self):
        return "%s(%s%s @%.3f,%.3f)" % (self.name, self.kind, "+" if self.promoted else "", self.x, self.y)


def targets(board, layout):
    """局面 → 駒の置き場所の一覧 [(kind, promoted, x, y, yaw)]"""
    out = []
    for sq, p in enumerate(board.b):
        if p == 0:
            continue
        base = BASE[abs(p)] if abs(p) != 8 else 8
        f, r = file_rank(sq)
        x, y = layout.square(f, r)
        robots = (p > 0) == (layout.robot_color > 0)
        out.append((LETTERS[base - 1], abs(p) > 8, x, y, layout.yaw(robots)))
    for si in (0, 1):
        robots = (si == 0) == (layout.robot_color > 0)
        for kind in HAND_KINDS:
            n = board.hand[si][HAND_KINDS.index(kind) + 1]
            for i in range(n):
                x, y = layout.slot(robots, kind, i)
                out.append((kind, False, x, y, layout.yaw(robots)))
    return out


def make_pieces(board, layout):
    """局面の駒の数だけ Piece を作り、置き場所に並べる"""
    pieces = []
    for i, (kind, promoted, x, y, yaw) in enumerate(targets(board, layout)):
        p = Piece(i, kind)
        p.promoted, p.x, p.y, p.yaw = promoted, x, y, yaw
        p.z = layout.surface_z(x, y)
        pieces.append(p)
    return pieces


def _angle_diff(a, b):
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi)


def plan_sync(pieces, board, layout, skip=(), tol=0.012):
    """駒を局面どおりに並べ直す計画。

    すでに正しい場所にある駒はそのままにし、残りの駒だけを動かす。
    戻り値: [(piece, promoted, x, y, z, yaw)]（動かす駒だけ）。足りない・余る駒があれば ValueError
    skip: 動かさない駒（アームが持っている駒など）
    """
    want = targets(board, layout)
    free = [p for p in pieces if p not in skip]
    done = set()
    rest = []
    # 1. もう正しい場所にある駒を対応付ける
    for t in want:
        kind, promoted, x, y, yaw = t
        best = None
        for p in free:
            if id(p) in done or p.kind != kind or p.promoted != promoted:
                continue
            if math.hypot(p.x - x, p.y - y) <= tol and _angle_diff(p.yaw, yaw) < math.radians(30) and p.z > HIDDEN_Z / 2:
                best = p
                break
        if best is None:
            rest.append(t)
        else:
            done.add(id(best))
    # 2. 残りの置き場所に、余っている同じ種類の駒を動かす（同じ持ち主＝同じ向きの駒、近い駒の順）
    moves = []
    for kind, promoted, x, y, yaw in rest:
        cands = [p for p in free if id(p) not in done and p.kind == kind]
        if not cands:
            raise ValueError("%s の駒が足りません" % kind)
        p = min(cands, key=lambda p: (_angle_diff(p.yaw, yaw) > math.radians(30), math.hypot(p.x - x, p.y - y)))
        done.add(id(p))
        moves.append((p, promoted, x, y, layout.surface_z(x, y), yaw))
    extra = [p for p in free if id(p) not in done]
    if extra:
        raise ValueError("局面にない駒があります: %s" % extra)
    return moves


def piece_at(pieces, x, y, tol=0.012):
    """(x, y) にある駒（隠している駒は除く）"""
    best, bd = None, tol
    for p in pieces:
        if p.z <= HIDDEN_Z / 2:
            continue
        d = math.hypot(p.x - x, p.y - y)
        if d <= bd:
            best, bd = p, d
    return best


def board_from_sfen(sfen):
    s = sfen.strip()
    if s.startswith("sfen "):
        s = s[5:]
    return Board.from_sfen(s)


def observe(pieces, layout, z_tol=0.002):
    """盤の上の駒を見て、SFEN の盤の部分を作る（盤面認識の代わり）。

    盤のマスの上に置かれている駒だけを数える（持ち上げている駒・駒台の駒は数えない）。
    持ち主は駒の向きで決める（ロボットの駒は layout.yaw(True) の向き）。
    """
    cells = [""] * 81
    for p in pieces:
        if p.z <= HIDDEN_Z / 2 or abs(p.z - BOARD_T) > z_tol:
            continue
        sq = layout.nearest_square(p.x, p.y)
        if sq is None:
            continue
        f, r = sq
        robots = _angle_diff(p.yaw, layout.yaw(True)) < math.pi / 2
        color = layout.robot_color if robots else -layout.robot_color
        ch = p.kind if color > 0 else p.kind.lower()
        cells[(r - 1) * 9 + (9 - f)] = ("+" if p.promoted else "") + ch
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
