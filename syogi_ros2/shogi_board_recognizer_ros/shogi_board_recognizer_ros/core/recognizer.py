"""盤面認識の本体（ROS に依存しない部分）

既存の shogi_board_recognizer の Recognizer と同じ処理（盤検出 → 射影変換 → マスの切り出し →
ResNet18 で分類、180° 回転 TTA）に、次を足したもの:
  - 81 マスすべての確信度（空きマスは「駒なし」クラスの確率）
  - 認識できないときの valid=False と理由（盤なし・はみ出し・手やアームのかぶり）
  - カメラが後手側のときの 180° 回転
"""
from dataclasses import dataclass, field
import time

import cv2
import numpy as np

from . import board as B
from . import pieces as P
from .classes import NUM_CLASSES, SFEN, JP, from_index, flip_index

# マス番号 i (0..80) ↔ (筋, 段)。SFEN と同じ順: 一段目の９筋, ８筋, …, １筋, 二段目の９筋, …
def index_to_square(i):
    return 9 - (i % 9), i // 9 + 1


def square_to_index(file_, rank):
    return (rank - 1) * 9 + (9 - file_)


SIDE_JP = {'top': '上', 'bottom': '下', 'left': '左', 'right': '右'}
SIDE_ROT = {'top': 'bottom', 'bottom': 'top', 'left': 'right', 'right': 'left'}

OCC_THRESH = 0.12      # マス中央 70% の駒色占有率がこれ以上なら「駒あり候補」
GRID_TOL = 0.10        # 盤の端が画像の端にかかったとき、罫線のずれ（マス幅比）がこれ未満なら認識を続ける


@dataclass
class Observation:
    valid: bool
    board_sfen: str = ''
    confidence: list = field(default_factory=lambda: [0.0] * 81)
    message: str = ''
    squares: dict = field(default_factory=dict)     # (筋, 段) -> (駒種, 向き(+1先手/-1後手), 確信度)
    quad: object = None                             # 認識に使った画像上の盤の四隅
    warped: object = None                           # 真上視点に変換した盤
    image: object = None                            # 認識に使った画像（回転・縮小後）
    elapsed: float = 0.0


def board_to_sfen(squares):
    rows = []
    for r in range(1, 10):
        s, e = '', 0
        for f in range(9, 0, -1):
            if (f, r) in squares:
                if e:
                    s += str(e)
                    e = 0
                typ, d, _ = squares[(f, r)]
                c = SFEN[typ]
                s += c if d > 0 else c.lower()
            else:
                e += 1
        if e:
            s += str(e)
        rows.append(s)
    return '/'.join(rows)


def board_text(squares):
    kan = '〇一二三四五六七八九'
    zen = '０１２３４５６７８９'
    lines = [' ' + ''.join(f' {zen[f]}' for f in range(9, 0, -1)), '+' + '-' * 27 + '+']
    for r in range(1, 10):
        row = ''
        for f in range(9, 0, -1):
            if (f, r) in squares:
                typ, d, _ = squares[(f, r)]
                row += ('v' if d < 0 else ' ') + JP[typ]
            else:
                row += ' ・'
        lines.append('|' + row + '|' + kan[r])
    lines.append('+' + '-' * 27 + '+')
    return '\n'.join(lines)


def build_model():
    import torch.nn as nn
    import torchvision
    m = torchvision.models.resnet18(weights=None)
    m.fc = nn.Linear(m.fc.in_features, NUM_CLASSES)
    return m


