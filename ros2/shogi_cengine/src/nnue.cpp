#include "nnue.hpp"

#include <array>
#if defined(__AVX2__) && defined(__FMA__)
#include <immintrin.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <map>

namespace shogi {

// ───────────── .npz（無圧縮ZIP + .npy）の読み込み ─────────────
namespace {

struct NpyArray {
    std::string descr;
    std::vector<size_t> shape;
    std::string data;
};

uint32_t rd32(const unsigned char* p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
uint16_t rd16(const unsigned char* p) { return p[0] | p[1] << 8; }
uint64_t rd64(const unsigned char* p) { return rd32(p) | (uint64_t)rd32(p + 4) << 32; }

bool parse_npy(const std::string& raw, NpyArray& a, std::string& err) {
    if (raw.size() < 10 || raw.compare(0, 6, "\x93NUMPY") != 0) { err = ".npy の形式ではありません"; return false; }
    int major = (unsigned char)raw[6];
    size_t hl, off;
    const unsigned char* p = (const unsigned char*)raw.data();
    if (major == 1) { hl = rd16(p + 8); off = 10; }
    else { hl = rd32(p + 8); off = 12; }
    if (off + hl > raw.size()) { err = ".npy のヘッダが壊れています"; return false; }
    std::string h = raw.substr(off, hl);
    auto field = [&](const std::string& key) -> std::string {
        size_t k = h.find("'" + key + "'");
        if (k == std::string::npos) return "";
        size_t c = h.find(':', k);
        return h.substr(c + 1);
    };
    std::string d = field("descr");
    size_t q1 = d.find('\''), q2 = d.find('\'', q1 + 1);
    a.descr = d.substr(q1 + 1, q2 - q1 - 1);
    if (field("fortran_order").find("True") < field("fortran_order").find(',')) {
        err = "fortran_order の配列には対応していません";
        return false;
    }
    std::string sh = field("shape");
    size_t l = sh.find('('), r = sh.find(')');
    std::string in = sh.substr(l + 1, r - l - 1);
    a.shape.clear();
    size_t i = 0;
    while (i < in.size()) {
        while (i < in.size() && !isdigit((unsigned char)in[i])) i++;
        if (i >= in.size()) break;
        size_t v = 0;
        while (i < in.size() && isdigit((unsigned char)in[i])) v = v * 10 + (in[i++] - '0');
        a.shape.push_back(v);
    }
    a.data = raw.substr(off + hl);
    return true;
}

bool read_npz(const std::string& path, std::map<std::string, NpyArray>& out, std::string& err) {
    std::ifstream f(path, std::ios::binary);
    if (!f) { err = "ファイルを開けません: " + path; return false; }
    std::string buf((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    const unsigned char* p = (const unsigned char*)buf.data();
    size_t pos = 0, n = buf.size();
    while (pos + 30 <= n && rd32(p + pos) == 0x04034b50) {
        uint16_t flags = rd16(p + pos + 6), method = rd16(p + pos + 8);
        uint64_t csize = rd32(p + pos + 18), usize = rd32(p + pos + 22);
        uint16_t nl = rd16(p + pos + 26), xl = rd16(p + pos + 28);
        std::string name = buf.substr(pos + 30, nl);
        const unsigned char* x = p + pos + 30 + nl;
        for (size_t j = 0; j + 4 <= xl;) {  // zip64 の拡張フィールド
            uint16_t id = rd16(x + j), sz = rd16(x + j + 2);
            if (id == 1) {
                size_t k = j + 4;
                if (usize == 0xFFFFFFFFu) { usize = rd64(x + k); k += 8; }
                if (csize == 0xFFFFFFFFu) { csize = rd64(x + k); }
            }
            j += 4 + sz;
        }
        if (method != 0) { err = "圧縮された .npz には対応していません（np.savez で保存してください）"; return false; }
        if (flags & 8 && csize == 0) { err = ".npz の形式に対応していません（データ記述子付き）"; return false; }
        size_t data = pos + 30 + nl + xl;
        if (data + csize > n) { err = ".npz が途中で切れています"; return false; }
        if (name.size() > 4 && name.compare(name.size() - 4, 4, ".npy") == 0) name.resize(name.size() - 4);
        NpyArray a;
        if (!parse_npy(buf.substr(data, csize), a, err)) return false;
        out[name] = std::move(a);
        pos = data + csize;
    }
    if (out.empty()) { err = ".npz の中身を読めませんでした"; return false; }
    return true;
}

bool to_floats(const NpyArray& a, std::vector<float>& v, size_t expect, const char* name, std::string& err) {
    size_t cnt = 1;
    for (auto s : a.shape) cnt *= s;
    if (expect && cnt != expect) {
        err = std::string(name) + " の大きさが合いません";
        return false;
    }
    v.resize(cnt);
    if (a.descr == "<f4") {
        if (a.data.size() < cnt * 4) { err = std::string(name) + " のデータが足りません"; return false; }
        std::memcpy(v.data(), a.data.data(), cnt * 4);
    } else if (a.descr == "<f8") {
        if (a.data.size() < cnt * 8) { err = std::string(name) + " のデータが足りません"; return false; }
        for (size_t i = 0; i < cnt; i++) {
            double d;
            std::memcpy(&d, a.data.data() + i * 8, 8);
            v[i] = (float)d;
        }
    } else {
        err = std::string(name) + " の型 " + a.descr + " には対応していません";
        return false;
    }
    return true;
}

std::string npy_string(const NpyArray& a) {
    // '<U5' などのUnicode文字列（UTF-32LE）
    if (a.descr.size() > 2 && a.descr[1] == 'U') {
        std::string s;
        for (size_t i = 0; i + 4 <= a.data.size(); i += 4) {
            uint32_t c = rd32((const unsigned char*)a.data.data() + i);
            if (!c) break;
            s += (char)c;
        }
        return s;
    }
    return a.data;
}

}  // namespace

bool NNUEModel::load(const std::string& path, std::string& err) {
    std::map<std::string, NpyArray> z;
    if (!read_npz(path, z, err)) return false;
    for (const char* k : {"ft_w", "ft_b", "l1_w", "l1_b", "l2_w", "l2_b", "out_w", "out_b"})
        if (!z.count(k)) { err = std::string("評価関数ファイルに ") + k + " がありません"; return false; }
    if (z.count("feature_set") && npy_string(z["feature_set"]) != "P2344") {
        err = "特徴量 " + npy_string(z["feature_set"]) + " 用の評価関数です（このエンジンは P2344）";
        return false;
    }
    auto& fw = z["ft_w"];
    if (fw.shape.size() != 2 || fw.shape[0] != (size_t)NUM_FEATURES) { err = "ft_w の形が違います"; return false; }
    H = (int)fw.shape[1];
    if (H <= 0 || H > MAX_HIDDEN || H % 8) { err = "隠れ層の大きさ " + std::to_string(H) + " には対応していません"; return false; }
    std::vector<float> ob, sc;
    if (!to_floats(fw, ft_w, (size_t)NUM_FEATURES * H, "ft_w", err)) return false;
    if (!to_floats(z["ft_b"], ft_b, H, "ft_b", err)) return false;
    if (!to_floats(z["l1_w"], l1_w, (size_t)32 * 2 * H, "l1_w", err)) return false;
    if (!to_floats(z["l1_b"], l1_b, 32, "l1_b", err)) return false;
    if (!to_floats(z["l2_w"], l2_w, 32 * 32, "l2_w", err)) return false;
    if (!to_floats(z["l2_b"], l2_b, 32, "l2_b", err)) return false;
    if (!to_floats(z["out_w"], out_w, 32, "out_w", err)) return false;
    if (!to_floats(z["out_b"], ob, 1, "out_b", err)) return false;
    out_b = ob[0];
    l1_wt.resize((size_t)2 * H * 32);
    for (int o = 0; o < 32; o++)
        for (int j = 0; j < 2 * H; j++) l1_wt[(size_t)j * 32 + o] = l1_w[(size_t)o * 2 * H + j];
    l2_wt.resize(32 * 32);
    for (int o = 0; o < 32; o++)
        for (int j = 0; j < 32; j++) l2_wt[j * 32 + o] = l2_w[o * 32 + j];
    scale = 600;
    if (z.count("scale") && to_floats(z["scale"], sc, 1, "scale", err)) scale = sc[0];
    return true;
}

void NNUEModel::refresh(const Position& pos, float* acc0, float* acc1) const {
    float* accs[2] = {acc0, acc1};
    int feats[64], n;
    for (int P = 0; P < 2; P++) {
        float* a = accs[P];
        std::memcpy(a, ft_b.data(), sizeof(float) * H);
        pos.active_features(P, feats, n);
        for (int i = 0; i < n; i++) {
            const float* w = &ft_w[(size_t)feats[i] * H];
            for (int j = 0; j < H; j++) a[j] += w[j];
        }
    }
}

float NNUEModel::forward(const float* acc_us, const float* acc_them) const {
    // 出力32個をまとめて足し込む形にすると、加算の順序を変えずにベクトル化でき、
    // ClippedReLU で 0 になった入力も飛ばせる
    // ClippedReLU した入力のうち 0 でないものの番号を分岐なしで集め、
    // その行だけを2系統に分けて足し込む（依存の連鎖を短くする）
    alignas(64) float x[2 * MAX_HIDDEN];
    alignas(64) int nz[2 * MAX_HIDDEN + 8];
    alignas(64) float h1[32];
    const float* wt = l1_wt.data();
#if defined(__AVX2__) && defined(__FMA__)
    // 8個ずつ「0より大きいか」のビットを取り、表引きでその番号をまとめて書き出す
    static const auto table = [] {
        std::array<std::array<int, 8>, 256> t{};
        for (int m = 0; m < 256; m++) {
            int c = 0;
            for (int i = 0; i < 8; i++)
                if (m >> i & 1) t[m][c++] = i;
        }
        return t;
    }();
    int n = 0;
    const __m256 zero = _mm256_setzero_ps(), one = _mm256_set1_ps(1.0f);
    for (int half = 0; half < 2; half++) {
        const float* a = half ? acc_them : acc_us;
        for (int j = 0; j < H; j += 8) {
            __m256 v = _mm256_min_ps(_mm256_max_ps(_mm256_loadu_ps(a + j), zero), one);
            _mm256_store_ps(x + half * H + j, v);
            int m = _mm256_movemask_ps(_mm256_cmp_ps(v, zero, _CMP_GT_OQ));
            __m256i idx = _mm256_add_epi32(_mm256_loadu_si256((const __m256i*)table[m].data()),
                                           _mm256_set1_epi32(half * H + j));
            _mm256_storeu_si256((__m256i*)(nz + n), idx);
            n += __builtin_popcount(m);
        }
    }
    __m256 s0 = _mm256_loadu_ps(&l1_b[0]), s1 = _mm256_loadu_ps(&l1_b[8]);
    __m256 s2 = _mm256_loadu_ps(&l1_b[16]), s3 = _mm256_loadu_ps(&l1_b[24]);
    __m256 t0 = zero, t1 = zero, t2 = zero, t3 = zero;
    int k = 0;
    for (; k + 1 < n; k += 2) {
        const __m256 xa = _mm256_set1_ps(x[nz[k]]), xb = _mm256_set1_ps(x[nz[k + 1]]);
        const float* wa = wt + (size_t)nz[k] * 32;
        const float* wb = wt + (size_t)nz[k + 1] * 32;
        s0 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa), s0);
        s1 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 8), s1);
        s2 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 16), s2);
        s3 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 24), s3);
        t0 = _mm256_fmadd_ps(xb, _mm256_loadu_ps(wb), t0);
        t1 = _mm256_fmadd_ps(xb, _mm256_loadu_ps(wb + 8), t1);
        t2 = _mm256_fmadd_ps(xb, _mm256_loadu_ps(wb + 16), t2);
        t3 = _mm256_fmadd_ps(xb, _mm256_loadu_ps(wb + 24), t3);
    }
    if (k < n) {
        const __m256 xa = _mm256_set1_ps(x[nz[k]]);
        const float* wa = wt + (size_t)nz[k] * 32;
        s0 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa), s0);
        s1 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 8), s1);
        s2 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 16), s2);
        s3 = _mm256_fmadd_ps(xa, _mm256_loadu_ps(wa + 24), s3);
    }
    _mm256_store_ps(h1, _mm256_add_ps(s0, t0));
    _mm256_store_ps(h1 + 8, _mm256_add_ps(s1, t1));
    _mm256_store_ps(h1 + 16, _mm256_add_ps(s2, t2));
    _mm256_store_ps(h1 + 24, _mm256_add_ps(s3, t3));
