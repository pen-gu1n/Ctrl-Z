"""NNUE評価関数の推論（numpy, CPU）。

ネットの形:  特徴(2344) -> 256 (先手視点・後手視点で重み共有)
            -> [手番側256 | 相手側256] -> ClippedReLU -> 32 -> ClippedReLU -> 32 -> ClippedReLU -> 1
出力 y は「勝率のロジット」。評価値(点) = y * scale（scale=600）で、勝率 = sigmoid(y)。

第1層の出力（アキュムレータ）は、指し手で変わった特徴の重みだけを足し引きして更新する。
探索中に評価しないまま戻る手も多いので、差分を積んでおき、評価するときにまとめて反映する（遅延評価）。
"""
import numpy as np

from .features import FEATURE_SET, NUM_FEATURES, active_features


class NNUEModel:
    def __init__(self, ft_w, ft_b, l1_w, l1_b, l2_w, l2_b, out_w, out_b, scale=600.0):
        f32 = np.float32
        self.ft_w = np.ascontiguousarray(ft_w, dtype=f32)
        self.ft_b = np.ascontiguousarray(ft_b, dtype=f32).reshape(-1)
        self.hidden = self.ft_w.shape[1]
        if self.ft_w.shape[0] != NUM_FEATURES:
            raise ValueError("特徴量の数が一致しません: %d (期待値 %d)" % (self.ft_w.shape[0], NUM_FEATURES))
        H = self.hidden
        l1_w = np.asarray(l1_w, dtype=f32)
        if l1_w.shape[1] != 2 * H:
            raise ValueError("第2層の入力の大きさが第1層と合いません")
        # 手番が先手なら [acc0|acc1]、後手なら [acc1|acc0] を入力にする。
        # 入力を並べ替える代わりに、重みの列を入れ替えた行列を2つ用意しておく。
        self.l1_w = (np.ascontiguousarray(l1_w),
                     np.ascontiguousarray(np.concatenate([l1_w[:, H:], l1_w[:, :H]], axis=1)))
        self.l1_b = np.asarray(l1_b, dtype=f32).reshape(-1)
        self.l2_w = np.ascontiguousarray(l2_w, dtype=f32)
        self.l2_b = np.asarray(l2_b, dtype=f32).reshape(-1)
        self.out_w = np.asarray(out_w, dtype=f32).reshape(-1)
        self.out_b = float(np.asarray(out_b, dtype=f32).reshape(-1)[0])
        self.scale = float(scale)

    @staticmethod
    def load(path):
        z = np.load(path, allow_pickle=False)
        fs = str(z["feature_set"]) if "feature_set" in z else FEATURE_SET
        if fs != FEATURE_SET:
            raise ValueError("この評価関数ファイルは特徴量 %s 用です（このエンジンは %s）" % (fs, FEATURE_SET))
        return NNUEModel(z["ft_w"], z["ft_b"], z["l1_w"], z["l1_b"], z["l2_w"], z["l2_b"],
                         z["out_w"], z["out_b"], float(z["scale"]) if "scale" in z else 600.0)

    def save(self, path):
        H = self.hidden
        np.savez(path, ft_w=self.ft_w, ft_b=self.ft_b, l1_w=self.l1_w[0], l1_b=self.l1_b,
                 l2_w=self.l2_w, l2_b=self.l2_b, out_w=self.out_w, out_b=np.array([self.out_b], np.float32),
                 scale=np.array(self.scale), feature_set=np.array(FEATURE_SET), hidden=np.array(H))

    @staticmethod
    def random(hidden=256, seed=0):
        """テスト用のランダムな重み"""
        rng = np.random.default_rng(seed)
        return NNUEModel(rng.normal(0, 0.05, (NUM_FEATURES, hidden)), np.full(hidden, 0.5),
                         rng.normal(0, 0.1, (32, 2 * hidden)), np.zeros(32),
                         rng.normal(0, 0.2, (32, 32)), np.zeros(32),
                         rng.normal(0, 0.3, 32), np.zeros(1))

    def refresh(self, board):
        f0, f1 = active_features(board)
        acc = np.empty((2, self.hidden), dtype=np.float32)
        acc[0] = self.ft_b + self.ft_w[f0].sum(axis=0)
        acc[1] = self.ft_b + self.ft_w[f1].sum(axis=0)
        return acc

    def forward_acc(self, acc, side):
        x = np.clip(acc.reshape(-1), 0.0, 1.0)
        h = self.l1_w[0 if side > 0 else 1] @ x
        h += self.l1_b
        np.clip(h, 0.0, 1.0, out=h)
        h2 = self.l2_w @ h
        h2 += self.l2_b
        np.clip(h2, 0.0, 1.0, out=h2)
        return float(self.out_w @ h2) + self.out_b

    def evaluate_board(self, board):
        """差分更新を使わずに評価する（テスト・確認用）。手番側から見た点数。"""
        return int(self.forward_acc(self.refresh(board), board.side) * self.scale)


class Accumulator:
    """Boardに付けて使う。make/unmakeのたびに push/pop される。"""

    __slots__ = ("m", "W", "stack", "diffs")

    def __init__(self, model, board):
        self.m = model
        self.W = model.ft_w
        self.stack = [model.refresh(board)]
        self.diffs = [None]

    def push(self, add0, rem0, add1, rem1):
        self.stack.append(None)
        self.diffs.append((add0, rem0, add1, rem1))

    def push_null(self):
        # 盤面が変わらないのでアキュムレータを共有する（配列は作った後に書き換えないので安全）
        self.stack.append(self.current())
        self.diffs.append(None)

    def pop(self):
        self.stack.pop()
        self.diffs.pop()

    def current(self):
        st = self.stack
        if st[-1] is not None:
            return st[-1]
        i = len(st) - 1
        while st[i] is None:
            i -= 1
        W = self.W
        for j in range(i + 1, len(st)):
            add0, rem0, add1, rem1 = self.diffs[j]
            acc = st[j - 1].copy()
            a = acc[0]
            for f in add0:
                a += W[f]
            for f in rem0:
                a -= W[f]
            a = acc[1]
            for f in add1:
                a += W[f]
            for f in rem1:
                a -= W[f]
            st[j] = acc
        return st[-1]

    def evaluate(self, side):
        return int(self.m.forward_acc(self.current(), side) * self.m.scale)