class BoardRecognizer:
    def __init__(self, model_path, device='cuda', max_side=2560, logger=None):
        import torch
        self.torch = torch
        self.log = logger
        if device.startswith('cuda') and not torch.cuda.is_available():
            self._warn('CUDA が使えないため CPU で推論します')
            device = 'cpu'
        self.dev = torch.device(device)
        ck = torch.load(model_path, map_location='cpu', weights_only=False)
        self.model = build_model()
        self.model.load_state_dict(ck['state_dict'])
        self.model.to(self.dev).eval()
        self.input = int(ck.get('input', 128))
        self.mean = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1).to(self.dev)
        self.std = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1).to(self.dev)
        self.perm = [flip_index(i) for i in range(NUM_CLASSES)]
        self.max_side = max_side

    def _warn(self, s):
        if self.log:
            self.log.warning(s)
        else:
            print('警告:', s)

    def device_name(self):
        if self.dev.type == 'cuda':
            return 'cuda (' + self.torch.cuda.get_device_name(0) + ')'
        return 'cpu'

    # ---------- 分類 ----------
    def classify(self, crops_bgr):
        torch = self.torch
        if not crops_bgr:
            return np.zeros((0, NUM_CLASSES), np.float32)
        x = np.stack([cv2.cvtColor(cv2.resize(c, (self.input, self.input), interpolation=cv2.INTER_AREA),
                                   cv2.COLOR_BGR2RGB) for c in crops_bgr]).astype(np.float32) / 255
        with torch.inference_mode():
            x = torch.from_numpy(x).permute(0, 3, 1, 2).to(self.dev)
            x = (x - self.mean) / self.std
            p1 = torch.softmax(self.model(x), 1)
            p2 = torch.softmax(self.model(torch.flip(x, dims=[2, 3])), 1)[:, self.perm]
            p = (p1 + p2) / 2
        return p.float().cpu().numpy()

    # ---------- 認識 ----------
    def recognize(self, img_bgr, rotate_180=False):
        t0 = time.perf_counter()
        obs = self._recognize(img_bgr, rotate_180)
        obs.elapsed = time.perf_counter() - t0
        return obs

    def _recognize(self, img, rotate_180):
        if img is None or not hasattr(img, 'shape') or img.ndim != 3 or img.shape[0] < 32 or img.shape[1] < 32:
            return Observation(False, message='画像が読めません')
        if rotate_180:
            img = cv2.rotate(img, cv2.ROTATE_180)
        h, w = img.shape[:2]
        s = self.max_side / max(h, w)
        if s < 1:
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)

        det = B.detect_board_ex(img)
        if det is None or not _plausible_quad(det['quad'], img.shape):
            return Observation(False, message='盤が見つかりません', image=img)
        quad = det['quad']
        warped, _ = B.warp_board(img, quad)
        if det['partial']:
            sides = B.overflow_sides(quad, img.shape)
            if len(sides) >= 3:
                return Observation(False, message='盤が見つかりません', quad=quad, image=img)
            # 外枠だけが画像の端にかかっていて、マス目は全部写っているなら認識してよい
            ex, ey = B.grid_alignment(warped)
            if max(ex, ey) >= GRID_TOL:
                if rotate_180:   # メッセージはカメラ画像（回す前）の向きで伝える
                    sides = [SIDE_ROT[x] for x in sides]
                where = '・'.join(SIDE_JP[x] for x in sides) or '端'
                return Observation(False, message=f'盤が画像の{where}にはみ出しています', quad=quad, image=img)

        cells = P.board_cells(warped)
        occl = detect_occlusion(warped, cells, det['iou'])
        if occl:
            return Observation(False, message=occl, quad=quad, warped=warped, image=img)

        # 81 マスすべてを分類（駒あり候補は駒の重心、空きマスはマス中心で切り出す）
        crops, occupied = [], []
        for i in range(81):
            f, r = index_to_square(i)
            occ, cx, cy = cells[(f, r)]
            x0, y0, x1, y1 = B.cell_rect(f, r, margin=0.0)
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            if occ >= OCC_THRESH:
                cx = float(np.clip(cx, mx - B.CELL_W * 0.25, mx + B.CELL_W * 0.25))
                cy = float(np.clip(cy, my - B.CELL_H * 0.25, my + B.CELL_H * 0.25))
                occupied.append(True)
            else:
                cx, cy = mx, my
                occupied.append(False)
            crops.append(P.crop_at(warped, cx, cy))
        probs = self.classify(crops)

        squares, conf = {}, [0.0] * 81
        for i in range(81):
            p = probs[i]
            if occupied[i]:
                k = int(p.argmax())
                typ, d = from_index(k)
                if typ is not None:
                    squares[index_to_square(i)] = (typ, d, float(p[k]))
                    conf[i] = float(p[k])
                    continue
            conf[i] = float(p[0])     # 空きマス: 「駒なし」の確率
        return Observation(True, board_to_sfen(squares), conf, '', squares, quad, warped, img)


def _plausible_quad(quad, shape):
    """四角形が盤として妥当か（小さすぎ・つぶれすぎを除外）"""
    q = np.asarray(quad, np.float32)
    area = cv2.contourArea(q)
    if area < 0.04 * shape[0] * shape[1]:
        return False
    sides = [np.linalg.norm(q[(i + 1) % 4] - q[i]) for i in range(4)]
    if min(sides) < 1e-3:
        return False
    for a, b in ((sides[0], sides[2]), (sides[1], sides[3])):
        if max(a, b) / min(a, b) > 2.0:
            return False
    w = (sides[0] + sides[2]) / 2
    h = (sides[1] + sides[3]) / 2
    return 0.4 < w / h < 2.5


# ---------- 手・アームのかぶり検出 ----------
# 盤（白）でも駒（木目色）でもないもの、または駒にしては大きすぎる駒色の塊があれば「かぶっている」とみなす
PIECE_AREA_MM2 = 500.0       # 駒1枚の駒色部分の面積の目安 [mm^2]（実測の中央値 約470）

