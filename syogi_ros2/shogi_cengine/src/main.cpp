// shogi_cengine: USIプロトコルで動く将棋エンジン（C++版）
//
// 標準のUSIコマンドのほか、確認用に次のコマンドを持つ:
//   perft <深さ>   合法手の数を数える（Python版と結果を照合するテスト用）
//   d              現在の局面のSFENを表示
//   eval           現在の局面の静的評価値（手番側から見た点）
//   bench [深さ]   決まった局面を探索して、局面数と速さを表示
#include <cstdio>
#include <iostream>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include "nnue.hpp"
#include "position.hpp"
#include "search.hpp"

using namespace shogi;

namespace {

std::mutex out_mtx;

void out(const std::string& s) {
    std::lock_guard<std::mutex> lk(out_mtx);
    std::cout << s << std::endl;
}

std::string score_str(int s) {
    if (std::abs(s) >= MATE_THRESHOLD) {
        int plies = MATE - std::abs(s);
        return std::string("mate ") + (s > 0 ? "" : "-") + std::to_string(plies);
    }
    return "cp " + std::to_string(s);
}

uint64_t perft(Position& p, int d) {
    MoveList ml;
    p.legal_moves(ml);
    if (d == 1) return ml.n;
    uint64_t n = 0;
    for (Move m : ml) {
        p.make(m);
        n += perft(p, d - 1);
        p.unmake(m);
    }
    return n;
}

struct Game {
    Position pos;
    std::vector<uint64_t> hashes;  // 現在の局面より前の局面
};

bool set_position(Game& g, const std::vector<std::string>& tok) {
    size_t i = 1;
    std::string sfen = "startpos";
    if (i < tok.size() && tok[i] == "sfen") {
        sfen.clear();
        for (i = 2; i < tok.size() && tok[i] != "moves"; i++) sfen += (sfen.empty() ? "" : " ") + tok[i];
    } else if (i < tok.size() && tok[i] == "startpos") {
        i++;
    }
    Game ng;
    if (!ng.pos.set_sfen(sfen)) {
        out("info string 局面を作れません: " + sfen);
        return false;
    }
    if (i < tok.size() && tok[i] == "moves") {
        for (i++; i < tok.size(); i++) {
            Move m = usi_to_move(ng.pos, tok[i]);
            if (m == MOVE_NONE) {
                out("info string 指せない手です: " + tok[i]);
                return false;
            }
            ng.hashes.push_back(ng.pos.hash);
            ng.pos.make(m);
        }
    }
    ng.pos.caps.clear();
    g = std::move(ng);
    return true;
}

Limits make_limits(const std::vector<std::string>& tok, int side, int margin_ms) {
    Limits lim;
    int64_t btime = 0, wtime = 0, binc = 0, winc = 0, byo = 0, movetime = 0;
    bool infinite = false;
    for (size_t i = 1; i < tok.size(); i++) {
        auto num = [&](int64_t& v) {
            if (i + 1 < tok.size()) v = std::atoll(tok[++i].c_str());
        };
        const std::string& k = tok[i];
        if (k == "btime") num(btime);
        else if (k == "wtime") num(wtime);
        else if (k == "binc") num(binc);
        else if (k == "winc") num(winc);
        else if (k == "byoyomi") num(byo);
        else if (k == "movetime") num(movetime);
        else if (k == "depth") { int64_t d = 0; num(d); lim.depth = (int)d; }
        else if (k == "nodes") { int64_t n = 0; num(n); lim.nodes = (uint64_t)n; }
        else if (k == "infinite" || k == "ponder") infinite = true;
    }
    if (infinite) return lim;
    if (movetime) {
        lim.time_ms = movetime;
        return lim;
    }
    int64_t rest = side > 0 ? btime : wtime, inc = side > 0 ? binc : winc;
    if (!(rest || inc || byo)) {
        if (lim.depth < MAX_PLY - 8 || lim.nodes) return lim;  // depth / nodes だけの指定
        lim.time_ms = 3000;
        return lim;
    }
    int64_t ms = rest / 40 + inc * 8 / 10 + std::max<int64_t>(0, byo - margin_ms);
    ms = std::min(ms, std::max<int64_t>(rest + byo + inc - margin_ms - 200, 50));
    lim.time_ms = std::max<int64_t>(ms, 50);
    // 秒読みだけなら、その時間はなるべく使い切る
    lim.soft_ms = rest == 0 && byo ? lim.time_ms * 7 / 10 : lim.time_ms / 2;
    return lim;
}

}  // namespace

