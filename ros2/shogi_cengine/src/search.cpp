#include "search.hpp"

#include <algorithm>
#include <climits>
#include <cmath>
#include <cstring>

namespace shogi {

namespace {

int LMR_T[64][64];
constexpr int16_t NO_EVAL = INT16_MIN;
constexpr int GOOD_CAP = 2000000;
enum { F_NONE = 0, F_UPPER = 1, F_LOWER = 2, F_EXACT = 3 };

struct LmrInit {
    LmrInit() {
        for (int d = 0; d < 64; d++)
            for (int n = 0; n < 64; n++)
                LMR_T[d][n] = (d && n) ? int(0.6 + std::log(d) * std::log(n) / 2.0) : 0;
    }
} lmr_init;

int to_tt(int s, int ply) {
    if (s >= MATE_THRESHOLD) return s + ply;
    if (s <= -MATE_THRESHOLD) return s - ply;
    return s;
}
int from_tt(int s, int ply) {
    if (s >= MATE_THRESHOLD) return s - ply;
    if (s <= -MATE_THRESHOLD) return s + ply;
    return s;
}
inline int iabs(int x) { return x < 0 ? -x : x; }

}  // namespace

// ───────────── 置換表 ─────────────
void TT::resize(size_t mb) {
    size_t n = std::max<size_t>(mb, 1) * 1024 * 1024 / sizeof(TTEntry), p = 2;
    while (p * 2 <= n) p *= 2;
    t_.assign(p, TTEntry{});
    mask_ = p - 1;
}

void TT::clear() { std::fill(t_.begin(), t_.end(), TTEntry{}); }

TTEntry* TT::probe(uint64_t key, bool& found) {
    TTEntry* e = &t_[key & mask_ & ~size_t(1)];
    uint32_t k = (uint32_t)(key >> 32);
    for (int j = 0; j < 2; j++)
        if (e[j].key == k && e[j].depth) {
            found = true;
            return &e[j];
        }
    found = false;
    auto worth = [&](const TTEntry& x) { return int(x.depth) - 4 * ((gen_ - (x.flag_gen >> 2)) & 63); };
    return worth(e[0]) <= worth(e[1]) ? &e[0] : &e[1];
}

void TT::store(TTEntry* e, uint64_t key, Move m, int score, int eval, int depth, int flag) {
    uint32_t k = (uint32_t)(key >> 32);
    if (m != MOVE_NONE || e->key != k) e->move = m;
    e->key = k;
    e->score = score;
    e->eval = (int16_t)eval;
    e->depth = (uint8_t)std::min(std::max(depth, 1), 255);
    e->flag_gen = (uint8_t)(flag | gen_ << 2);
}

int TT::hashfull() const {
    int c = 0, n = (int)std::min<size_t>(1000, t_.size());
    for (int i = 0; i < n; i++)
        if (t_[i].depth && (t_[i].flag_gen >> 2) == gen_) c++;
    return n ? c * 1000 / n : 0;
}

// ───────────── 探索 ─────────────
Searcher::Searcher(TT* tt) : tt_(tt) { new_game(); }

void Searcher::new_game() {
    std::memset(hist_, 0, sizeof(hist_));
    std::memset(counter_, 0, sizeof(counter_));
}

int64_t Searcher::elapsed() const {
    return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0_).count();
}

void Searcher::check_time() {
    if (stopp_->load(std::memory_order_relaxed) || (lim_.time_ms && elapsed() >= lim_.time_ms) ||
        (lim_.nodes && nodes() >= lim_.nodes))
        aborted_ = true;
}