#else
    for (int j = 0; j < H; j++) x[j] = std::min(std::max(acc_us[j], 0.0f), 1.0f);
    for (int j = 0; j < H; j++) x[H + j] = std::min(std::max(acc_them[j], 0.0f), 1.0f);
    int n = 0;
    for (int j = 0; j < 2 * H; j++) {
        nz[n] = j;
        n += x[j] > 0.0f;
    }
    alignas(64) float h1b[32];
    for (int o = 0; o < 32; o++) h1[o] = l1_b[o], h1b[o] = 0.0f;
    int k = 0;
    for (; k + 1 < n; k += 2) {
        const float xa = x[nz[k]], xb = x[nz[k + 1]];
        const float* wa = wt + (size_t)nz[k] * 32;
        const float* wb = wt + (size_t)nz[k + 1] * 32;
        for (int o = 0; o < 32; o++) h1[o] += xa * wa[o];
        for (int o = 0; o < 32; o++) h1b[o] += xb * wb[o];
    }
    if (k < n) {
        const float xa = x[nz[k]];
        const float* wa = wt + (size_t)nz[k] * 32;
        for (int o = 0; o < 32; o++) h1[o] += xa * wa[o];
    }
    for (int o = 0; o < 32; o++) h1[o] += h1b[o];
#endif
    alignas(64) float h2[32];
    for (int o = 0; o < 32; o++) h2[o] = l2_b[o];
    for (int j = 0; j < 32; j++) {
        float x = std::min(std::max(h1[j], 0.0f), 1.0f);
        if (x == 0.0f) continue;
        const float* w = &l2_wt[j * 32];
        for (int o = 0; o < 32; o++) h2[o] += x * w[o];
    }
    float y = out_b;
    for (int j = 0; j < 32; j++) y += out_w[j] * std::min(std::max(h2[j], 0.0f), 1.0f);
    return y;
}

