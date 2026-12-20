"""反復深化 α-β 探索。

PVS, 置換表（詰みの点数は手数で補正）, aspiration window, null move pruning,
reverse futility / futility pruning, 段階的な LMR, 王手延長, キラー手/history, 静止探索。
"""
import math
import random
import time

from .constants import VAL

MATE = 100000
MATE_THRESHOLD = MATE - 1000
INF = 10 ** 9
EXACT, LOWER, UPPER = 0, 1, 2
MAX_PLY = 128

# LMR の減らす深さ: LMR[深さ][何手目]
LMR = [[0] * 64 for _ in range(64)]
for _d in range(1, 64):
    for _n in range(1, 64):
        LMR[_d][_n] = int(0.5 + math.log(_d) * math.log(_n) / 2.2)


class Timeout(Exception):
    pass


class SearchResult:
    __slots__ = ("move", "score", "depth", "nodes", "elapsed", "pv")

    def __init__(self, move, score, depth, nodes, elapsed, pv):
        self.move, self.score, self.depth = move, score, depth
        self.nodes, self.elapsed, self.pv = nodes, elapsed, pv


def _to_tt(score, ply):
    if score >= MATE_THRESHOLD:
        return score + ply
    if score <= -MATE_THRESHOLD:
        return score - ply
    return score


def _from_tt(score, ply):
    if score >= MATE_THRESHOLD:
        return score - ply
    if score <= -MATE_THRESHOLD:
        return score + ply
    return score