int Searcher::eval() {
    int v;
    if (model_) {
        // 上位48ビットに局面の照合用ハッシュ、下位16ビットに評価値を詰める
        uint64_t& e = ecache_[pos_.hash & (EVAL_CACHE - 1)];
        if (e && (e >> 16) == (pos_.hash >> 16)) {
            v = int(int16_t(e & 0xffff));
        } else {
            v = std::max(-32000, std::min(32000, acc_.evaluate(pos_.side)));
            e = (pos_.hash >> 16) << 16 | uint16_t(int16_t(v));
        }
    } else {
        v = pos_.evaluate_handcrafted();
    }
    if (noise) {
        rng_ ^= rng_ << 13;
        rng_ ^= rng_ >> 17;
        rng_ ^= rng_ << 5;
        v += int(rng_ % (2 * noise + 1)) - noise;
    }
    return std::max(-30000, std::min(30000, v));
}

void Searcher::do_move(Move m, int ply) {
    pos_.make(m);
    if (model_) acc_.push(pos_.dirty);
    move_stack_[ply] = m;
    hash_stack_[ply + 1] = pos_.hash;
}

void Searcher::undo_move(Move m) {
    pos_.unmake(m);
    if (model_) acc_.pop();
}

int Searcher::repetition(int ply, bool in_chk) const {
    uint64_t h = hash_stack_[ply];
    for (int i = ply - 2; i >= 0; i -= 2) {
        if (hash_stack_[i] != h) continue;
        bool opp_checks = true, we_check = true;
        for (int j = i + 2; j <= ply; j += 2)
            if (!(j == ply ? in_chk : chk_stack_[j])) opp_checks = false;
        for (int j = i + 1; j < ply; j += 2)
            if (!chk_stack_[j]) we_check = false;
        if (opp_checks) return 2;
        if (we_check) return 3;
        return 1;
    }
    return game_seen_.count(h) ? 1 : 0;
}

Move Searcher::mate1() {
    int us = pos_.side, ek = pos_.king[us > 0 ? 1 : 0];
    if (ek < 0) return MOVE_NONE;
    int er = ek / 9, ec = ek % 9;
    MoveList ml;
    pos_.gen(ml, false, true);
    for (Move m : ml) {
        int to = m_to(m), dist = std::max(iabs(to / 9 - er), iabs(to % 9 - ec));
        int pt;
        if (m_is_drop(m)) {
            pt = m_drop(m);
            if (pt == FU) continue;  // 打ち歩詰めは反則
        } else {
            pt = iabs(pos_.b[m_from(m)]);
            if (m_promo(m)) pt = PROMOTE[pt];
        }
        bool slider = pt == KY || pt == KA || pt == HI || pt == UM || pt == RY;
        if (dist > 2 && !slider) continue;
        if (!pos_.gives_check(m)) continue;
        pos_.make(m);
        bool mate = pos_.legal_after(m) && pos_.in_check() && !pos_.has_legal();
        pos_.unmake(m);
        if (mate) return m;
    }
    return MOVE_NONE;
}

void Searcher::order(MoveList& ml, int* sc, Move ttm, int ply, bool qs) {
    int si = pos_.side > 0 ? 0 : 1;
    Move k0 = killers_[ply][0], k1 = killers_[ply][1];
    Move prev = ply > 0 ? move_stack_[ply - 1] : MOVE_NONE;
    Move cm = (prev != MOVE_NONE && prev != MOVE_NULL) ? counter_[from_idx(prev)][m_to(prev)] : MOVE_NONE;
    for (int i = 0; i < ml.n; i++) {
        Move m = ml.m[i];
        int s;
        int cap = m_is_drop(m) ? 0 : iabs(pos_.b[m_to(m)]);
        if (m == ttm) {
            s = 100000000;
        } else if (cap || m_promo(m)) {
            int att = m_is_drop(m) ? 0 : VAL[iabs(pos_.b[m_from(m)])];
            // SEE は手を取り出すときに調べる（GOOD_CAP の印を付けておく）
            s = VAL[cap] * 16 - att + (m_promo(m) ? 800 : 0) + (qs ? 0 : GOOD_CAP);
        } else if (m == k0) {
            s = 1000000;
        } else if (m == k1) {
            s = 900000;
        } else if (m == cm) {
            s = 800000;
        } else {
            s = hist_[si][from_idx(m)][m_to(m)];
        }
        sc[i] = s;
    }
}

