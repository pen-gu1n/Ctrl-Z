// 反復深化 α-β 探索
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <unordered_set>
#include <vector>

#include "nnue.hpp"
#include "position.hpp"

namespace shogi {

constexpr int MATE = 100000;
constexpr int MATE_THRESHOLD = MATE - 1000;
constexpr int INF = 1000000;
constexpr int MAX_PLY = 128;
constexpr int PERPETUAL = 20000;  // 連続王手の千日手（王手をかけ続けた側の負け）

struct TTEntry {
    uint32_t key;
    Move move;
    int32_t score;
    int16_t eval;
    uint8_t depth;
    uint8_t flag_gen;  // 下位2bit: flag, 上位6bit: 世代
};

class TT {
public:
    void resize(size_t mb);
    void clear();
    void new_search() { gen_ = (gen_ + 1) & 63; }
    TTEntry* probe(uint64_t key, bool& found);
    void store(TTEntry* e, uint64_t key, Move m, int score, int eval, int depth, int flag);
    int hashfull() const;

private:
    std::vector<TTEntry> t_;
    size_t mask_ = 0;
    uint8_t gen_ = 0;
};

struct Limits {
    int64_t time_ms = 0;   // これを過ぎたら止める（0 = 無制限）
    int64_t soft_ms = 0;   // 次の深さに進まない時間（0 = time_ms の半分）
    int depth = MAX_PLY - 8;
    uint64_t nodes = 0;    // 0 = 無制限
};

struct Info {
    int depth, seldepth, score;
    uint64_t nodes;
    int64_t time_ms;
    std::vector<Move> pv;
    int hashfull;
};

struct Result {
    Move best = MOVE_NONE;
    int score = 0;
    int depth = 0;
    uint64_t nodes = 0;
    std::vector<Move> pv;
};

class Searcher {
public:
    // tt: 置換表（複数スレッドで共有する）
    explicit Searcher(TT* tt);
    void set_model(const NNUEModel* m) { model_ = m; }
    void new_game();  // 履歴表を消す（置換表は持ち主が消す）
    // 補助スレッドにする（読む深さを少しずらし、置換表の世代を進めない）。stop は主スレッドと共有する
    void make_helper(int id, std::atomic<bool>* shared_stop) { helper_id_ = id; stopp_ = shared_stop; }
    uint64_t nodes() const { return nodes_.load(std::memory_order_relaxed); }
    // game: 開始局面から現在までの局面のハッシュ（現在の局面を含まない）。千日手の判定に使う
    Result think(const Position& root, const std::vector<uint64_t>& game, const Limits& lim,
                 std::function<void(const Info&)> on_iter = nullptr);
    std::atomic<bool> stop{false};
    std::function<uint64_t()> nodes_fn;  // 全スレッドの合計局面数（info 表示用。なければ自分の数）
    int noise = 0;
    bool use_mate1 = false;

private:
    Position pos_;
    Accumulator acc_;
    // NNUE の評価値キャッシュ（局面のハッシュ → 評価値）。手番もハッシュに含まれる
    static constexpr int EVAL_CACHE = 1 << 16;
    std::vector<uint64_t> ecache_ = std::vector<uint64_t>(EVAL_CACHE, 0);
    const NNUEModel* model_ = nullptr;
    TT* tt_;
    std::atomic<bool>* stopp_ = &stop;
    int helper_id_ = 0;
    Limits lim_;
    std::chrono::steady_clock::time_point t0_;
    std::atomic<uint64_t> nodes_{0};  // 他のスレッドから合計を読むので atomic（書くのは自分だけ）
    uint64_t inc_nodes() {
        uint64_t n = nodes_.load(std::memory_order_relaxed) + 1;
        nodes_.store(n, std::memory_order_relaxed);
        return n;
    }
    int seldepth_ = 0;
    bool aborted_ = false;
    std::unordered_set<uint64_t> game_seen_;
    uint64_t hash_stack_[MAX_PLY + 8];
    bool chk_stack_[MAX_PLY + 8];
    Move move_stack_[MAX_PLY + 8];
    int eval_stack_[MAX_PLY + 8];
    Move killers_[MAX_PLY + 8][2];
    int hist_[2][88][81];
    Move counter_[88][81];
    Move pv_[MAX_PLY + 8][MAX_PLY + 8];
    int pv_len_[MAX_PLY + 8];
    uint32_t rng_ = 12345;

    int64_t elapsed() const;
    void check_time();
    int eval();
    void do_move(Move m, int ply);
    void undo_move(Move m);
    int search(int depth, int alpha, int beta, int ply, bool cut, Move excluded = MOVE_NONE);
    int qsearch(int alpha, int beta, int ply, int qd);
    Move mate1();
    int repetition(int ply, bool in_chk) const;  // 0: なし, 1: 引き分け, 2: 手番の勝ち, 3: 手番の負け
    void order(MoveList& ml, int* sc, Move ttm, int ply, bool qs);
    void update_history(Move best, const Move* quiets, int nq, int depth, int ply);
    int from_idx(Move m) const { return m_is_drop(m) ? 80 + m_drop(m) : m_from(m); }
};

}  // namespace shogi
