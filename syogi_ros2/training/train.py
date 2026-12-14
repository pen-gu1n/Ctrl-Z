#!/usr/bin/env python3
"""教師データからNNUE評価関数を学習し、エンジンが読める .npz に書き出す（PyTorch, GPU推奨）。

  python3 train.py data/*.tsv --out nnue.npz --epochs 30 --device cuda

目標値:  λ * sigmoid(教師の評価値 / 600) + (1-λ) * 実際の勝敗
損失  :  ネットの出力(勝率のロジット)との2値交差エントロピー
"""
import argparse
import glob
import math
import multiprocessing as mp
import os
import sys
import time

import numpy as np
import torch
import torch.nn as nn

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shogi_engine"))
from shogi_engine.core import Board, active_features  # noqa: E402
from shogi_engine.core.notation import sq_of  # noqa: E402
from shogi_engine.core.features import MAX_ACTIVE, NUM_FEATURES  # noqa: E402
from shogi_engine.core.nnue import NNUEModel  # noqa: E402

SCALE = 600.0
PAD = NUM_FEATURES  # 埋め草の特徴番号（重み0の行）


# ─────────────── データ ───────────────
def _featurize(lines, skip_captures=True):
    n = len(lines)
    us = np.full((n, MAX_ACTIVE), PAD, np.int16)
    them = np.full((n, MAX_ACTIVE), PAD, np.int16)
    score = np.zeros(n, np.float32)
    result = np.zeros(n, np.float32)
    k = 0
    for line in lines:
        parts = line.rstrip("\n").split("\t")
        if len(parts) not in (3, 4):
            continue
        try:
            b = Board.from_sfen(parts[0])
        except (ValueError, KeyError):
            continue
        if skip_captures and len(parts) == 4:
            mv = parts[3]
            # 最善手が駒を取る手の局面は使わない（打つ手 "P*5e" は取らない。移動先のマスに駒があれば取る手）
            if len(mv) >= 4 and mv[1] != "*" and "1" <= mv[2] <= "9" and "a" <= mv[3] <= "i":
                if b.b[sq_of(int(mv[2]), "abcdefghi".index(mv[3]) + 1)]:
                    continue
        f0, f1 = active_features(b)
        a, c = (f0, f1) if b.side > 0 else (f1, f0)
        us[k, :len(a)] = a[:MAX_ACTIVE]
        them[k, :len(c)] = c[:MAX_ACTIVE]
        score[k] = float(parts[1])
        result[k] = float(parts[2])
        k += 1
    return us[:k], them[:k], score[:k], result[:k]


def load_dataset(patterns, cache=None, workers=None, skip_captures=True):
    if cache and os.path.exists(cache):
        z = np.load(cache)
        print("キャッシュを読み込みました: %s（%d局面）" % (cache, len(z["score"])))
        return z["us"], z["them"], z["score"], z["result"]
    files = sorted({f for p in patterns for f in glob.glob(os.path.expanduser(p))})
    if not files:
        sys.exit("教師データが見つかりません: %s" % " ".join(patterns))
    lines = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            lines.extend(fh.readlines())
    print("%dファイル, %d局面を特徴量に変換します..." % (len(files), len(lines)))
    t0 = time.time()
    chunks = [lines[i:i + 20000] for i in range(0, len(lines), 20000)]
    with mp.Pool(workers or os.cpu_count()) as pool:
        parts = pool.starmap(_featurize, [(c, skip_captures) for c in chunks])
    us, them, score, result = (np.concatenate([p[i] for p in parts]) for i in range(4))
    print("変換完了: %d局面 (%.0f秒)" % (len(score), time.time() - t0))
    if cache:
        np.savez(cache, us=us, them=them, score=score, result=result)
    return us, them, score, result


# ─────────────── モデル ───────────────
class NNUE(nn.Module):
    def __init__(self, hidden=256):
        super().__init__()
        self.hidden = hidden
        self.ft = nn.EmbeddingBag(NUM_FEATURES + 1, hidden, mode="sum", padding_idx=PAD)
        self.ft_bias = nn.Parameter(torch.full((hidden,), 0.5))
        self.l1 = nn.Linear(2 * hidden, 32)
        self.l2 = nn.Linear(32, 32)
        self.out = nn.Linear(32, 1)
        with torch.no_grad():
            self.ft.weight.uniform_(-0.05, 0.05)
            self.ft.weight[PAD].zero_()

    def forward(self, us, them):
        a = self.ft(us) + self.ft_bias
        b = self.ft(them) + self.ft_bias
        x = torch.clamp(torch.cat([a, b], dim=1), 0.0, 1.0)
        x = torch.clamp(self.l1(x), 0.0, 1.0)
        x = torch.clamp(self.l2(x), 0.0, 1.0)
        return self.out(x).squeeze(1)

    def to_numpy_model(self):
        g = lambda t: t.detach().float().cpu().numpy()  # noqa: E731
        return NNUEModel(g(self.ft.weight)[:NUM_FEATURES], g(self.ft_bias), g(self.l1.weight), g(self.l1.bias),
                         g(self.l2.weight), g(self.l2.bias), g(self.out.weight).reshape(-1), g(self.out.bias),
                         scale=SCALE)

    @staticmethod
    def from_numpy_model(m):
        net = NNUE(m.hidden)
        with torch.no_grad():
            net.ft.weight[:NUM_FEATURES] = torch.from_numpy(m.ft_w)
            net.ft_bias[:] = torch.from_numpy(m.ft_b)
            net.l1.weight[:] = torch.from_numpy(m.l1_w[0])
            net.l1.bias[:] = torch.from_numpy(m.l1_b)
            net.l2.weight[:] = torch.from_numpy(m.l2_w)
            net.l2.bias[:] = torch.from_numpy(m.l2_b)
            net.out.weight[:] = torch.from_numpy(m.out_w).reshape(1, -1)
            net.out.bias[:] = m.out_b
        return net


