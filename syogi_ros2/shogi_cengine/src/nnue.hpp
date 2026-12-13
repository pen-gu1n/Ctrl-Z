// NNUE評価関数の推論（Python版 shogi_engine/core/nnue.py と同じネット・同じ .npz を読む）
//
// 特徴(2344) -> H (先手視点・後手視点で重み共有) -> [手番側H | 相手側H] -> CReLU
//   -> 32 -> CReLU -> 32 -> CReLU -> 1     出力 y は勝率のロジット、評価値 = y * scale
#pragma once

#include <string>
#include <vector>

#include "position.hpp"

namespace shogi {

constexpr int MAX_HIDDEN = 1024;

struct NNUEModel {
    int H = 0;
    std::vector<float> ft_w;  // [NUM_FEATURES][H]
    std::vector<float> ft_b;  // [H]
    std::vector<float> l1_w;  // [32][2H]
    std::vector<float> l1_wt; // [2H][32]（推論用に転置したもの）
    std::vector<float> l1_b;  // [32]
    std::vector<float> l2_w;  // [32][32]
    std::vector<float> l2_wt; // [32][32]（転置）
    std::vector<float> l2_b;  // [32]
    std::vector<float> out_w; // [32]
    float out_b = 0;
    float scale = 600;

    // 失敗したら false と err にエラー内容
    bool load(const std::string& path, std::string& err);
    float forward(const float* acc_us, const float* acc_them) const;
    void refresh(const Position& pos, float* acc0, float* acc1) const;
};

// 探索の1手ごとに1つずつ積む。評価が必要になったときだけ、計算済みの祖先から差分を反映する。
struct AccEntry {
    alignas(64) float acc[2][MAX_HIDDEN];
    bool computed;
    Dirty dirty;
    bool null_move;
};

class Accumulator {
public:
    void init(const NNUEModel* m, const Position& pos);
    void push(const Dirty& d);
    void push_null();
    void pop() { --top_; }
    int evaluate(int side);

private:
    const NNUEModel* m_ = nullptr;
    std::vector<AccEntry> st_;
    int top_ = 0;
    void ensure(int i);
};

}  // namespace shogi
