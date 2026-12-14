// 局面・指し手生成・手書きの評価関数（Python版 shogi_engine/core/board.py と同じ表現）
//
// マス番号: sq = 段(0=一段目) * 9 + 列(0=９筋 … 8=１筋)
// 駒は符号付き整数: 正=先手, 負=後手
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace shogi {

enum : int { FU = 1, KY, KE, GI, KI, KA, HI, OU, TO, NY, NK, NG, UM = 14, RY = 15 };

constexpr int PROMOTE[16] = {0, 9, 10, 11, 12, 0, 14, 15, 0, 0, 0, 0, 0, 0, 0, 0};
constexpr int BASE[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 0, 6, 7};
constexpr int VAL[16] = {0, 100, 430, 450, 640, 690, 890, 1040, 0, 420, 630, 640, 670, 0, 1150, 1300};
constexpr int HVAL[9] = {0, 115, 480, 510, 720, 760, 1050, 1250, 0};
constexpr int HAND_MAX[8] = {0, 18, 4, 4, 4, 4, 2, 2};
constexpr int SEE_VAL[16] = {0, 100, 430, 450, 640, 690, 890, 1040, 20000, 420, 630, 640, 670, 0, 1150, 1300};

// 指し手: to(7bit) | from(7bit)<<7 | promote<<14 | drop(3bit)<<15。打つ手は from = 81。
using Move = uint32_t;
constexpr Move MOVE_NONE = 0;
constexpr Move MOVE_NULL = 0xFFFFFFFFu;
constexpr int DROP_FROM = 81;

inline int m_to(Move m) { return m & 127; }
inline int m_from(Move m) { return (m >> 7) & 127; }
inline bool m_promo(Move m) { return (m >> 14) & 1; }
inline int m_drop(Move m) { return (m >> 15) & 7; }
inline bool m_is_drop(Move m) { return m_from(m) == DROP_FROM; }
inline Move make_move(int from, int to, bool pr) { return to | (from << 7) | (pr ? 1u << 14 : 0u); }
inline Move make_drop(int type, int to) { return to | (DROP_FROM << 7) | (type << 15); }

struct MoveList {
    Move m[1024];
    int n = 0;
    void add(Move x) { m[n++] = x; }
    Move* begin() { return m; }
    Move* end() { return m + n; }
};

// NNUEの差分更新用: 1手で変わった特徴（各視点で最大 add 2 / remove 2）
struct Dirty {
    int add[2][2], rem[2][2];
    int nadd = 0, nrem = 0;
};

constexpr int NUM_FEATURES = 2344;
constexpr int MAX_ACTIVE = 40;

void init_tables();
int feature_board(int P, int piece, int sq);   // 盤上の駒の特徴番号
int feature_hand(int P, int si, int t, int k);  // 持ち駒（k枚目）の特徴番号

struct Position {
    int8_t b[81];
    uint8_t hand[2][8];
    int side = 1;
    int king[2] = {-1, -1};
    uint64_t hash = 0;
    int mat = 0;
    std::vector<int8_t> caps;  // unmake 用の取った駒
    Dirty dirty;               // 直前の make の差分（NNUE用）

    bool set_sfen(const std::string& sfen);
    std::string sfen(int ply = 1) const;
    void recompute();

    void make(Move m);
    void unmake(Move m);
    void make_null() { side = -side; hash ^= zobrist_side(); }
    void unmake_null() { side = -side; hash ^= zobrist_side(); }

    bool attacked(int sq, int by) const;
    bool in_check() const { return attacked(king[side > 0 ? 0 : 1], -side); }
    // 指す前に、その手が王手になるかを調べる（開き王手も含む）
    bool gives_check(Move m);

    void gen(MoveList& out, bool captures_only, bool ai) const;
    bool legal_after(Move m);  // make 直後: 王手放置・打ち歩詰め
    bool has_legal();
    void legal_moves(MoveList& out);
    bool is_pseudo(Move m) const;  // 置換表の手が今の局面で指せる形か

    int evaluate_handcrafted() const;
    int see_ge(Move m, int threshold) const;
    void active_features(int P, int* out, int& n) const;

    static uint64_t zobrist_side();

private:
    int king_safety(int si) const;
};

std::string move_to_usi(Move m);
Move usi_to_move(Position& pos, const std::string& s);  // 合法手でなければ MOVE_NONE

}  // namespace shogi
