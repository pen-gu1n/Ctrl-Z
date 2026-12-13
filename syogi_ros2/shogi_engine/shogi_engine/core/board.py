"""局面・合法手生成・手書きの評価関数。

指し手は (from, to, promote, drop_type) のタプル。打つ手は from = -1。
NNUEを使うときは attach_nnue() でアキュムレータを付け、make/unmake のたびに差分更新する。
"""
from .constants import (
    FU, KE, KI, GI, KA, HI, OU, UM, RY, PROMOTE, BASE, VAL, HVAL,
    SFEN_P, SFEN_C, START_SFEN, STEPS, RAYS, RAY8, ATK_ADJ, ATK_FAR, KN_SRC,
    Z_P, Z_H, Z_SIDE,
)
from .features import BF, HF


class Board:
    def __init__(self):
        self.b = [0] * 81
        self.hand = [[0] * 9, [0] * 9]
        self.side = 1
        self.king = [-1, -1]
        self.hash = 0
        self.mat = 0
        self.stack = []
        self.acc = None

    # ---- 生成・変換 ----
    @staticmethod
    def from_sfen(sfen):
        if sfen.strip() in ("startpos", ""):
            sfen = START_SFEN
        p = Board()
        parts = sfen.split()
        rows = parts[0].split("/")
        if len(rows) != 9:
            raise ValueError("SFENの盤面は9段必要です: %r" % sfen)
        for r, row in enumerate(rows):
            c, promo = 0, False
            for ch in row:
                if ch == "+":
                    promo = True
                elif ch.isdigit():
                    c += int(ch)
                else:
                    if ch.upper() not in SFEN_P or c > 8:
                        raise ValueError("SFENの盤面が不正です: %r" % sfen)
                    t = SFEN_P[ch.upper()]
                    if promo:
                        t = PROMOTE[t]
                        promo = False
                    p.b[r * 9 + c] = t if ch.isupper() else -t
                    c += 1
            if c != 9:
                raise ValueError("SFENの段の長さが不正です: %r" % sfen)
        p.side = 1 if len(parts) < 2 or parts[1] == "b" else -1
        if len(parts) >= 3 and parts[2] != "-":
            n = ""
            for ch in parts[2]:
                if ch.isdigit():
                    n += ch
                else:
                    p.hand[0 if ch.isupper() else 1][SFEN_P[ch.upper()]] += int(n) if n else 1
                    n = ""
        p.recompute()
        return p

    def to_sfen(self, ply=1):
        rows = []
        for r in range(9):
            s, empty = "", 0
            for c in range(9):
                x = self.b[r * 9 + c]
                if not x:
                    empty += 1
                    continue
                if empty:
                    s += str(empty)
                    empty = 0
                t = abs(x)
                ch = ("+" + SFEN_C[BASE[t]]) if t > 8 else SFEN_C[t]
                s += ch if x > 0 else ch.lower()
            if empty:
                s += str(empty)
            rows.append(s)
        hand = ""
        for si in (0, 1):
            for t in (7, 6, 5, 4, 3, 2, 1):
                n = self.hand[si][t]
                if n:
                    ch = SFEN_C[t] if si == 0 else SFEN_C[t].lower()
                    hand += (str(n) if n > 1 else "") + ch
        return "%s %s %s %d" % ("/".join(rows), "b" if self.side > 0 else "w", hand or "-", ply)

    def recompute(self):
        self.hash, self.mat = 0, 0
        self.king = [-1, -1]
        for sq, x in enumerate(self.b):
            if x:
                self.hash ^= Z_P[(x + 16) * 81 + sq]
                self.mat += VAL[x] if x > 0 else -VAL[-x]
                if x == OU:
                    self.king[0] = sq
                elif x == -OU:
                    self.king[1] = sq
        for si in (0, 1):
            for t in range(1, 8):
                n = self.hand[si][t]
                self.hash ^= Z_H[(si * 9 + t) * 20 + n]
                self.mat += (HVAL[t] * n) if si == 0 else -(HVAL[t] * n)
        if self.side < 0:
            self.hash ^= Z_SIDE

    def copy(self):
        """盤面だけを複製する（NNUEのアキュムレータは引き継がない）"""
        p = Board()
        p.b = self.b[:]
        p.hand = [self.hand[0][:], self.hand[1][:]]
        p.side, p.king, p.hash, p.mat = self.side, self.king[:], self.hash, self.mat
        return p

    def attach_nnue(self, model):
        from .nnue import Accumulator
        self.acc = Accumulator(model, self)

    # ---- 指す・戻す ----
    def make(self, m):
        f, t, pr, d = m
        b, s = self.b, self.side
        si = 0 if s > 0 else 1
        H = self.hand[si]
        acc = self.acc
        if f < 0:
            p = d * s
            b[t] = p
            n = H[d]
            self.hash ^= Z_P[(p + 16) * 81 + t] ^ Z_H[(si * 9 + d) * 20 + n] ^ Z_H[(si * 9 + d) * 20 + n - 1]
            H[d] = n - 1
            self.mat += s * (VAL[d] - HVAL[d])
            self.stack.append(0)
            if acc is not None:
                i = (p + 16) * 81 + t
                h0, h1 = HF[0][si][d][n], HF[1][si][d][n]
                acc.push((BF[0][i],), (h0,) if h0 >= 0 else (),
                         (BF[1][i],), (h1,) if h1 >= 0 else ())
        else:
            p = b[f]
            cap = b[t]
            b[f] = 0
            self.hash ^= Z_P[(p + 16) * 81 + f]
            ap = p if p > 0 else -p
            if pr:
                np_ = PROMOTE[ap] * s
                self.mat += s * (VAL[PROMOTE[ap]] - VAL[ap])
            else:
                np_ = p
            if acc is not None:
                i_from = (p + 16) * 81 + f
                i_to = (np_ + 16) * 81 + t
                add0, rem0 = [BF[0][i_to]], [BF[0][i_from]]
                add1, rem1 = [BF[1][i_to]], [BF[1][i_from]]
            if cap:
                self.hash ^= Z_P[(cap + 16) * 81 + t]
                ac = cap if cap > 0 else -cap
                ct = BASE[ac]
                n = H[ct]
                self.hash ^= Z_H[(si * 9 + ct) * 20 + n] ^ Z_H[(si * 9 + ct) * 20 + n + 1]
                H[ct] = n + 1
                self.mat += s * (VAL[ac] + HVAL[ct])
                if acc is not None:
                    i_cap = (cap + 16) * 81 + t
                    rem0.append(BF[0][i_cap])
                    rem1.append(BF[1][i_cap])
                    h0, h1 = HF[0][si][ct][n + 1], HF[1][si][ct][n + 1]
                    if h0 >= 0:
                        add0.append(h0)
                        add1.append(h1)
            b[t] = np_
            self.hash ^= Z_P[(np_ + 16) * 81 + t]
            if ap == OU:
                self.king[si] = t
            self.stack.append(cap)
            if acc is not None:
                acc.push(add0, rem0, add1, rem1)
        self.side = -s
        self.hash ^= Z_SIDE

    def unmake(self, m):
        cap = self.stack.pop()
        if self.acc is not None:
            self.acc.pop()
        self.side = -self.side
        self.hash ^= Z_SIDE
        f, t, pr, d = m
        b, s = self.b, self.side
        si = 0 if s > 0 else 1
        H = self.hand[si]
        if f < 0:
            p = d * s
            b[t] = 0
            n = H[d]
            self.hash ^= Z_P[(p + 16) * 81 + t] ^ Z_H[(si * 9 + d) * 20 + n] ^ Z_H[(si * 9 + d) * 20 + n + 1]
            H[d] = n + 1
            self.mat -= s * (VAL[d] - HVAL[d])
        else:
            np_ = b[t]
            anp = np_ if np_ > 0 else -np_
            self.hash ^= Z_P[(np_ + 16) * 81 + t]
            if pr:
                op = BASE[anp] * s
                self.mat -= s * (VAL[anp] - VAL[BASE[anp]])
            else:
                op = np_
            b[f] = op
            self.hash ^= Z_P[(op + 16) * 81 + f]
            b[t] = cap
            if cap:
                self.hash ^= Z_P[(cap + 16) * 81 + t]
                ac = cap if cap > 0 else -cap
                ct = BASE[ac]
                n = H[ct]
                self.hash ^= Z_H[(si * 9 + ct) * 20 + n] ^ Z_H[(si * 9 + ct) * 20 + n - 1]
                H[ct] = n - 1
                self.mat -= s * (VAL[ac] + HVAL[ct])
            if (op if op > 0 else -op) == OU:
                self.king[si] = f

    def make_null(self):
        """パス（null move）。探索の枝刈り専用で、王手されていない局面でだけ使う。"""
        if self.acc is not None:
            self.acc.push_null()
        self.side = -self.side
        self.hash ^= Z_SIDE

    def unmake_null(self):
        if self.acc is not None:
            self.acc.pop()
        self.side = -self.side
        self.hash ^= Z_SIDE

    # ---- 利き・王手 ----
    def attacked(self, sq, by):
        """マスsqに手番byの駒が利いているか"""
        if sq < 0:
            return False
        b = self.b
        bsi = 0 if by > 0 else 1
        adj, far = ATK_ADJ[bsi], ATK_FAR[bsi]
        rays = RAY8[sq]
        for k in range(8):
            ray = rays[k]
            if not ray:
                continue
            x = b[ray[0]]
            if x:
                if x * by > 0 and (x if x > 0 else -x) in adj[k]:
                    return True
                continue
            fk = far[k]
            for i in range(1, len(ray)):
                x = b[ray[i]]
                if x:
                    if x * by > 0 and (x if x > 0 else -x) in fk:
                        return True
                    break
        ke = KE * by
        for s2 in KN_SRC[bsi][sq]:
            if b[s2] == ke:
                return True
        return False

    def in_check(self):
        return self.attacked(self.king[0 if self.side > 0 else 1], -self.side)

    # ---- 指し手生成 ----
    def gen(self, captures_only=False, ai=False):
        """疑似合法手（自玉の王手放置チェック前）。ai=True のとき歩・角・飛の不成を省く。"""
        b, s = self.b, self.side
        si = 0 if s > 0 else 1
        out = []
        app = out.append
        ST, RY_ = STEPS[si], RAYS[si]
        add_promo = self._add_promo
        for sq in range(81):
            p = b[sq] * s
            if p <= 0:
                continue
            fr = sq // 9
            prom = PROMOTE[p]
            for t in ST[p][sq]:
                x = b[t]
                if x * s > 0 or (captures_only and not x):
                    continue
                if prom:
                    add_promo(out, sq, t, p, fr, si, ai)
                else:
                    app((sq, t, 0, 0))
            for ray in RY_[p][sq]:
                for t in ray:
                    x = b[t]
                    if x * s > 0:
                        break
                    if not captures_only or x:
                        if prom:
                            add_promo(out, sq, t, p, fr, si, ai)
                        else:
                            app((sq, t, 0, 0))
                    if x:
                        break
        if not captures_only:
            H = self.hand[si]
            types = [t for t in (7, 6, 5, 4, 3, 2, 1) if H[t]]
            if types:
                fu = FU * s
                fu_cols = {sq % 9 for sq in range(81) if b[sq] == fu}
                empties = [sq for sq in range(81) if not b[sq]]
                for t in types:
                    for d in empties:
                        r = d // 9
                        rel = r if si == 0 else 8 - r
                        if t <= 2 and rel == 0:
                            continue
                        if t == 3 and rel <= 1:
                            continue
                        if t == 1 and (d % 9) in fu_cols:
                            continue
                        app((-1, d, 0, t))
        return out

    @staticmethod
    def _add_promo(out, f, t, p, fr, si, ai):
        tr = t // 9
        if (fr <= 2 or tr <= 2) if si == 0 else (fr >= 6 or tr >= 6):
            out.append((f, t, 1, 0))
            rel = tr if si == 0 else 8 - tr
            if (p == 1 or p == 2) and rel == 0:
                return
            if p == KE and rel <= 1:
                return
            if ai and (p == FU or p == KA or p == HI):
                return
        out.append((f, t, 0, 0))

    def has_legal(self):
        si = 0 if self.side > 0 else 1
        for m in self.gen(False, True):
            self.make(m)
            ok = not self.attacked(self.king[si], self.side)
            self.unmake(m)
            if ok:
                return True
        return False

    def legal_after(self, m):
        """make(m) 直後に呼ぶ。王手放置と打ち歩詰めを判定。"""
        mover = -self.side
        msi = 0 if mover > 0 else 1
        if self.attacked(self.king[msi], self.side):
            return False
        if m[0] < 0 and m[3] == FU:
            ek = self.king[msi ^ 1]
            if ek == m[1] + (-9 if mover > 0 else 9) and not self.has_legal():
                return False
        return True

    def legal_moves(self):
        out = []
        for m in self.gen(False, False):
            self.make(m)
            if self.legal_after(m):
                out.append(m)
            self.unmake(m)
        return out

    # ---- 評価 ----
    def evaluate(self):
        """手番側から見た評価値。NNUEが付いていればNNUE、なければ手書きの評価関数。"""
        if self.acc is not None:
            return self.acc.evaluate(self.side)
        return self.evaluate_handcrafted()

    def evaluate_handcrafted(self):
        sc = self.mat + self._king_safety(0) - self._king_safety(1)
        return sc if self.side > 0 else -sc

    def _king_safety(self, si):
        b = self.b
        s = 1 if si == 0 else -1
        k = self.king[si]
        if k < 0:
            return 0
        kr, kc = divmod(k, 9)
        v = 0
        for dr in (-2, -1, 0, 1, 2):
            r = kr + dr
            if r < 0 or r > 8:
                continue
            for dc in (-2, -1, 0, 1, 2):
                c = kc + dc
                if c < 0 or c > 8 or (dr == 0 and dc == 0):
                    continue
                x = b[r * 9 + c]
                if not x:
                    continue
                near = -1 <= dr <= 1 and -1 <= dc <= 1
                t = x * s
                if t > 0:
                    if t == KI or t == GI or 9 <= t <= 12:
                        v += 30 if near else 14
                else:
                    et = -t
                    if et != OU:
                        v -= 42 if near else 18
                    if et in (RY, UM, HI, KA):
                        v -= 30 if near else 14
        rel = kr if si == 0 else 8 - kr
        v += 30 if rel >= 7 else (0 if rel == 6 else -(6 - rel) * 30)
        eh = self.hand[si ^ 1]
        v -= (eh[KI] + eh[GI]) * 10 + (eh[HI] + eh[KA]) * 14
        return v