// ───────────── アキュムレータ ─────────────
void Accumulator::init(const NNUEModel* m, const Position& pos) {
    m_ = m;
    if (st_.size() < 160) st_.resize(160);
    top_ = 0;
    m_->refresh(pos, st_[0].acc[0], st_[0].acc[1]);
    st_[0].computed = true;
}

void Accumulator::push(const Dirty& d) {
    ++top_;
    if ((size_t)top_ >= st_.size()) st_.resize(st_.size() * 2);
    st_[top_].computed = false;
    st_[top_].null_move = false;
    st_[top_].dirty = d;
}

void Accumulator::push_null() {
    ++top_;
    if ((size_t)top_ >= st_.size()) st_.resize(st_.size() * 2);
    st_[top_].computed = false;
    st_[top_].null_move = true;
}

void Accumulator::ensure(int i) {
    int j = i;
    while (!st_[j].computed) j--;
    const int H = m_->H;
    for (int k = j + 1; k <= i; k++) {
        AccEntry& prev = st_[k - 1];
        AccEntry& cur = st_[k];
        for (int P = 0; P < 2; P++) {
            float* a = cur.acc[P];
            const float* pa = prev.acc[P];
            if (cur.null_move) {
                std::memcpy(a, pa, sizeof(float) * H);
                continue;
            }
            const Dirty& d = cur.dirty;
            const float* W = m_->ft_w.data();
            // コピーと差分の足し引きを1回の走査で行う（よくある形は 1〜2 個足して 1〜2 個引く）
            if (d.nadd == 1 && d.nrem == 1) {
                const float* a0 = W + (size_t)d.add[P][0] * H;
                const float* r0 = W + (size_t)d.rem[P][0] * H;
                for (int x = 0; x < H; x++) a[x] = pa[x] + a0[x] - r0[x];
            } else if (d.nadd == 2 && d.nrem == 2) {
                const float* a0 = W + (size_t)d.add[P][0] * H;
                const float* r0 = W + (size_t)d.rem[P][0] * H;
                const float* a1 = W + (size_t)d.add[P][1] * H;
                const float* r1 = W + (size_t)d.rem[P][1] * H;
                for (int x = 0; x < H; x++) a[x] = pa[x] + a0[x] - r0[x] + a1[x] - r1[x];
            } else {
                std::memcpy(a, pa, sizeof(float) * H);
                for (int q = 0; q < d.nadd; q++) {
                    const float* w = W + (size_t)d.add[P][q] * H;
                    for (int x = 0; x < H; x++) a[x] += w[x];
                }
                for (int q = 0; q < d.nrem; q++) {
                    const float* w = W + (size_t)d.rem[P][q] * H;
                    for (int x = 0; x < H; x++) a[x] -= w[x];
                }
            }
        }
        cur.computed = true;
    }
}

int Accumulator::evaluate(int side) {
    ensure(top_);
    const AccEntry& e = st_[top_];
    float y = side > 0 ? m_->forward(e.acc[0], e.acc[1]) : m_->forward(e.acc[1], e.acc[0]);
    return (int)(y * m_->scale);
}

}  // namespace shogi
