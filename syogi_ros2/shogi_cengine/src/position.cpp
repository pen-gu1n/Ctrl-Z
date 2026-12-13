#include "position.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <sstream>

namespace shogi {

namespace {

const int DR8[8] = {-1, -1, -1, 0, 0, 1, 1, 1};
const int DC8[8] = {-1, 0, 1, -1, 1, -1, 0, 1};

uint8_t STEP_N[2][16][81];
uint8_t STEP_T[2][16][81][8];
// 走り駒の方向（DIRS8 の番号）
uint8_t SLIDE_N[2][16];
uint8_t SLIDE_D[2][16][4];
uint8_t RAY_N[81][8];
uint8_t RAY_SQ[81][8][8];
uint16_t ATK_ADJ[2][8];  // 方向kの隣のマスにあると利いている駒種（ビット）
uint16_t ATK_FAR[2][8];  // 方向kの2マス以上先にあると利いている駒種
uint8_t KN_N[2][81];
uint8_t KN_SRC[2][81][2];

uint64_t Z_P[33 * 81];
uint64_t Z_H[2][9][20];
uint64_t Z_SIDE;

const int TI[16] = {-1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, -1, 12, 13};
const int HOFF[8] = {0, 0, 18, 22, 26, 30, 34, 36};

int dir_index(int dr, int dc) {
    for (int k = 0; k < 8; k++)
        if (DR8[k] == dr && DC8[k] == dc) return k;
    return -1;
}

inline bool on(int r, int c) { return r >= 0 && r < 9 && c >= 0 && c < 9; }
inline uint64_t zp(int x, int sq) { return Z_P[(x + 16) * 81 + sq]; }
inline int iabs(int x) { return x < 0 ? -x : x; }

uint64_t splitmix(uint64_t& s) {
    uint64_t z = (s += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

bool g_init = false;

}  // namespace

void init_tables() {
    if (g_init) return;
    g_init = true;
    struct D { int dr, dc; };
    const std::vector<D> gold = {{-1, -1}, {-1, 0}, {-1, 1}, {0, -1}, {0, 1}, {1, 0}};
    const std::vector<D> orth = {{-1, 0}, {1, 0}, {0, -1}, {0, 1}};
    const std::vector<D> diag = {{-1, -1}, {-1, 1}, {1, -1}, {1, 1}};
    std::vector<D> all8;
    for (int k = 0; k < 8; k++) all8.push_back({DR8[k], DC8[k]});
    std::vector<D> step0[16], slide0[16];
    step0[FU] = {{-1, 0}};
    step0[KE] = {{-2, -1}, {-2, 1}};
    step0[GI] = {{-1, -1}, {-1, 0}, {-1, 1}, {1, -1}, {1, 1}};
    step0[KI] = step0[TO] = step0[NY] = step0[NK] = step0[NG] = gold;
    step0[OU] = all8;
    step0[UM] = orth;
    step0[RY] = diag;
    slide0[KY] = {{-1, 0}};
    slide0[KA] = diag;
    slide0[HI] = orth;
    slide0[UM] = diag;
    slide0[RY] = orth;

    for (int sq = 0; sq < 81; sq++) {
        int r = sq / 9, c = sq % 9;
        for (int k = 0; k < 8; k++) {
            int n = 0, rr = r + DR8[k], cc = c + DC8[k];
            while (on(rr, cc)) {
                RAY_SQ[sq][k][n++] = rr * 9 + cc;
                rr += DR8[k];
                cc += DC8[k];
            }
            RAY_N[sq][k] = n;
        }
    }
    for (int si = 0; si < 2; si++) {
        int f = si == 0 ? 1 : -1;
        for (int t = 0; t < 16; t++) {
            SLIDE_N[si][t] = 0;
            for (auto d : slide0[t]) SLIDE_D[si][t][SLIDE_N[si][t]++] = dir_index(d.dr * f, d.dc);
            for (int sq = 0; sq < 81; sq++) {
                int r = sq / 9, c = sq % 9, n = 0;
                for (auto d : step0[t]) {
                    int rr = r + d.dr * f, cc = c + d.dc;
                    if (on(rr, cc)) STEP_T[si][t][sq][n++] = rr * 9 + cc;
                }
                STEP_N[si][t][sq] = n;
            }
        }
        for (int k = 0; k < 8; k++) {
            int br = -DR8[k], bc = -DC8[k];
            ATK_ADJ[si][k] = ATK_FAR[si][k] = 0;
            for (int t = 1; t < 16; t++) {
                bool st = false, sl = false;
                for (auto d : step0[t]) st |= (d.dr * f == br && d.dc == bc);
                for (auto d : slide0[t]) sl |= (d.dr * f == br && d.dc == bc);
                if (st || sl) ATK_ADJ[si][k] |= 1 << t;
                if (sl) ATK_FAR[si][k] |= 1 << t;
            }
        }
    }
    for (int sq = 0; sq < 81; sq++) {
        int r = sq / 9, c = sq % 9;
        for (int si = 0; si < 2; si++) {
            int dr = si == 0 ? 2 : -2, n = 0;
            for (int dc : {-1, 1})
                if (on(r + dr, c + dc)) KN_SRC[si][sq][n++] = (r + dr) * 9 + c + dc;
            KN_N[si][sq] = n;
        }
    }
    uint64_t s = 20261129;
    for (auto& z : Z_P) z = splitmix(s);
    for (auto& a : Z_H)
        for (auto& b : a)
            for (auto& z : b) z = splitmix(s);
    Z_SIDE = splitmix(s);
}

uint64_t Position::zobrist_side() { return Z_SIDE; }

int feature_board(int P, int x, int sq) {
    int t = iabs(x);
    bool own = (x > 0) == (P == 0);
    int s2 = P == 0 ? sq : 80 - sq;
    return ((own ? 0 : 1) * 14 + TI[t]) * 81 + s2;
}

int feature_hand(int P, int si, int t, int k) {
    if (k < 1 || k > HAND_MAX[t]) return -1;
    return 2 * 14 * 81 + (si == P ? 0 : 1) * 38 + HOFF[t] + k - 1;
}

// ───────────── SFEN ─────────────
static const char* SFEN_C = " PLNSGBRK";

static int sfen_piece(char ch) {
    switch (ch) {
        case 'P': return FU; case 'L': return KY; case 'N': return KE; case 'S': return GI;
        case 'G': return KI; case 'B': return KA; case 'R': return HI; case 'K': return OU;
        default: return 0;
    }
}

bool Position::set_sfen(const std::string& sfen_in) {
    std::string sf = sfen_in;
    if (sf.empty() || sf == "startpos") sf = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1";
    std::istringstream is(sf);
    std::string board, sd, hd;
    is >> board >> sd >> hd;
    for (auto& x : b) x = 0;
    for (auto& h : hand)
        for (auto& x : h) x = 0;
    int r = 0, c = 0;
    bool promo = false;
    for (char ch : board) {
        if (ch == '/') {
            if (c != 9) return false;
            r++;
            c = 0;
        } else if (ch == '+') {
            promo = true;
        } else if (ch >= '1' && ch <= '9') {
            c += ch - '0';
        } else {
            int t = sfen_piece((char)toupper(ch));
            if (!t || r > 8 || c > 8) return false;
            if (promo) t = PROMOTE[t];
            if (!t) return false;
            promo = false;
            b[r * 9 + c] = (int8_t)(isupper(ch) ? t : -t);
            c++;
        }
    }
    if (r != 8 || c != 9) return false;
    side = (sd.empty() || sd == "b") ? 1 : -1;
    if (!hd.empty() && hd != "-") {
        int n = 0;
        for (char ch : hd) {
            if (isdigit(ch)) {
                n = n * 10 + (ch - '0');
            } else {
                int t = sfen_piece((char)toupper(ch));
                if (!t || t == OU) return false;
                hand[isupper(ch) ? 0 : 1][t] += n ? n : 1;
                n = 0;
            }
        }
    }
    caps.clear();
    recompute();
    return true;
}

std::string Position::sfen(int ply) const {
    std::string s;
    for (int r = 0; r < 9; r++) {
        int empty = 0;
        for (int c = 0; c < 9; c++) {
            int x = b[r * 9 + c];
            if (!x) { empty++; continue; }
            if (empty) { s += char('0' + empty); empty = 0; }
            int t = iabs(x);
            char ch = SFEN_C[BASE[t]];
            if (x < 0) ch = (char)tolower(ch);
            if (t > 8) s += '+';
            s += ch;
        }
        if (empty) s += char('0' + empty);
        if (r < 8) s += '/';
    }
    s += side > 0 ? " b " : " w ";
    std::string h;
    for (int si = 0; si < 2; si++)
        for (int t : {7, 6, 5, 4, 3, 2, 1}) {
            int n = hand[si][t];
            if (!n) continue;
            if (n > 1) h += std::to_string(n);
            h += si == 0 ? SFEN_C[t] : (char)tolower(SFEN_C[t]);
        }
    s += h.empty() ? "-" : h;
    s += " " + std::to_string(ply);
    return s;
}

void Position::recompute() {
    hash = 0;
    mat = 0;
    king[0] = king[1] = -1;
    for (int sq = 0; sq < 81; sq++) {
        int x = b[sq];
        if (!x) continue;
        hash ^= zp(x, sq);
        mat += x > 0 ? VAL[x] : -VAL[-x];
        if (x == OU) king[0] = sq;
        if (x == -OU) king[1] = sq;
    }
    for (int si = 0; si < 2; si++)
        for (int t = 1; t < 8; t++) {
            int n = hand[si][t];
            hash ^= Z_H[si][t][n];
            mat += si == 0 ? HVAL[t] * n : -HVAL[t] * n;
        }
    if (side < 0) hash ^= Z_SIDE;
}

// ───────────── 指す・戻す ─────────────
void Position::make(Move m) {
    int t = m_to(m), s = side, si = s > 0 ? 0 : 1;
    uint8_t* H = hand[si];
    Dirty& d = dirty;
    d.nadd = d.nrem = 0;
    if (m_is_drop(m)) {
        int dt = m_drop(m), p = dt * s, n = H[dt];
        b[t] = (int8_t)p;
        hash ^= zp(p, t) ^ Z_H[si][dt][n] ^ Z_H[si][dt][n - 1];
        H[dt] = n - 1;
        mat += s * (VAL[dt] - HVAL[dt]);
        caps.push_back(0);
        for (int P = 0; P < 2; P++) d.add[P][0] = feature_board(P, p, t);
        d.nadd = 1;
        int h0 = feature_hand(0, si, dt, n);
        if (h0 >= 0) {
            d.rem[0][0] = h0;
            d.rem[1][0] = feature_hand(1, si, dt, n);
            d.nrem = 1;
        }
    } else {
        int f = m_from(m), p = b[f], cap = b[t];
        b[f] = 0;
        hash ^= zp(p, f);
        int ap = iabs(p), np = p;
        if (m_promo(m)) {
            np = PROMOTE[ap] * s;
            mat += s * (VAL[PROMOTE[ap]] - VAL[ap]);
        }
        for (int P = 0; P < 2; P++) {
            d.add[P][0] = feature_board(P, np, t);
            d.rem[P][0] = feature_board(P, p, f);
        }
        d.nadd = d.nrem = 1;
        if (cap) {
            hash ^= zp(cap, t);
            int ac = iabs(cap), ct = BASE[ac], n = H[ct];
            hash ^= Z_H[si][ct][n] ^ Z_H[si][ct][n + 1];
            H[ct] = n + 1;
            mat += s * (VAL[ac] + HVAL[ct]);
            for (int P = 0; P < 2; P++) d.rem[P][1] = feature_board(P, cap, t);
            d.nrem = 2;
            int h0 = feature_hand(0, si, ct, n + 1);
            if (h0 >= 0) {
                d.add[0][1] = h0;
                d.add[1][1] = feature_hand(1, si, ct, n + 1);
                d.nadd = 2;
            }
        }
        b[t] = (int8_t)np;
        hash ^= zp(np, t);
        if (ap == OU) king[si] = t;
        caps.push_back((int8_t)cap);
    }
    side = -s;
    hash ^= Z_SIDE;
}

void Position::unmake(Move m) {
    int cap = caps.back();
    caps.pop_back();
    side = -side;
    hash ^= Z_SIDE;
    int t = m_to(m), s = side, si = s > 0 ? 0 : 1;
    uint8_t* H = hand[si];
    if (m_is_drop(m)) {
        int dt = m_drop(m), p = dt * s, n = H[dt];
        b[t] = 0;
        hash ^= zp(p, t) ^ Z_H[si][dt][n] ^ Z_H[si][dt][n + 1];
        H[dt] = n + 1;
        mat -= s * (VAL[dt] - HVAL[dt]);
    } else {
        int f = m_from(m), np = b[t], anp = iabs(np), op = np;
        hash ^= zp(np, t);
        if (m_promo(m)) {
            op = BASE[anp] * s;
            mat -= s * (VAL[anp] - VAL[BASE[anp]]);
        }
        b[f] = (int8_t)op;
        hash ^= zp(op, f);
        b[t] = (int8_t)cap;
        if (cap) {
            hash ^= zp(cap, t);
            int ac = iabs(cap), ct = BASE[ac], n = H[ct];
            hash ^= Z_H[si][ct][n] ^ Z_H[si][ct][n - 1];
            H[ct] = n - 1;
            mat -= s * (VAL[ac] + HVAL[ct]);
        }
        if (iabs(op) == OU) king[si] = f;
    }
}

// ───────────── 利き ─────────────
static bool attacked_on(const int8_t* b, int sq, int by) {
    if (sq < 0) return false;
    int bsi = by > 0 ? 0 : 1;
    for (int k = 0; k < 8; k++) {
        int n = RAY_N[sq][k];
        if (!n) continue;
        const uint8_t* ray = RAY_SQ[sq][k];
        int x = b[ray[0]];
        if (x) {
            if (x * by > 0 && (ATK_ADJ[bsi][k] >> iabs(x) & 1)) return true;
            continue;
        }
        for (int i = 1; i < n; i++) {
            x = b[ray[i]];
            if (x) {
                if (x * by > 0 && (ATK_FAR[bsi][k] >> iabs(x) & 1)) return true;
                break;
            }
        }
    }
    int ke = KE * by;
    for (int i = 0; i < KN_N[bsi][sq]; i++)
        if (b[KN_SRC[bsi][sq][i]] == ke) return true;
    return false;
}

bool Position::attacked(int sq, int by) const { return attacked_on(b, sq, by); }

bool Position::gives_check(Move m) {
    int ek = king[side > 0 ? 1 : 0];
    if (ek < 0) return false;
    int to = m_to(m), from = -1;
    int8_t save_to = b[to], save_from = 0, piece;
    if (m_is_drop(m)) {
        piece = (int8_t)(m_drop(m) * side);
    } else {
        from = m_from(m);
        save_from = b[from];
        piece = m_promo(m) ? (int8_t)(PROMOTE[iabs(save_from)] * side) : save_from;
        b[from] = 0;
    }
    b[to] = piece;
    bool r = attacked_on(b, ek, side);
    b[to] = save_to;
    if (from >= 0) b[from] = save_from;
    return r;
}

// ───────────── 指し手生成 ─────────────
static inline void add_promo(MoveList& out, int f, int t, int p, int fr, int si, bool ai) {
    int tr = t / 9;
    bool zone = si == 0 ? (fr <= 2 || tr <= 2) : (fr >= 6 || tr >= 6);
    if (zone) {
        out.add(make_move(f, t, true));
        int rel = si == 0 ? tr : 8 - tr;
        if ((p == FU || p == KY) && rel == 0) return;
        if (p == KE && rel <= 1) return;
        if (ai && (p == FU || p == KA || p == HI)) return;
    }
    out.add(make_move(f, t, false));
}

void Position::gen(MoveList& out, bool captures_only, bool ai) const {
    int s = side, si = s > 0 ? 0 : 1;
    for (int sq = 0; sq < 81; sq++) {
        int p = b[sq] * s;
        if (p <= 0) continue;
        int fr = sq / 9;
        bool prom = PROMOTE[p] != 0;
        for (int i = 0; i < STEP_N[si][p][sq]; i++) {
            int t = STEP_T[si][p][sq][i], x = b[t];
            if (x * s > 0 || (captures_only && !x)) continue;
            if (prom) add_promo(out, sq, t, p, fr, si, ai);
            else out.add(make_move(sq, t, false));
        }
        for (int j = 0; j < SLIDE_N[si][p]; j++) {
            int k = SLIDE_D[si][p][j];
            for (int i = 0; i < RAY_N[sq][k]; i++) {
                int t = RAY_SQ[sq][k][i], x = b[t];
                if (x * s > 0) break;
                if (!captures_only || x) {
                    if (prom) add_promo(out, sq, t, p, fr, si, ai);
                    else out.add(make_move(sq, t, false));
                }
                if (x) break;
            }
        }
    }
    if (captures_only) return;
    const uint8_t* H = hand[si];
    int types[7], nt = 0;
    for (int t : {7, 6, 5, 4, 3, 2, 1})
        if (H[t]) types[nt++] = t;
    if (!nt) return;
    bool fu_col[9] = {};
    int fu = FU * s;
    for (int sq = 0; sq < 81; sq++)
        if (b[sq] == fu) fu_col[sq % 9] = true;
    for (int i = 0; i < nt; i++) {
        int t = types[i];
        for (int d = 0; d < 81; d++) {
            if (b[d]) continue;
            int r = d / 9, rel = si == 0 ? r : 8 - r;
            if (t <= KY && rel == 0) continue;
            if (t == KE && rel <= 1) continue;
            if (t == FU && fu_col[d % 9]) continue;
            out.add(make_drop(t, d));
        }
    }
}

bool Position::has_legal() {
    int si = side > 0 ? 0 : 1;
    // まず玉が逃げられるか（王手されているときはこれで済むことが多い）
    int k = king[si];
    if (k >= 0) {
        for (int i = 0; i < STEP_N[si][OU][k]; i++) {
            int t = STEP_T[si][OU][k][i];
            if (b[t] * side > 0) continue;
            Move m = make_move(k, t, false);
            make(m);
            bool ok = !attacked(king[si], side);
            unmake(m);
            if (ok) return true;
        }
    }
    MoveList ml;
    gen(ml, false, true);
    for (Move m : ml) {
        make(m);
        bool ok = !attacked(king[si], side);
        unmake(m);
        if (ok) return true;
    }
    return false;
}

bool Position::legal_after(Move m) {
    int mover = -side, msi = mover > 0 ? 0 : 1;
    if (attacked(king[msi], side)) return false;
    if (m_is_drop(m) && m_drop(m) == FU) {
        int ek = king[msi ^ 1];
        if (ek == m_to(m) + (mover > 0 ? -9 : 9) && !has_legal()) return false;
    }
    return true;
}

void Position::legal_moves(MoveList& out) {
    MoveList ml;
    gen(ml, false, false);
    out.n = 0;
    for (Move m : ml) {
        make(m);
        if (legal_after(m)) out.add(m);
        unmake(m);
    }
}

bool Position::is_pseudo(Move m) const {
    MoveList ml;
    gen(ml, false, false);
    for (Move x : ml)
        if (x == m) return true;
    return false;
}

// ───────────── SEE ─────────────
// occ の局面で、手番 by が sq に利かせている一番安い駒のマス（なければ -1）
static int least_attacker(const int8_t* occ, int sq, int by) {
    int bsi = by > 0 ? 0 : 1, best = -1, bv = 1 << 30;
    for (int k = 0; k < 8; k++) {
        int n = RAY_N[sq][k];
        for (int i = 0; i < n; i++) {
            int s2 = RAY_SQ[sq][k][i], x = occ[s2];
            if (!x) continue;
            if (x * by > 0) {
                uint16_t mask = i == 0 ? ATK_ADJ[bsi][k] : ATK_FAR[bsi][k];
                if ((mask >> iabs(x) & 1) && SEE_VAL[iabs(x)] < bv) {
                    bv = SEE_VAL[iabs(x)];
                    best = s2;
                }
            }
            break;
        }
    }
    int ke = KE * by;
    for (int i = 0; i < KN_N[bsi][sq]; i++) {
        int s2 = KN_SRC[bsi][sq][i];
        if (occ[s2] == ke && SEE_VAL[KE] < bv) {
            bv = SEE_VAL[KE];
            best = s2;
        }
    }
    return best;
}

int Position::see_ge(Move m, int threshold) const {
    int8_t occ[81];
    for (int i = 0; i < 81; i++) occ[i] = b[i];
    int to = m_to(m), s = side;
    int gain[40], d = 0, on_sq;
    if (m_is_drop(m)) {
        gain[0] = 0;
        on_sq = m_drop(m);
        occ[to] = (int8_t)(on_sq * s);
    } else {
        int f = m_from(m), p = iabs(b[f]);
        gain[0] = SEE_VAL[iabs(b[to])];
        on_sq = p;
        if (m_promo(m)) {
            gain[0] += VAL[PROMOTE[p]] - VAL[p];
            on_sq = PROMOTE[p];
        }
        occ[to] = (int8_t)(on_sq * s);
        occ[f] = 0;
    }
    int by = -s;
    while (d < 38) {
        int a = least_attacker(occ, to, by);
        if (a < 0) break;
        d++;
        gain[d] = SEE_VAL[on_sq] - gain[d - 1];
        if (std::max(-gain[d - 1], gain[d]) < 0) break;  // どちらにしても結果は変わらない
        on_sq = iabs(occ[a]);
        occ[to] = occ[a];
        occ[a] = 0;
        by = -by;
    }
    while (--d > 0) gain[d - 1] = -std::max(-gain[d - 1], gain[d]);
    return gain[0] >= threshold;
}

// ───────────── 評価 ─────────────
int Position::king_safety(int si) const {
    int s = si == 0 ? 1 : -1, k = king[si];
    if (k < 0) return 0;
    int kr = k / 9, kc = k % 9, v = 0;
    for (int dr = -2; dr <= 2; dr++) {
        int r = kr + dr;
        if (r < 0 || r > 8) continue;
        for (int dc = -2; dc <= 2; dc++) {
            int c = kc + dc;
            if (c < 0 || c > 8 || (dr == 0 && dc == 0)) continue;
            int x = b[r * 9 + c];
            if (!x) continue;
            bool near = dr >= -1 && dr <= 1 && dc >= -1 && dc <= 1;
            int t = x * s;
            if (t > 0) {
                if (t == KI || t == GI || (t >= 9 && t <= 12)) v += near ? 30 : 14;
            } else {
                int et = -t;
                if (et != OU) v -= near ? 42 : 18;
                if (et == RY || et == UM || et == HI || et == KA) v -= near ? 30 : 14;
            }
        }
    }
    int rel = si == 0 ? kr : 8 - kr;
    v += rel >= 7 ? 30 : (rel == 6 ? 0 : -(6 - rel) * 30);
    const uint8_t* eh = hand[si ^ 1];
    v -= (eh[KI] + eh[GI]) * 10 + (eh[HI] + eh[KA]) * 14;
    return v;
}

int Position::evaluate_handcrafted() const {
    int sc = mat + king_safety(0) - king_safety(1);
    return side > 0 ? sc : -sc;
}

void Position::active_features(int P, int* out, int& n) const {
    n = 0;
    for (int sq = 0; sq < 81; sq++)
        if (b[sq]) out[n++] = feature_board(P, b[sq], sq);
    for (int si = 0; si < 2; si++)
        for (int t = 1; t < 8; t++) {
            int c = std::min<int>(hand[si][t], HAND_MAX[t]);
            for (int k = 1; k <= c && n < 64; k++) out[n++] = feature_hand(P, si, t, k);
        }
}

// ───────────── USI表記 ─────────────
std::string move_to_usi(Move m) {
    static const char* USI_P = " PLNSGBR";
    auto sqs = [](int sq) {
        std::string s;
        s += char('0' + (9 - sq % 9));
        s += char('a' + sq / 9);
        return s;
    };
    if (m == MOVE_NONE) return "resign";
    if (m_is_drop(m)) return std::string(1, USI_P[m_drop(m)]) + "*" + sqs(m_to(m));
    return sqs(m_from(m)) + sqs(m_to(m)) + (m_promo(m) ? "+" : "");
}

Move usi_to_move(Position& pos, const std::string& s) {
    auto sq = [](char f, char r) -> int {
        if (f < '1' || f > '9' || r < 'a' || r > 'i') return -1;
        return (r - 'a') * 9 + (9 - (f - '0'));
    };
    Move mv = MOVE_NONE;
    if (s.size() == 4 && s[1] == '*') {
        int t = sfen_piece(s[0]), to = sq(s[2], s[3]);
        if (!t || t == OU || to < 0) return MOVE_NONE;
        mv = make_drop(t, to);
    } else if (s.size() == 4 || (s.size() == 5 && s[4] == '+')) {
        int f = sq(s[0], s[1]), to = sq(s[2], s[3]);
        if (f < 0 || to < 0) return MOVE_NONE;
        mv = make_move(f, to, s.size() == 5);
    } else {
        return MOVE_NONE;
    }
    MoveList ml;
    pos.legal_moves(ml);
    for (Move x : ml)
        if (x == mv) return mv;
    return MOVE_NONE;
}

}  // namespace shogi