# ─────────────── 学習 ───────────────
def main():
    ap = argparse.ArgumentParser(description="NNUE評価関数を学習する")
    ap.add_argument("data", nargs="+", help="gen_data.py が作ったTSV（ワイルドカード可）")
    ap.add_argument("--out", default="nnue.npz", help="書き出す評価関数ファイル")
    ap.add_argument("--cache", help="特徴量に変換したデータのキャッシュ（.npz）。2回目以降が速くなる")
    ap.add_argument("--init", help="既存の評価関数ファイルから学習を続ける")
    ap.add_argument("--hidden", type=int, default=256)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--batch", type=int, default=8192)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--lam", type=float, default=0.8, help="教師の評価値と実際の勝敗の混ぜ具合（1で評価値のみ）")
    ap.add_argument("--clip", type=float, default=3000, help="これを超える評価値の局面は使わない")
    ap.add_argument("--keep-captures", action="store_true",
                    help="教師の最善手が駒を取る手の局面も使う（既定では除く。最善手の列がないデータはすべて使う）")
    ap.add_argument("--val", type=float, default=0.02, help="検証用に取り分ける割合")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    us, them, score, result = load_dataset(args.data, args.cache, skip_captures=not args.keep_captures)
    keep = np.abs(score) < args.clip
    us, them, score, result = us[keep], them[keep], score[keep], result[keep]
    n = len(score)
    if n < 100:
        sys.exit("学習に使える局面が少なすぎます（%d局面）" % n)
    target = args.lam / (1.0 + np.exp(-score / SCALE)) + (1.0 - args.lam) * result

    dev = torch.device(args.device)
    perm = np.random.default_rng(args.seed).permutation(n)
    n_val = max(1, int(n * args.val))
    T = lambda a: torch.from_numpy(np.ascontiguousarray(a)).to(dev)  # noqa: E731
    US, TH, TG = T(us[perm]), T(them[perm]), T(target[perm].astype(np.float32))
    tr_idx = torch.arange(n_val, n, device=dev)
    va_idx = torch.arange(0, n_val, device=dev)
    print("学習 %d局面 / 検証 %d局面, device=%s" % (n - n_val, n_val, dev))

    net = (NNUE.from_numpy_model(NNUEModel.load(args.init)) if args.init else NNUE(args.hidden)).to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    steps = args.epochs * math.ceil(len(tr_idx) / args.batch)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, steps), eta_min=args.lr * 0.05)
    lossf = nn.BCEWithLogitsLoss()

    def batch(idx):
        return US[idx].long(), TH[idx].long(), TG[idx]

    def evaluate():
        net.eval()
        tot, cnt = 0.0, 0
        with torch.no_grad():
            for i in range(0, len(va_idx), 65536):
                u, t, y = batch(va_idx[i:i + 65536])
                tot += lossf(net(u, t), y).item() * len(y)
                cnt += len(y)
        net.train()
        return tot / cnt

    # 目標値そのものを出力したときの損失（これより下がるほど良い。0にはならない）
    y = torch.from_numpy(target[perm][:n_val].astype(np.float64)).clamp(1e-7, 1 - 1e-7)
    floor = float(-(y * y.log() + (1 - y) * (1 - y).log()).mean())
    best = float("inf")
    for ep in range(1, args.epochs + 1):
        t0 = time.time()
        order = tr_idx[torch.randperm(len(tr_idx), device=dev)]
        tot, cnt = 0.0, 0
        for i in range(0, len(order), args.batch):
            u, t, yb = batch(order[i:i + args.batch])
            loss = lossf(net(u, t), yb)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
            tot += loss.item() * len(yb)
            cnt += len(yb)
        vl = evaluate()
        mark = ""
        if vl < best:
            best = vl
            net.to_numpy_model().save(args.out)
            mark = "  -> 保存"
        print("epoch %3d  train %.5f  val %.5f  (下限 %.5f)  %.1f秒%s" % (
            ep, tot / cnt, vl, floor, time.time() - t0, mark), flush=True)

    # 書き出したファイルを読み直し、エンジン側（numpy）の推論とPyTorchの出力が一致するか確かめる
    import random
    m = NNUEModel.load(args.out)
    net = NNUE.from_numpy_model(m).to(dev).eval()
    rng = random.Random(1)
    b = Board.from_sfen("startpos")
    for _ in range(30):
        b.make(rng.choice(b.legal_moves()))
    f0, f1 = active_features(b)
    a, c = (f0, f1) if b.side > 0 else (f1, f0)
    with torch.no_grad():
        y_torch = net(torch.tensor([a], device=dev), torch.tensor([c], device=dev)).item() * SCALE
    print("書き出し完了: %s" % os.path.abspath(args.out))
    print("確認: PyTorch %.1f点 / エンジン(numpy) %d点  （ほぼ同じなら正常）" % (y_torch, m.evaluate_board(b)))


if __name__ == "__main__":
    main()