static inline void pick(MoveList& ml, int* sc, int i) {
    // 最初の数手は選択ソート、それ以降は残りをまとめて並べる
    if (i == 6 && ml.n - i > 8) {
        int idx[1024];
        Move tmp[1024];
        int ts[1024];
        int k = ml.n - i;
        for (int j = 0; j < k; j++) idx[j] = i + j;
        std::stable_sort(idx, idx + k, [&](int a, int b) { return sc[a] > sc[b]; });
        for (int j = 0; j < k; j++) { tmp[j] = ml.m[idx[j]]; ts[j] = sc[idx[j]]; }
        for (int j = 0; j < k; j++) { ml.m[i + j] = tmp[j]; sc[i + j] = ts[j]; }
        return;
    }
    if (i > 6 && ml.n - 6 > 8) return;
    int b = i;
    for (int j = i + 1; j < ml.n; j++)
        if (sc[j] > sc[b]) b = j;
    if (b != i) {
        std::swap(ml.m[i], ml.m[b]);
        std::swap(sc[i], sc[b]);
    }
}

void Searcher::update_history(Move best, const Move* quiets, int nq, int depth, int ply) {
    int si = pos_.side > 0 ? 0 : 1;
    int bonus = std::min(16 * depth * depth, 1600);
    auto upd = [&](Move m, int b) {
        int& h = hist_[si][from_idx(m)][m_to(m)];
        h += b - h * iabs(b) / 16384;
    };
    upd(best, bonus);
    for (int i = 0; i < nq; i++) upd(quiets[i], -bonus);
    if (killers_[ply][0] != best) {
        killers_[ply][1] = killers_[ply][0];
        killers_[ply][0] = best;
    }
    Move prev = ply > 0 ? move_stack_[ply - 1] : MOVE_NONE;
    if (prev != MOVE_NONE && prev != MOVE_NULL) counter_[from_idx(prev)][m_to(prev)] = best;
}

int Searcher::qsearch(int alpha, int beta, int ply, int qd) {
    pv_len_[ply] = ply;
    if (aborted_) return 0;
    if ((inc_nodes() & 1023) == 0) check_time();
    if (aborted_) return 0;
    if (ply > seldepth_) seldepth_ = ply;
    bool in_chk = pos_.in_check();
    chk_stack_[ply] = in_chk;
    if (ply >= MAX_PLY) return in_chk ? 0 : eval();
    int best, stand = 0;
    MoveList ml;
    if (in_chk) {
        if (qd >= 16) return eval();
        best = -MATE + ply;
        pos_.gen(ml, false, true);
    } else {
        stand = eval();
        if (stand >= beta) return stand;
        if (stand > alpha) alpha = stand;
        best = stand;
        if (qd >= 10) return stand;
        pos_.gen(ml, true, true);
    }
    int sc[1024];
    order(ml, sc, MOVE_NONE, ply, true);
    int legal = 0;
    for (int i = 0; i < ml.n; i++) {
        pick(ml, sc, i);
        Move m = ml.m[i];
        if (!in_chk) {
            int cap = m_is_drop(m) ? 0 : iabs(pos_.b[m_to(m)]);
            if (!m_promo(m) && stand + VAL[cap] + 200 <= alpha) continue;
            if (!pos_.see_ge(m, 0)) continue;
        }
        do_move(m, ply);
        if (!pos_.legal_after(m)) {
            undo_move(m);
            continue;
        }
        legal++;
        int s = -qsearch(-beta, -alpha, ply + 1, qd + 1);
        undo_move(m);
        if (aborted_) return 0;
        if (s > best) {
            best = s;
            if (s > alpha) {
                alpha = s;
                pv_[ply][ply] = m;
                for (int j = ply + 1; j < pv_len_[ply + 1]; j++) pv_[ply][j] = pv_[ply + 1][j];
                pv_len_[ply] = std::max(pv_len_[ply + 1], ply + 1);
                if (alpha >= beta) break;
            }
        }
    }
    if (in_chk && legal == 0) return -MATE + ply;
    return best;
}