class Engine:
    """model に NNUEModel を渡すとNNUEで評価する。None なら手書きの評価関数。"""

    def __init__(self, model=None):
        self.model = model
        self.tt = {}
        self.stop = False

    def new_game(self):
        self.tt.clear()

    def think(self, pos, time_limit=3.0, max_depth=64, noise=0, seen=None, on_iter=None):
        """pos の手番側の最善手を探す。score は手番側から見た値。

        seen: 対局でこれまでに現れた局面のハッシュ（同一局面への合流を引き分け扱いにする）
        on_iter: 1つの深さを読み終えるたびに SearchResult を受け取る関数
        self.stop = True にすると、その時点の最善手を返して止まる。
        """
        self.stop = False
        self.pos = pos.copy()
        if self.model is not None:
            self.pos.attach_nnue(self.model)
        self.t0 = time.time()
        self.deadline = self.t0 + time_limit
        self.nodes = 0
        self.noise = noise
        self.killers = [[None, None] for _ in range(MAX_PLY + 2)]
        self.hist = {}
        self.seen = set(seen or ())
        self.seen.discard(pos.hash)
        if len(self.tt) > 1_500_000:
            self.tt.clear()
        root = self.pos.legal_moves()
        if not root:
            return SearchResult(None, -MATE, 0, 0, 0.0, [])
        if len(root) == 1:
            return SearchResult(root[0], None, 0, 0, 0.0, [root[0]])
        self._order(root, None, 0)
        best, best_sc, depth_done, pv = root[0], 0, 0, [root[0]]
        max_depth = min(max_depth, MAX_PLY - 8)
        for d in range(1, max_depth + 1):
            self.iter_best = None
            try:
                sc, mv = self._aspiration(d, root, best_sc)
            except Timeout:
                if self.iter_best is not None and self.iter_best != best:
                    best = self.iter_best
                    pv = [best]
                break
            best, best_sc, depth_done = mv, sc, d
            root.remove(mv)
            root.insert(0, mv)
            pv = self._pv(mv, d)
            if on_iter:
                on_iter(SearchResult(best, sc, d, self.nodes, time.time() - self.t0, pv))
            if abs(sc) >= MATE_THRESHOLD and d >= 3:
                break
            if time.time() - self.t0 > time_limit * 0.45:
                break
        return SearchResult(best, best_sc, depth_done, self.nodes, time.time() - self.t0, pv)

    def _aspiration(self, depth, root, prev):
        if depth < 4 or abs(prev) >= MATE_THRESHOLD:
            return self._root(depth, root, -INF, INF)
        delta = 60
        alpha, beta = prev - delta, prev + delta
        while True:
            sc, mv = self._root(depth, root, alpha, beta)
            if sc <= alpha:
                alpha = max(-INF, sc - delta)
            elif sc >= beta:
                beta = min(INF, sc + delta)
            else:
                return sc, mv
            delta *= 3
            if delta > 2000:
                alpha, beta = -INF, INF

    def _pv(self, first, depth):
        pos = self.pos
        pv, made = [first], [first]
        pos.make(first)
        for _ in range(depth - 1):
            e = self.tt.get(pos.hash)
            if not e or e[3] is None:
                break
            m = e[3]
            if m not in pos.gen(False, False):
                break
            pos.make(m)
            if not pos.legal_after(m):
                pos.unmake(m)
                break
            pv.append(m)
            made.append(m)
        for m in reversed(made):
            pos.unmake(m)
        return pv

    def _eval(self):
        v = self.pos.evaluate()
        if self.noise:
            v += random.randint(-self.noise, self.noise)
        return v

    def _order(self, moves, ttm, ply):
        b = self.pos.b
        k0, k1 = self.killers[ply] if ply <= MAX_PLY else (None, None)
        hist = self.hist

        def key(m):
            if m == ttm:
                return 100_000_000
            f, t, pr, d = m
            cap = b[t]
            if cap:
                att = VAL[abs(b[f])] if f >= 0 else 0
                return 1_000_000 + VAL[abs(cap)] * 16 - att + pr * 1000
            if pr:
                return 900_000
            if m == k0:
                return 800_000
            if m == k1:
                return 700_000
            return hist.get(m, 0)

        moves.sort(key=key, reverse=True)

    def _check_time(self):
        if self.stop or time.time() > self.deadline:
            raise Timeout

    def _root(self, depth, moves, alpha, beta):
        pos = self.pos
        best, best_sc = None, -INF
        self.seen.add(pos.hash)
        try:
            for i, m in enumerate(moves):
                pos.make(m)
                if i == 0:
                    sc = -self._ab(depth - 1, -beta, -alpha, 1, True)
                else:
                    sc = -self._ab(depth - 1, -alpha - 1, -alpha, 1, True)
                    if alpha < sc < beta:
                        sc = -self._ab(depth - 1, -beta, -alpha, 1, True)
                pos.unmake(m)
                if sc > best_sc:
                    best_sc, best = sc, m
                if sc > alpha:
                    alpha = sc
                    self.iter_best = m
                    if alpha >= beta:
                        break
        except Timeout:
            self.pos = None
            raise
        self.seen.discard(pos.hash)
        return best_sc, best

    def _ab(self, depth, alpha, beta, ply, can_null):
        self.nodes += 1
        if not (self.nodes & 1023):
            self._check_time()
        pos = self.pos
        h = pos.hash
        if h in self.seen:
            return 0
        s = pos.side
        in_chk = pos.attacked(pos.king[0 if s > 0 else 1], -s)
        if in_chk and ply < MAX_PLY - 10:
            depth += 1  # 王手延長
        if depth <= 0:
            return self._qs(alpha, beta, ply, 0)
        if ply >= MAX_PLY:
            return self._eval()
        # 詰みの距離で枠を狭める
        alpha = max(alpha, -MATE + ply)
        beta = min(beta, MATE - ply - 1)
        if alpha >= beta:
            return alpha
        pv_node = beta - alpha > 1
        ttm = None
        e = self.tt.get(h)
        if e:
            ed, es, ef, ttm = e
            es = _from_tt(es, ply)
            if not pv_node and ed >= depth and (
                    ef == EXACT or (ef == LOWER and es >= beta) or (ef == UPPER and es <= alpha)):
                return es

        static = None
        if not in_chk and not pv_node:
            static = self._eval()
            if e and e[2] != UPPER and _from_tt(e[1], ply) > static and abs(e[1]) < MATE_THRESHOLD:
                static = e[1]
            # reverse futility: 浅い深さで大きく勝っていれば、指さなくても beta を超える
            if depth <= 4 and static - 110 * depth >= beta and abs(beta) < MATE_THRESHOLD:
                return static
            # null move: パスしても beta を超えるなら、普通に指せばもっと良いはず
            if can_null and depth >= 3 and static >= beta and abs(beta) < MATE_THRESHOLD:
                r = 3 + depth // 4 + min(2, (static - beta) // 300)
                pos.make_null()
                self.seen.add(h)
                sc = -self._ab(depth - 1 - r, -beta, -beta + 1, ply + 1, False)
                self.seen.discard(h)
                pos.unmake_null()
                if sc >= beta:
                    return beta if sc >= MATE_THRESHOLD else sc

        moves = pos.gen(False, True)
        self._order(moves, ttm, ply)
        self.seen.add(h)
        b = pos.b
        best, bm, n, a0 = -INF, None, 0, alpha
        futile = (static is not None and depth <= 2 and static + 150 + 200 * depth <= alpha)
        quiets = []
        for m in moves:
            quiet = not m[2] and not b[m[1]]
            pos.make(m)
            if not pos.legal_after(m):
                pos.unmake(m)
                continue
            n += 1
            if quiet and n > 1 and not in_chk:
                gives_chk = pos.attacked(pos.king[0 if pos.side > 0 else 1], -pos.side)
                if not gives_chk:
                    # futility: 浅い深さで評価値が alpha に届きそうにない静かな手は読まない
                    if futile:
                        pos.unmake(m)
                        continue
                    # late move pruning: 浅い深さでは後ろの方の静かな手を読まない
                    if not pv_node and depth <= 3 and n > 6 + 5 * depth * depth:
                        pos.unmake(m)
                        continue
            else:
                gives_chk = False
            if n == 1:
                sc = -self._ab(depth - 1, -beta, -alpha, ply + 1, True)
            else:
                red = 0
                if depth >= 3 and quiet and not in_chk and not gives_chk and n > 2:
                    red = LMR[min(depth, 63)][min(n, 63)]
                    if pv_node:
                        red -= 1
                    if m == self.killers[ply][0] or m == self.killers[ply][1]:
                        red -= 1
                    red = max(0, min(red, depth - 2))
                sc = -self._ab(depth - 1 - red, -alpha - 1, -alpha, ply + 1, True)
                if sc > alpha and red:
                    sc = -self._ab(depth - 1, -alpha - 1, -alpha, ply + 1, True)
                if alpha < sc < beta:
                    sc = -self._ab(depth - 1, -beta, -alpha, ply + 1, True)
            pos.unmake(m)
            if sc > best:
                best, bm = sc, m
            if sc > alpha:
                alpha = sc
                if alpha >= beta:
                    if quiet:
                        k = self.killers[ply]
                        if k[0] != m:
                            k[1], k[0] = k[0], m
                        hist = self.hist
                        hist[m] = hist.get(m, 0) + depth * depth
                        for q in quiets:
                            hist[q] = hist.get(q, 0) - depth * depth
                    break
            if quiet:
                quiets.append(m)
        self.seen.discard(h)
        if n == 0:
            if in_chk or not moves:
                return -MATE + ply
            # 指せる手はあるが全部枝刈りした（詰みではない）
            return static if static is not None else self._eval()
        if best == -INF:
            best = alpha
        flag = LOWER if best >= beta else (UPPER if best <= a0 else EXACT)
        self.tt[h] = (depth, _to_tt(best, ply), flag, bm)
        return best

    def _qs(self, alpha, beta, ply, qd):
        self.nodes += 1
        if not (self.nodes & 1023):
            self._check_time()
        pos = self.pos
        stand = self._eval()
        if stand >= beta:
            return stand
        if stand > alpha:
            alpha = stand
        if qd >= 6 or ply >= MAX_PLY:
            return stand
        moves = pos.gen(True, True)
        self._order(moves, None, min(ply, MAX_PLY))
        b = pos.b
        for m in moves:
            cap = b[m[1]]
            capv = VAL[abs(cap)]
            if not m[2] and stand + capv + 200 < alpha:
                continue
            # 安い駒を取るために高い駒で、守られたマスへ行く手は読まない（簡易SEE）
            if not m[2] and VAL[abs(b[m[0]])] > capv + 50 and pos.attacked(m[1], -pos.side):
                continue
            pos.make(m)
            if not pos.legal_after(m):
                pos.unmake(m)
                continue
            sc = -self._qs(-beta, -alpha, ply + 1, qd + 1)
            pos.unmake(m)
            if sc > stand:
                stand = sc
            if sc > alpha:
                alpha = sc
                if alpha >= beta:
                    break
        return stand
