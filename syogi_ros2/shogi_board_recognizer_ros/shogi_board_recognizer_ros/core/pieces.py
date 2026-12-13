"""駒領域の抽出と切り出し"""
import cv2
import numpy as np
from . import board as B

CROP = 112          # 分類器入力サイズ
CROP_MM = 46.0      # 切り出し窓の一辺 [mm]（マス 35x39mm より少し大きい）


def piece_mask(img_bgr):
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    m = (((H <= 22) | (H >= 165)) & (S >= 42) & (V >= 70)).astype(np.uint8) * 255
    return m


def fill_mask(m, k):
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, ker)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(3, k // 2), max(3, k // 2))))
    return m


def board_cells(warped):
    """各マスの占有率と駒重心を返す。dict[(筋,段)] = (占有率, cx, cy)"""
    m = fill_mask(piece_mask(warped), 7)
    out = {}
    for f in range(1, 10):
        for r in range(1, 10):
            x0, y0, x1, y1 = B.cell_rect(f, r, margin=0.0)
            # 中央 70% 領域で占有率を測る
            ix0 = int(x0 + (x1 - x0) * 0.15); ix1 = int(x1 - (x1 - x0) * 0.15)
            iy0 = int(y0 + (y1 - y0) * 0.15); iy1 = int(y1 - (y1 - y0) * 0.15)
            sub = m[iy0:iy1, ix0:ix1]
            occ = float((sub > 0).mean())
            ys, xs = np.nonzero(m[y0:y1, x0:x1])
            if len(xs) > 20:
                cx, cy = x0 + xs.mean(), y0 + ys.mean()
            else:
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            out[(f, r)] = (occ, cx, cy)
    return out


def crop_at(warped, cx, cy, size=CROP):
    half = CROP_MM * B.PX_PER_MM / 2
    src = np.float32([[cx - half, cy - half], [cx + half, cy - half], [cx - half, cy + half]])
    dst = np.float32([[0, 0], [size, 0], [0, size]])
    A = cv2.getAffineTransform(src, dst)
    return cv2.warpAffine(warped, A, (size, size), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)


def board_crops(warped, occ_thresh=0.12):
    """占有マスの切り出し画像を返す: list[((筋,段), crop)]"""
    cells = board_cells(warped)
    res = []
    for (f, r), (occ, cx, cy) in cells.items():
        if occ >= occ_thresh:
            # 重心がマス中心から離れすぎないよう制限
            x0, y0, x1, y1 = B.cell_rect(f, r, margin=0.0)
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            cx = float(np.clip(cx, mx - B.CELL_W * 0.25, mx + B.CELL_W * 0.25))
            cy = float(np.clip(cy, my - B.CELL_H * 0.25, my + B.CELL_H * 0.25))
            res.append(((f, r), crop_at(warped, cx, cy), occ))
    return res


# ---------- 盤に正対していない画像（駒単体の写真など）用 ----------

def free_pieces(img_bgr, min_area_frac=0.0004, max_area_frac=0.25):
    """画像中の駒らしき領域を探し、先端が上を向くよう回転した切り出しを返す。
    戻り値: list[dict(crop, height_px, angle, center, score)]"""
    h, w = img_bgr.shape[:2]
    k = max(5, int(min(h, w) * 0.012) | 1)
    m = fill_mask(piece_mask(img_bgr), k)
    # 穴埋め
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cnts:
        a = cv2.contourArea(c)
        if a < min_area_frac * h * w or a > max_area_frac * h * w:
            continue
        hull = cv2.convexHull(c)
        sol = a / max(cv2.contourArea(hull), 1)
        if sol < 0.80:
            continue
        (cx, cy), (rw, rh), ang = cv2.minAreaRect(hull)
        if rw > rh:              # 長辺を縦に
            rw, rh = rh, rw
            ang += 90
        asp = rh / max(rw, 1)
        if not (0.95 < asp < 1.6):
            continue
        # 長軸を縦にする回転
        M = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)
        filled = np.zeros_like(m); cv2.drawContours(filled, [hull], -1, 255, -1)
        rot_m = cv2.warpAffine(filled, M, (w, h), flags=cv2.INTER_NEAREST)
        ys, xs = np.nonzero(rot_m)
        if len(ys) < 50:
            continue
        y0, y1 = ys.min(), ys.max(); ph = y1 - y0 + 1
        top = rot_m[y0:y0 + int(ph * 0.2)].sum(1) / 255
        bot = rot_m[y1 - int(ph * 0.2):y1 + 1].sum(1) / 255
        tip_up = top.mean() < bot.mean()
        ratio = min(top.mean(), bot.mean()) / max(top.mean(), bot.mean(), 1)
        if not tip_up:
            ang += 180
        out.append(dict(center=(float(cx), float(cy)), angle=float(ang), height_px=float(ph),
                        area=float(a), solidity=float(sol), tip_ratio=float(ratio)))
    return out


# 盤上の駒で測った「駒の高さ / 切り出し窓」の比（measure で更新）
PIECE_H_OVER_CROP = 0.70


def free_crop(img_bgr, p, size=CROP, extra_rot=0.0, scale=1.0):
    cx, cy = p['center']
    side = p['height_px'] / PIECE_H_OVER_CROP * scale
    M = cv2.getRotationMatrix2D((cx, cy), p['angle'] + extra_rot, size / side)
    M[0, 2] += size / 2 - cx
    M[1, 2] += size / 2 - cy
    return cv2.warpAffine(img_bgr, M, (size, size), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)


def tip_direction(crop):
    """盤に正対した切り出しで、駒の先端が上(+1)か下(-1)かを形状から推定"""
    m = fill_mask(piece_mask(crop), 5)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return 0, 0.0
    h, w = m.shape
    d2 = [((st[i, 0] + st[i, 2] / 2 - w / 2) ** 2 + (st[i, 1] + st[i, 3] / 2 - h / 2) ** 2, i) for i in range(1, n) if st[i, 4] > 50]
    if not d2:
        return 0, 0.0
    i = min(d2)[1]
    mm = (lab == i).astype(np.uint8)
    hull = cv2.convexHull(cv2.findNonZero(mm))
    f = np.zeros_like(mm); cv2.drawContours(f, [hull], -1, 1, -1)
    ys = np.nonzero(f.sum(1))[0]
    y0, y1 = ys.min(), ys.max(); ph = y1 - y0 + 1
    top = f[y0:y0 + max(2, int(ph * 0.2))].sum(1).mean()
    bot = f[y1 - max(2, int(ph * 0.2)):y1 + 1].sum(1).mean()
    conf = abs(bot - top) / max(top, bot, 1)
    return (1 if top < bot else -1), float(conf)