def occlusion_masks(warped):
    hsv = cv2.cvtColor(warped, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    piece = P.fill_mask(P.piece_mask(warped), 7)
    # 駒の内側（黒い文字・赤い文字）を駒に含める
    n, lab, st, _ = cv2.connectedComponentsWithStats(piece)
    piece_hull = np.zeros_like(piece)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < 200:
            continue
        pts = cv2.findNonZero((lab == i).astype(np.uint8))
        cv2.fillConvexPoly(piece_hull, cv2.convexHull(pts), 255)
    piece_hull = cv2.dilate(piece_hull, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    # 盤らしい: 彩度が低く、極端に暗くない（溝・影は灰色）
    boardish = (S < 45) & (V > 70)
    foreign = (~boardish) & (piece_hull == 0)
    foreign = foreign.astype(np.uint8) * 255
    foreign = cv2.morphologyEx(foreign, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    return piece, foreign


# 盤マスクと四角形の一致度がこれ未満なら、縁に何かがかぶっているとみなす。
# アームのカメラから斜めに見ると、奥の段の駒が盤の縁にかぶって 0.95 前後まで下がるので 0.94 にした（手はもっと大きく欠ける）
MIN_QUAD_IOU = 0.94
BORDER_BLOB_CELLS = 0.65     # 盤の外周に接する駒色の塊がこの面積（マス何個分）を超えたら手とみなす


def detect_occlusion(warped, cells=None, det_iou=None):
    """かぶりがあれば理由の文字列、なければ空文字"""
    px = B.PX_PER_MM
    cell_area = B.CELL_W * B.CELL_H
    # 0) 盤の輪郭が四角形からずれている（縁に手などが乗って白い領域が欠けている）
    if det_iou is not None and det_iou < MIN_QUAD_IOU:
        return '盤の縁に手やアームなどがかぶっています（盤の輪郭が四角形になりません）'
    # 1) 盤の外周から入り込んでいる駒色の塊（指・手）
    pm = P.fill_mask(P.piece_mask(warped), 7)
    pm = cv2.morphologyEx(pm, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(pm)
    H, W = pm.shape
    b = int(3 * px)
    for i in range(1, n):
        x, y, ww, hh, a = st[i]
        if (x <= b or y <= b or x + ww >= W - b or y + hh >= H - b) and a > BORDER_BLOB_CELLS * cell_area:
            return '盤の上に手やアームなどがかぶっています（盤の外から入り込んだ塊）'
    # マス目の範囲（＋少し外側）だけを見る
    x0, y0 = int(B.GX0 - 5 * px), int(B.GY0 - 5 * px)
    x1, y1 = int(B.GX0 + 9 * B.CELL_W + 5 * px), int(B.GY0 + 9 * B.CELL_H + 5 * px)
    x0, y0 = max(x0, 0), max(y0, 0)
    roi = warped[y0:y1, x0:x1]
    piece, foreign = occlusion_masks(roi)
    # 2) 盤でも駒でもない大きな塊（アーム、暗い影、服など）
    n, lab, st, _ = cv2.connectedComponentsWithStats(foreign)
    if any(st[i, cv2.CC_STAT_AREA] > 0.35 * cell_area for i in range(1, n)):
        return '盤の上に手やアームなどがかぶっています（盤・駒以外の物）'
    # 3) 駒にしては大きすぎる駒色の塊（手・指は駒と似た色）
    n, lab, st, _ = cv2.connectedComponentsWithStats(piece)
    lim = 3.2 * PIECE_AREA_MM2 * px * px
    for i in range(1, n):
        a = st[i, cv2.CC_STAT_AREA]
        bw, bh = st[i, cv2.CC_STAT_WIDTH], st[i, cv2.CC_STAT_HEIGHT]
        if a > lim or (bw > 2.3 * B.CELL_W and bh > 1.3 * B.CELL_H) or (bh > 2.3 * B.CELL_H and bw > 1.3 * B.CELL_W):
            return '盤の上に手やアームなどがかぶっています（駒より大きな塊）'
    return ''


# ---------- 確認用画像 ----------
def draw_debug(obs):
    """認識結果を描いた確認用画像（BGR）"""
    if obs.image is None:
        img = np.zeros((480, 640, 3), np.uint8)
    else:
        img = obs.image.copy()
    if obs.quad is not None:
        cv2.polylines(img, [np.asarray(obs.quad).astype(np.int32)], True, (0, 0, 255) if not obs.valid else (0, 200, 0), 6)
    if obs.warped is not None:
        vis = B.draw_grid(obs.warped)
        for (f, r), (typ, d, conf) in obs.squares.items():
            x0, y0, x1, y1 = B.cell_rect(f, r, 0)
            col = (200, 0, 0) if d > 0 else (0, 0, 220)
            cv2.rectangle(vis, (x0 + 2, y0 + 2), (x1 - 2, y1 - 2), col, 2)
            cv2.putText(vis, f'{typ}{"" if d > 0 else "v"} {conf:.2f}', (x0 + 3, y1 - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
        s = vis.shape[0] / img.shape[0]
        img = cv2.resize(img, (int(img.shape[1] * s), vis.shape[0]))
        out = np.hstack([img, vis])
    else:
        s = 1090 / img.shape[0]
        out = cv2.resize(img, (int(img.shape[1] * s), 1090))
    label = 'OK' if obs.valid else 'INVALID'
    cv2.rectangle(out, (0, 0), (260, 44), (0, 0, 0), -1)
    cv2.putText(out, f'{label} {obs.elapsed * 1000:.0f}ms', (8, 32), cv2.FONT_HERSHEY_SIMPLEX, 1.0,
                (0, 255, 0) if obs.valid else (0, 0, 255), 2)
    return out