int main(int argc, char** argv) {
    std::ios::sync_with_stdio(false);
    init_tables();
    TT tt;
    tt.resize(64);
    Searcher searcher(&tt);
    std::vector<std::unique_ptr<Searcher>> helpers;  // Threads-1 個の補助スレッド（Lazy SMP）
    std::atomic<bool> helper_stop{false};
    int noise = 0;
    bool mate1 = false;
    NNUEModel model;
    bool model_ok = false;
    std::string weights_path, loaded_path;
    int hash_mb = 64, margin = 300;
    Game game;
    game.pos.set_sfen("startpos");
    std::thread worker;

    auto wait_search = [&]() {
        if (worker.joinable()) {
            searcher.stop = true;
            worker.join();
        }
    };
    auto load_weights = [&]() {
        if (weights_path == loaded_path) return;
        loaded_path = weights_path;
        model_ok = false;
        searcher.set_model(nullptr);
        for (auto& h : helpers) h->set_model(nullptr);
        if (weights_path.empty()) {
            out("info string 評価関数ファイルの指定がないため、手書きの評価関数を使います");
            return;
        }
        std::string err;
        if (model.load(weights_path, err)) {
            model_ok = true;
            searcher.set_model(&model);
            for (auto& h : helpers) h->set_model(&model);
            out("info string NNUE評価関数を読み込みました: " + weights_path + "（隠れ層 " + std::to_string(model.H) + "）");
        } else {
            out("info string 評価関数を読めませんでした（" + err + "）。手書きの評価関数を使います");
        }
    };

    // 引数で WeightsPath を渡せるようにする: shogi_cengine [weights.npz]
    if (argc >= 2) weights_path = argv[1];

    std::string line;
    while (std::getline(std::cin, line)) {
        std::istringstream is(line);
        std::vector<std::string> tok;
        for (std::string t; is >> t;) tok.push_back(t);
        if (tok.empty()) continue;
        const std::string& cmd = tok[0];
        if (cmd == "usi") {
            out("id name shogi_cengine (alpha-beta + NNUE, C++)");
            out("id author kageyama-sha3");
            out("option name WeightsPath type string default " + (weights_path.empty() ? "<empty>" : weights_path));
            out("option name USI_Hash type spin default 64 min 1 max 65536");
            out("option name Noise type spin default 0 min 0 max 1000");
            out("option name Mate1 type check default false");
            out("option name Threads type spin default 1 min 1 max 256");
            out("option name NetworkDelay type spin default 300 min 0 max 10000");
            out("usiok");
        } else if (cmd == "setoption") {
            std::string name, value;
            size_t i = 1;
            if (i < tok.size() && tok[i] == "name") name = tok[++i];
            for (i++; i < tok.size(); i++)
                if (tok[i] == "value") {
                    for (i++; i < tok.size(); i++) value += (value.empty() ? "" : " ") + tok[i];
                }
            if (value == "<empty>") value.clear();
            if (name == "WeightsPath" || name == "EvalFile") weights_path = value;
            else if (name == "USI_Hash" || name == "Hash") { wait_search(); hash_mb = std::max(1, std::atoi(value.c_str())); tt.resize(hash_mb); }
            else if (name == "Noise") noise = std::atoi(value.c_str());
            else if (name == "Mate1") mate1 = value != "false";
            else if (name == "Threads") {
                wait_search();
                int n = std::max(1, std::min(256, std::atoi(value.c_str())));
                helpers.clear();
                for (int i = 1; i < n; i++) {
                    helpers.emplace_back(new Searcher(&tt));
                    helpers.back()->make_helper(i, &helper_stop);
                    if (model_ok) helpers.back()->set_model(&model);
                }
            }
            else if (name == "NetworkDelay") margin = std::atoi(value.c_str());
        } else if (cmd == "isready") {
            wait_search();
            load_weights();
            out("readyok");
        } else if (cmd == "usinewgame") {
            wait_search();
            tt.clear();
            searcher.new_game();
            for (auto& h : helpers) h->new_game();
        } else if (cmd == "position") {
            wait_search();
            set_position(game, tok);
        } else if (cmd == "go") {
            wait_search();
            if (!loaded_path.size() && weights_path.size()) load_weights();
            Limits lim = make_limits(tok, game.pos.side, margin);
            searcher.stop = false;
            searcher.noise = noise;
            searcher.use_mate1 = mate1;
            for (auto& h : helpers) {
                h->noise = noise;
                h->use_mate1 = mate1;
            }
            searcher.nodes_fn = [&helpers, &searcher]() {
                uint64_t n = searcher.nodes();
                for (auto& h : helpers) n += h->nodes();
                return n;
            };
            worker = std::thread([&searcher, &helpers, &helper_stop, lim, g = game]() {
                // 補助スレッドは時間制限なしで同じ局面を読み、置換表を通じて主スレッドを助ける
                helper_stop = false;
                std::vector<std::thread> hs;
                for (auto& h : helpers)
                    hs.emplace_back([&h, &g]() { h->think(g.pos, g.hashes, Limits{}); });
                Result r = searcher.think(g.pos, g.hashes, lim, [](const Info& in) {
                    std::string s = "info depth " + std::to_string(in.depth) + " seldepth " + std::to_string(in.seldepth) +
                                    " score " + score_str(in.score) + " nodes " + std::to_string(in.nodes) +
                                    " nps " + std::to_string(in.time_ms ? in.nodes * 1000 / in.time_ms : in.nodes) +
                                    " time " + std::to_string(in.time_ms) + " hashfull " + std::to_string(in.hashfull) +
                                    " pv";
                    for (Move m : in.pv) s += " " + move_to_usi(m);
                    out(s);
                });
                helper_stop = true;
                for (auto& t : hs) t.join();
                out("bestmove " + move_to_usi(r.best));
            });
        } else if (cmd == "stop") {
            wait_search();
        } else if (cmd == "ponderhit" || cmd == "gameover") {
            // 先読みはしないので何もしない
        } else if (cmd == "quit") {
            wait_search();
            break;
        } else if (cmd == "perft" && tok.size() >= 2) {
            Position p = game.pos;
            out(std::to_string(perft(p, std::atoi(tok[1].c_str()))));
        } else if (cmd == "d") {
            out(game.pos.sfen());
        } else if (cmd == "eval") {
            load_weights();
            if (model_ok) {
                Accumulator acc;
                acc.init(&model, game.pos);
                out(std::to_string(acc.evaluate(game.pos.side)));
            } else {
                out(std::to_string(game.pos.evaluate_handcrafted()));
            }
        } else if (cmd == "bench") {
            wait_search();
            int depth = tok.size() >= 2 ? std::atoi(tok[1].c_str()) : 10;
            const char* sfens[] = {
                "startpos",
                "ln1g1g1nl/1r1s1k3/p1pppsbpp/1p3pp2/7P1/2P6/PP1PPPP1P/1BG4R1/LNS1KGSNL b - 1",
                "l6nl/5+P1gk/2np1S3/p1p4Pp/3P2Sp1/1PPb2P1P/P5GS1/R8/LN4bKL w GR5pnsg 1",
                "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1SG4R1/LN2KGSNL b Bb 1",
            };
            uint64_t total = 0;
            int64_t ms = 0;
            searcher.nodes_fn = nullptr;
            for (const char* sf : sfens) {
                Position p;
                p.set_sfen(sf);
                tt.clear();
                searcher.new_game();
                Limits lim;
                lim.depth = depth;
                auto t0 = std::chrono::steady_clock::now();
                Result r = searcher.think(p, {}, lim);
                ms += std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
                total += r.nodes;
                out("bench " + std::string(sf) + " -> " + move_to_usi(r.best) + " " + score_str(r.score) +
                    " nodes " + std::to_string(r.nodes));
            }
            out("bench total nodes " + std::to_string(total) + " time " + std::to_string(ms) + "ms nps " +
                std::to_string(ms ? total * 1000 / ms : total));
        }
    }
    wait_search();
    return 0;
}