int Searcher::search(int depth, int alpha, int beta, int ply, bool can_null, Move) {
    pv_len_[ply] = ply;
    if (aborted_) return 0;
    if ((inc_nodes() & 1023) == 0) check_time();
    if (aborted_) return 0;
    if (ply > seldepth_) seldepth_ = ply;
    const bool pv_node = beta - alpha > 1;
    bool in_chk = pos_.in_check();
    chk_stack_[ply] = in_chk;
    int rep = repetition(ply, in_chk);
    if (rep == 1) return 0;
    if (rep == 2) return PERPETUAL;
    if (rep == 3) return -PERPETUAL;
    if (ply >= MAX_PLY) return in_chk ? 0 : eval();
    alpha = std::max(alpha, -MATE + ply);
    beta = std::min(beta, MATE - ply - 1);
    if (alpha >= beta) return alpha;
    if (in_chk && ply < MAX_PLY - 16) depth++;  // 王手延長
    if (depth <= 0) return qsearch(alpha, beta, ply, 0);

    uint64_t h = pos_.hash;
    bool found;
    TTEntry* te = tt_->probe(h, found);
    Move ttm = found ? te->move : MOVE_NONE;
    int ttsc = found ? from_tt(te->score, ply) : 0;
    int ttflag = found ? (te->flag_gen & 3) : F_NONE;
    if (!pv_node && found && te->depth >= depth &&
        (ttflag == F_EXACT || (ttflag == F_LOWER && ttsc >= beta) || (ttflag == F_UPPER && ttsc <= alpha)))
        return ttsc;

    if (!in_chk && use_mate1) {
        Move mm = mate1();
        if (mm != MOVE_NONE) {
            int s = MATE - ply - 1;
            pv_[ply][ply] = mm;
            pv_len_[ply] = ply + 1;
            tt_->store(te, h, mm, to_tt(s, ply), NO_EVAL, std::max(depth, 1), F_EXACT);
            return s;
        }
    }

    int static_eval = 0, adj = 0;
    bool improving = false;
    if (in_chk) {
        eval_stack_[ply] = NO_EVAL;
    } else {
        static_eval = (found && te->eval != NO_EVAL) ? te->eval : eval();
        eval_stack_[ply] = static_eval;
        adj = static_eval;
        if (found && iabs(ttsc) < MATE_THRESHOLD &&
            (ttflag == F_EXACT || (ttflag == F_LOWER && ttsc > adj) || (ttflag == F_UPPER && ttsc < adj)))
            adj = ttsc;
        improving = ply >= 2 && eval_stack_[ply - 2] != NO_EVAL && static_eval > eval_stack_[ply - 2];

        if (!pv_node && iabs(beta) < MATE_THRESHOLD) {
            // reverse futility: 浅い深さで大きく勝っていれば、そのまま beta 以上とみなす
            if (depth <= 7 && adj - (90 * depth - 60 * improving) >= beta) return (adj + beta) / 2;
            // null move: パスしても beta を超えるなら、普通に指せばもっと良いはず
            if (can_null && depth >= 3 && adj >= beta && static_eval >= beta - 20 * depth + 180 &&
                ply > 0 && move_stack_[ply - 1] != MOVE_NULL) {
                int R = 3 + depth / 3 + std::min(3, (adj - beta) / 200);
                pos_.make_null();
                if (model_) acc_.push_null();
                move_stack_[ply] = MOVE_NULL;
                hash_stack_[ply + 1] = pos_.hash;
                int s = -search(depth - R, -beta, -beta + 1, ply + 1, false);
                pos_.unmake_null();
                if (model_) acc_.pop();
                if (aborted_) return 0;
                if (s >= beta) return s >= MATE_THRESHOLD ? beta : s;
            }
        }
    }
    // 置換表に手がない深いノードは、少し浅く読んで済ませる（IIR）
    if (depth >= 4 && ttm == MOVE_NONE) depth--;

    MoveList ml;
    pos_.gen(ml, false, true);
    int sc[1024];
    order(ml, sc, ttm, ply, false);
    Move quiets[64];
    int nq = 0, legal = 0, best = -INF, a0 = alpha;
    Move bestm = MOVE_NONE;
    const int si = pos_.side > 0 ? 0 : 1;
    int tried = 0;
    for (int i = 0; i < ml.n; i++) {
        pick(ml, sc, i);
        Move m = ml.m[i];
        // 駒を取る手の SEE が悪ければ、後回しにして選び直す
        if (sc[i] >= GOOD_CAP && sc[i] < 100000000 && !pos_.see_ge(m, 0)) {
            sc[i] -= 2 * GOOD_CAP;
            i--;
            continue;
        }
        bool cap = !m_is_drop(m) && pos_.b[m_to(m)] != 0;
        bool quiet = !cap && !m_promo(m);
        bool gives = pos_.gives_check(m);
        tried++;
        if (!in_chk && legal >= 1 && best > -MATE_THRESHOLD && !gives) {
            if (quiet) {
                // late move pruning / futility pruning
                if (depth <= 5 && tried > (3 + depth * depth) * (improving ? 2 : 1)) continue;
                if (depth <= 6 && static_eval + 100 + 120 * depth <= alpha) continue;
            }
            if (depth <= 7 && !pos_.see_ge(m, quiet ? -50 * depth : -90 * depth)) continue;
        }
        do_move(m, ply);
        if (!pos_.legal_after(m)) {
            undo_move(m);
            tried--;
            continue;
        }
        legal++;
        int newd = depth - 1, s;
        if (legal == 1) {
            s = -search(newd, -beta, -alpha, ply + 1, true);
        } else {
            int r = 0;
            if (depth >= 3 && legal > 2 && quiet) {
                r = LMR_T[std::min(depth, 63)][std::min(legal, 63)];
                if (pv_node) r--;
                if (!improving) r++;
                if (gives) r--;
                if (m == killers_[ply][0] || m == killers_[ply][1]) r--;
                r -= hist_[si][from_idx(m)][m_to(m)] / 6000;
                r = std::max(0, std::min(r, newd - 1));
            }
            s = -search(newd - r, -alpha - 1, -alpha, ply + 1, true);
            if (s > alpha && r > 0) s = -search(newd, -alpha - 1, -alpha, ply + 1, true);
            if (s > alpha && s < beta) s = -search(newd, -beta, -alpha, ply + 1, true);
        }
        undo_move(m);
        if (aborted_) return 0;
        if (s > best) {
            best = s;
            if (s > alpha) {
                alpha = s;
                bestm = m;
                pv_[ply][ply] = m;
                for (int j = ply + 1; j < pv_len_[ply + 1]; j++) pv_[ply][j] = pv_[ply + 1][j];
                pv_len_[ply] = std::max(pv_len_[ply + 1], ply + 1);
                if (alpha >= beta) {
                    if (quiet) update_history(m, quiets, nq, depth, ply);
                    break;
                }
            }
        }
        if (quiet && nq < 64) quiets[nq++] = m;
    }
    if (legal == 0) return -MATE + ply;  // 詰み（将棋では指す手がなければ負け）
    int flag = best >= beta ? F_LOWER : (best > a0 ? F_EXACT : F_UPPER);
    tt_->store(te, h, bestm != MOVE_NONE ? bestm : ttm, to_tt(best, ply), in_chk ? NO_EVAL : static_eval,
              depth, flag);
    return best;
}

