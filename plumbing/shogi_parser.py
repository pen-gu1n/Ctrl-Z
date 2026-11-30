#!/usr/bin/env python3
"""
2. shogi_parser.py
将棋の指し手パーサー・9x9盤面トラッカー・トピック通信用JSON規格（ROS非依存）
単体実行すると、棋譜パースとJSON生成の動作確認ができます。
"""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
import json
import re
from typing import Dict, List, Optional, Tuple


@dataclass
class Piece:
    side: str          # "sente" or "gote"
    kind: str          # "P","L","N","S","G","B","R","K"
    promoted: bool = False


@dataclass
class ShogiMove:
    """トピック /shogi_move でやり取りする標準データ構造"""
    raw: str
    is_drop: bool = False
    drop_piece: Optional[str] = None
    src: Optional[Tuple[int, int]] = None
    dst: Tuple[int, int] = (5, 5)
    promote: bool = False
    captured_piece: Optional[str] = None
    captured_index: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, payload: str) -> Optional["ShogiMove"]:
        try:
            data = json.loads(payload)
            if not isinstance(data, dict) or "dst" not in data:
                return None
            src_raw = data.get("src")
            src = (int(src_raw[0]), int(src_raw[1])) if src_raw else None
            dst = (int(data["dst"][0]), int(data["dst"][1]))
            return cls(
                raw=str(data.get("raw", "")),
                is_drop=bool(data.get("is_drop", False)),
                drop_piece=data.get("drop_piece"),
                src=src,
                dst=dst,
                promote=bool(data.get("promote", False)),
                captured_piece=data.get("captured_piece"),
                captured_index=int(data.get("captured_index", 0)),
            )
        except Exception:
            return None