Result Searcher::think(const Position& root, const std::vector<uint64_t>& game, const Limits& lim,
                       std::function<void(const Info&)> on_iter) {
    t0_ = std::chrono::steady_clock::now();
    pos_ = root;
    pos_.caps.clear();
    pos_.caps.reserve(512);
    if (model_) acc_.init(model_, pos_);
    game_seen_.clear();
    for (uint64_t h : game) game_seen_.insert(h);
    game_seen_.erase(pos_.hash);
    lim_ = lim;
    nodes_.store(0, std::memory_order_relaxed);
    seldepth_ = 0;
    aborted_ = false;
    if (!helper_id_) tt_->new_search();
    std::memset(killers_, 0, sizeof(killers_));
    for (auto& a : hist_)
        for (auto& b : a)
            for (auto& x : b) x /= 2;

    Result res;
    MoveList rm;
    pos_.legal_moves(rm);
    if (rm.n == 0) {
        res.score = -MATE;
        return res;
    }
    res.best = rm.m[0];
    res.pv = {rm.m[0]};
    if (rm.n == 1 && !lim.nodes) return res;

    hash_stack_[0] = pos_.hash;
    move_stack_[0] = MOVE_NONE;
    // 最初の並び: 駒を取る手・成る手を先に
    {
        int sc[1024];
        order(rm, sc, MOVE_NONE, 0, false);
        for (int i = 0; i < rm.n; i++) pick(rm, sc, i);
    }
    const int64_t soft = lim.soft_ms ? lim.soft_ms : lim.time_ms / 2;
    int prev = 0;
    int max_depth = std::min(lim.depth, MAX_PLY - 16);
    for (int d = 1 + (helper_id_ & 1); d <= max_depth; d++) {
        seldepth_ = 0;
        int delta = 40;
        int alpha = -INF, beta = INF;
        if (d >= 4 && iabs(prev) < MATE_THRESHOLD) {
            alpha = prev - delta;
            beta = prev + delta;
        }
        int score = 0;
        Move iter_best = MOVE_NONE, best = MOVE_NONE;
        for (;;) {
            int bs = -INF, a = alpha;
            best = MOVE_NONE;
            chk_stack_[0] = pos_.in_check();
            pv_len_[0] = 0;
            for (int i = 0; i < rm.n; i++) {
                Move m = rm.m[i];
                do_move(m, 0);
                int s;
                if (i == 0) {
                    s = -search(d - 1, -beta, -a, 1, true);
                } else {
                    s = -search(d - 1, -a - 1, -a, 1, true);
                    if (s > a && s < beta) s = -search(d - 1, -beta, -a, 1, true);
                }
                undo_move(m);
                if (aborted_) break;
                if (s > bs) {
                    bs = s;
                    best = m;
                }
                if (s > a) {
                    a = s;
                    iter_best = m;
                    pv_[0][0] = m;
                    for (int j = 1; j < pv_len_[1]; j++) pv_[0][j] = pv_[1][j];
                    pv_len_[0] = std::max(pv_len_[1], 1);
                    // 最善手を先頭へ
                    std::rotate(rm.m, rm.m + i, rm.m + i + 1);
                    if (a >= beta) break;
                }
            }
            if (aborted_) break;
            score = bs;
            if (score <= alpha && alpha > -INF) {
                beta = (alpha + beta) / 2;
                alpha = std::max(-INF, score - delta);
            } else if (score >= beta && beta < INF) {
                beta = std::min(INF, score + delta);
            } else {
                break;
            }
            delta *= 2;
            if (delta > 1500) alpha = -INF, beta = INF;
        }
        if (aborted_) {
            // 読みかけの深さで、前の最善手より良いと分かった手があればそれを使う
            if (iter_best != MOVE_NONE && iter_best != res.best) {
                res.best = iter_best;
                res.pv = {iter_best};
            }
            break;
        }
        prev = score;
        res.best = best;
        res.score = score;
        res.depth = d;
        res.pv.assign(pv_[0], pv_[0] + pv_len_[0]);
        if (res.pv.empty() || res.pv[0] != best) res.pv = {best};
        if (on_iter) on_iter(Info{d, seldepth_, score, nodes_fn ? nodes_fn() : nodes(), elapsed(), res.pv, tt_->hashfull()});
        if (iabs(score) >= MATE_THRESHOLD && d >= 4) break;
        if (lim.time_ms && elapsed() > soft) break;
        if (lim.nodes && nodes() >= lim.nodes) break;
    }
    res.nodes = nodes_fn ? nodes_fn() : nodes();
    return res;
}

}  // namespace shogi