class ShogiBoardTracker:
    """9x9盤面の駒配置を追跡し、移動元逆算と駒取り自動判定を行う"""

    def __init__(self):
        self.grid: Dict[Tuple[int, int], Piece] = {}
        self.turn: str = "sente"
        self.last_dst: Optional[Tuple[int, int]] = None
        self.captured_count: int = 0
        self._history: List[Tuple[Dict[Tuple[int, int], Piece], str, Optional[Tuple[int, int]], int]] = []
        self.reset_hirate()

    def reset_hirate(self):
        self.grid.clear()
        self.turn = "sente"
        self.last_dst = None
        self.captured_count = 0
        self._history.clear()

        back_rank = ["L", "N", "S", "G", "K", "G", "S", "N", "L"]
        for i, k in enumerate(back_rank):
            f = 9 - i
            self.grid[(f, 1)] = Piece("gote", k, False)
            self.grid[(f, 9)] = Piece("sente", k, False)

        self.grid[(8, 2)] = Piece("gote", "R", False)
        self.grid[(2, 2)] = Piece("gote", "B", False)
        self.grid[(8, 8)] = Piece("sente", "B", False)
        self.grid[(2, 8)] = Piece("sente", "R", False)

        for f in range(1, 10):
            self.grid[(f, 3)] = Piece("gote", "P", False)
            self.grid[(f, 7)] = Piece("sente", "P", False)

    def undo(self) -> bool:
        if not self._history:
            return False
        self.grid, self.turn, self.last_dst, self.captured_count = self._history.pop()
        return True

    def apply_move(self, move: ShogiMove) -> ShogiMove:
        """盤面を進め、駒取り情報 (captured_piece / captured_index) を move に付与して返す"""
        self._history.append(
            (copy.deepcopy(self.grid), self.turn, self.last_dst, self.captured_count)
        )
        captured = self.grid.pop(move.dst, None)
        if captured is not None:
            move.captured_piece = captured.kind
            move.captured_index = self.captured_count
            self.captured_count += 1
        else:
            move.captured_piece = None

        if move.is_drop:
            self.grid[move.dst] = Piece(self.turn, move.drop_piece or "P", False)
        else:
            p = self.grid.pop(move.src, None) if move.src else None
            if p is None:
                p = Piece(self.turn, "P", move.promote)
            elif move.promote:
                p.promoted = True
            self.grid[move.dst] = p

        self.last_dst = move.dst
        self.turn = "gote" if self.turn == "sente" else "sente"
        return move

    def find_candidates(
        self, side: str, kind: str, promoted: bool, dst: Tuple[int, int]
    ) -> List[Tuple[int, int]]:
        return [
            sq for sq, p in self.grid.items()
            if p.side == side and p.kind == kind and p.promoted == promoted
            and self._can_reach(sq, dst, p)
        ]

    def _can_reach(self, src: Tuple[int, int], dst: Tuple[int, int], p: Piece) -> bool:
        if src == dst:
            return False
        sf, sr = src
        df, dr = dst
        sign = 1 if p.side == "sente" else -1
        vf, vr = (df - sf) * sign, (dr - sr) * sign
        gold = {(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (0, 1)}

        if p.kind == "P":
            return (vf, vr) in (gold if p.promoted else {(0, -1)})
        if p.kind == "N":
            return (vf, vr) in (gold if p.promoted else {(-1, -2), (1, -2)})
        if p.kind == "S":
            return (vf, vr) in (gold if p.promoted else {(-1, -1), (0, -1), (1, -1), (-1, 1), (1, 1)})
        if p.kind == "G":
            return (vf, vr) in gold
        if p.kind == "K":
            return max(abs(vf), abs(vr)) == 1
        if p.kind == "L":
            return (vf, vr) in gold if p.promoted else (vf == 0 and vr < 0 and self._clear(src, dst))
        if p.kind == "B":
            if abs(vf) == abs(vr) and self._clear(src, dst):
                return True
            return p.promoted and max(abs(vf), abs(vr)) == 1
        if p.kind == "R":
            if (vf == 0 or vr == 0) and self._clear(src, dst):
                return True
            return p.promoted and max(abs(vf), abs(vr)) == 1
        return False

    def _clear(self, src: Tuple[int, int], dst: Tuple[int, int]) -> bool:
        sf, sr = src
        df, dr = dst
        step_f = 0 if df == sf else (1 if df > sf else -1)
        step_r = 0 if dr == sr else (1 if dr > sr else -1)
        cf, cr = sf + step_f, sr + step_r
        while (cf, cr) != (df, dr):
            if (cf, cr) in self.grid:
                return False
            cf += step_f
            cr += step_r
        return True


class UniversalMoveParser:
    """USI (7g7f, P*5e) / 数字4桁 (7776) / 日本語棋譜 (76歩, 同歩, 22角成) を解析"""

    RANK_ALPHA = {ch: i + 1 for i, ch in enumerate("abcdefghi")}
    ZEN_FILE = str.maketrans("１２３４５６７８９", "123456789")
    KANJI_RANK = {
        "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
        "六": 6, "七": 7, "八": 8, "九": 9,
        "1": 1, "2": 2, "3": 3, "4": 4, "5": 5,
        "6": 6, "7": 7, "8": 8, "9": 9,
    }
    PIECE_KANJI = [
        ("成銀", ("S", True)), ("成桂", ("N", True)), ("成香", ("L", True)),
        ("龍", ("R", True)), ("竜", ("R", True)), ("馬", ("B", True)),
        ("全", ("S", True)), ("圭", ("N", True)), ("杏", ("L", True)),
        ("と", ("P", True)), ("玉", ("K", False)), ("王", ("K", False)),
        ("飛", ("R", False)), ("角", ("B", False)), ("金", ("G", False)),
        ("銀", ("S", False)), ("桂", ("N", False)), ("香", ("L", False)),
        ("歩", ("P", False)),
    ]

    RE_DROP = re.compile(r"\b([PLNSGBRK])\*([1-9])([a-i])\b")
    RE_USI = re.compile(r"\b([1-9])([a-i])([1-9])([a-i])(\+?)\b")
    RE_NUM4 = re.compile(r"\b([1-9])([1-9])([1-9])([1-9])([+=]?)\b")
    RE_JPN = re.compile(
        r"(同|[1-9１-９][1-9１-９一二三四五六七八九])\s*"
        r"(成銀|成桂|成香|龍|竜|馬|全|圭|杏|と|玉|王|飛|角|金|銀|桂|香|歩)"
        r"([右左直引寄上]*)(不成|成|打)?"
    )

    @classmethod
    def parse_stateless(cls, text: str) -> Optional[ShogiMove]:
        """盤面状態なしで解析できる形式 (JSON / USI / 数字4桁) のみパース（単体テスト用）"""
        s = text.strip()
        if not s:
            return None
        if s.startswith("{"):
            return ShogiMove.from_json(s)
        if "bestmove" in s:
            parts = s.split()
            idx = parts.index("bestmove")
            s = parts[idx + 1] if idx + 1 < len(parts) else ""

        m = cls.RE_DROP.search(s)
        if m:
            piece, f_str, r_ch = m.groups()
            return ShogiMove(raw=m.group(0), is_drop=True, drop_piece=piece.upper(), dst=(int(f_str), cls.RANK_ALPHA[r_ch]))

        m = cls.RE_USI.search(s)
        if m:
            sf, sr, df, dr, prom = m.groups()
            return ShogiMove(raw=m.group(0), src=(int(sf), cls.RANK_ALPHA[sr]), dst=(int(df), cls.RANK_ALPHA[dr]), promote=(prom == "+"))

        m = cls.RE_NUM4.search(s)
        if m:
            sf, sr, df, dr, suffix = m.groups()
            return ShogiMove(raw=m.group(0), src=(int(sf), int(sr)), dst=(int(df), int(dr)), promote=(suffix == "+"))

        return None

    @classmethod
    def parse(cls, text: str, board: ShogiBoardTracker) -> Optional[ShogiMove]:
        """盤面状態を使って日本語棋譜も含めた全形式をパース"""
        s = text.strip()
        if not s or s.startswith("|") or s.startswith("info "):
            return None
        if any(tok in s for tok in ("+---", "持駒", "消費時間", "入力例", "コマンド", "9 8 7")):
            return None

        stateless = cls.parse_stateless(s)
        if stateless is not None:
            return stateless

        m = cls.RE_JPN.search(s)
        if not m:
            return None

        pos_str, piece_str, rel_mod, action_mod = m.groups()
        if pos_str == "同":
            if board.last_dst is None:
                return None
            dst = board.last_dst
        else:
            norm = pos_str.translate(cls.ZEN_FILE)
            r_num = cls.KANJI_RANK.get(norm[1])
            if r_num is None:
                return None
            dst = (int(norm[0]), r_num)

        kind, already_promoted = "P", False
        for k_str, (k_code, is_prom) in cls.PIECE_KANJI:
            if piece_str == k_str:
                kind, already_promoted = k_code, is_prom
                break

        if action_mod == "打":
            return ShogiMove(raw=m.group(0), is_drop=True, drop_piece=kind, dst=dst)

        cands = board.find_candidates(board.turn, kind, already_promoted, dst)
        if not cands:
            return ShogiMove(raw=m.group(0), is_drop=True, drop_piece=kind, dst=dst)

        src = cls._select_candidate(cands, dst, rel_mod, board.turn)
        return ShogiMove(raw=m.group(0), is_drop=False, src=src, dst=dst, promote=(action_mod == "成"))

    @staticmethod
    def _select_candidate(
        cands: List[Tuple[int, int]], dst: Tuple[int, int], rel_mod: str, side: str
    ) -> Tuple[int, int]:
        if len(cands) == 1 or not rel_mod:
            return cands[0]
        sign = 1 if side == "sente" else -1
        df, dr = dst
        filtered = cands
        if "直" in rel_mod:
            filtered = [c for c in filtered if c[0] == df] or filtered
        if "右" in rel_mod:
            filtered = sorted(filtered, key=lambda c: c[0] * sign)[:1]
        if "左" in rel_mod:
            filtered = sorted(filtered, key=lambda c: -c[0] * sign)[:1]
        if "上" in rel_mod:
            filtered = [c for c in filtered if (dr - c[1]) * sign < 0] or filtered
        if "引" in rel_mod:
            filtered = [c for c in filtered if (dr - c[1]) * sign > 0] or filtered
        if "寄" in rel_mod:
            filtered = [c for c in filtered if c[1] == dr] or filtered
        return filtered[0]


if __name__ == "__main__":
    board = ShogiBoardTracker()
    for sample in ["76歩", "3四歩", "22角成", "同銀"]:
        mv = UniversalMoveParser.parse(sample, board)
        if mv:
            board.apply_move(mv)
            print(f"入力: {sample:6s} -> JSON: {mv.to_json()}")
