"""盤面検出と射影変換（syougiban.stl の寸法に基づく）"""
import cv2
import numpy as np

# syougiban.stl の寸法 [mm]
BOARD_W, BOARD_H = 332.5, 363.5     # 外枠（横=筋方向, 縦=段方向）
GRID_W, GRID_H = 316.3, 346.9       # 9x9 マス目の外周
PX_PER_MM = 3.0                     # 正規化画像の解像度
WARP_W, WARP_H = int(BOARD_W * PX_PER_MM), int(BOARD_H * PX_PER_MM)
GX0 = (BOARD_W - GRID_W) / 2 * PX_PER_MM
GY0 = (BOARD_H - GRID_H) / 2 * PX_PER_MM
CELL_W = GRID_W / 9 * PX_PER_MM
CELL_H = GRID_H / 9 * PX_PER_MM


def _order(pts):
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    c = pts.mean(0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    pts = pts[np.argsort(ang)]          # 角度順（画像座標で時計回り）
    s = pts.sum(1)
    k = int(np.argmin(s))               # 左上を先頭に
    return np.roll(pts, -k, axis=0)     # TL, TR, BR, BL


def board_mask(img, work=1280, vth=125):
    """白い盤の領域マスク（駒や溝で空いた穴は埋める）"""
    h, w = img.shape[:2]
    sc = work / max(h, w)
    small = cv2.resize(img, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    S, V = hsv[..., 1], hsv[..., 2]
    m = ((S < 40) & (V > vth)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    # 盤に接している白い物（紙など）を細いところで切り離す
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return None, sc
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    m = (lab == i).astype(np.uint8) * 255
    # 穴埋め（駒・溝・影）
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    m = np.zeros_like(m)
    cv2.drawContours(m, cnts, -1, 255, -1)
    return m, sc


def detect_board(img):
    """盤の四隅（元画像座標, TL,TR,BR,BL）と、盤が画像端で切れているかを返す。
    明るさのしきい値を何通りか試し、マスクと四角形の一致度(IoU)が最も高いものを採用"""
    best = None
    for vth in (110, 125, 140, 155):
        r = _detect_once(img, vth)
        if r is not None and (best is None or r[2] > best[2]):
            best = r
    if best is None:
        return None, True
    return best[0], best[1]


def detect_board_ex(img):
    """detect_board の詳細版。None（盤なし）か dict(quad, partial, iou) を返す"""
    best = None
    for vth in (110, 125, 140, 155):
        r = _detect_once(img, vth)
        if r is not None and (best is None or r[2] > best[2]):
            best = r
    if best is None:
        return None
    return dict(quad=best[0], partial=best[1], iou=float(best[2]))


def overflow_sides(quad, shape, tol_frac=0.01):
    """盤（四角形）が画像のどの端にかかって/はみ出しているか。'top','bottom','left','right' のリスト"""
    hh, ww = shape[:2]
    tol = tol_frac * max(ww, hh)
    q = np.asarray(quad, np.float32)
    sides = []
    for name, ax, lim in (('top', 1, 0), ('bottom', 1, hh - 1), ('left', 0, 0), ('right', 0, ww - 1)):
        v = q[:, ax]
        near = np.abs(v - lim) < tol
        out = (v < -tol) if lim == 0 else (v > lim + tol)
        if np.any(out) or near.sum() >= 2:
            sides.append(name)
    return sides


def _detect_once(img, vth):
    m, sc = board_mask(img, vth=vth)
    if m is None:
        return None
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cnts, key=cv2.contourArea)
    hull = cv2.convexHull(c)
    peri = cv2.arcLength(hull, True)
    quad = None
    for eps in np.linspace(0.005, 0.08, 60):
        ap = cv2.approxPolyDP(hull, eps * peri, True)
        if len(ap) == 4:
            quad = ap.reshape(4, 2).astype(np.float32)
            break
    if quad is None:
        rect = cv2.minAreaRect(hull)
        quad = cv2.boxPoints(rect).astype(np.float32)
    # 4辺を輪郭点への直線フィットで精密化
    quad = _refine_quad(hull.reshape(-1, 2).astype(np.float32), _order(quad))
    hh, ww = m.shape
    # 盤が画像外にはみ出しているか: 四角形の辺が画像の端に沿っている／角が画像外
    q = _order(quad)
    tol = 0.01 * max(ww, hh)
    out_corner = np.any((q[:, 0] < -tol) | (q[:, 0] > ww - 1 + tol) | (q[:, 1] < -tol) | (q[:, 1] > hh - 1 + tol))
    along = False
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        for ax, lim in ((0, 0), (0, ww - 1), (1, 0), (1, hh - 1)):
            if abs(a[ax] - lim) < tol and abs(b[ax] - lim) < tol:
                along = True
    touch = out_corner or along
    poly = np.zeros_like(m); cv2.fillConvexPoly(poly, q.astype(np.int32), 255)
    inter = np.count_nonzero(poly & m); union = np.count_nonzero(poly | m)
    return q / sc, bool(touch), inter / max(union, 1)


def _refine_quad(pts, quad):
    lines = []
    for i in range(4):
        a, b = quad[i], quad[(i + 1) % 4]
        d = b - a
        L = np.linalg.norm(d) + 1e-6
        n = np.array([-d[1], d[0]]) / L
        dist = np.abs((pts - a) @ n)
        t = ((pts - a) @ (d / L)) / L
        sel = pts[(dist < 0.02 * L + 3) & (t > 0.1) & (t < 0.9)]
        if len(sel) < 10:
            lines.append(None)
            continue
        vx, vy, x0, y0 = cv2.fitLine(sel, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    out = quad.copy()
    for i in range(4):
        l1, l2 = lines[(i - 1) % 4], lines[i]
        if l1 is None or l2 is None:
            continue
        A = np.array([l1[1], -l2[1]]).T
        try:
            s = np.linalg.solve(A, l2[0] - l1[0])
        except np.linalg.LinAlgError:
            continue
        out[i] = l1[0] + s[0] * l1[1]
    return out


def warp_board(img, quad):
    dst = np.array([[0, 0], [WARP_W - 1, 0], [WARP_W - 1, WARP_H - 1], [0, WARP_H - 1]], np.float32)
    H = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    return cv2.warpPerspective(img, H, (WARP_W, WARP_H), flags=cv2.INTER_AREA), H


def cell_rect(file_, rank, margin=0.25):
    """file_: 筋 1..9（右が1）, rank: 段 1..9（上が一）。正規化画像上の切り出し矩形"""
    col = 9 - file_
    row = rank - 1
    x0 = GX0 + col * CELL_W
    y0 = GY0 + row * CELL_H
    mx, my = CELL_W * margin, CELL_H * margin
    return int(round(x0 - mx)), int(round(y0 - my)), int(round(x0 + CELL_W + mx)), int(round(y0 + CELL_H + my))


def crop_cell(warped, file_, rank, size=96, margin=0.25):
    x0, y0, x1, y1 = cell_rect(file_, rank, margin)
    pad = 40
    big = cv2.copyMakeBorder(warped, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    c = big[y0 + pad:y1 + pad, x0 + pad:x1 + pad]
    return cv2.resize(c, (size, size), interpolation=cv2.INTER_AREA)


def draw_grid(warped):
    out = warped.copy()
    for i in range(10):
        x = int(GX0 + i * CELL_W); y = int(GY0 + i * CELL_H)
        cv2.line(out, (x, int(GY0)), (x, int(GY0 + 9 * CELL_H)), (0, 0, 255), 1)
        cv2.line(out, (int(GX0), y), (int(GX0 + 9 * CELL_W), y), (0, 0, 255), 1)
    return out


def grid_alignment(warped):
    """正規化した盤画像で、内側の罫線（各方向 8 本）が予定の位置からどれだけずれているか。
    (横方向のずれ, 縦方向のずれ) をマスの幅に対する比の中央値で返す。0.1 未満ならマス目が正しく合っている"""
    g = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    bh = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))).astype(np.float32)
    res = []
    for axis in ('x', 'y'):
        if axis == 'x':
            prof = bh[int(GY0):int(GY0 + 9 * CELL_H)].mean(0)
            exp, cw = [GX0 + k * CELL_W for k in range(1, 9)], CELL_W
        else:
            prof = bh[:, int(GX0):int(GX0 + 9 * CELL_W)].mean(1)
            exp, cw = [GY0 + k * CELL_H for k in range(1, 9)], CELL_H
        prof = cv2.GaussianBlur(prof.reshape(-1, 1), (1, 7), 0).ravel()
        errs = []
        for e in exp:
            a, b = int(max(e - 0.3 * cw, 0)), int(min(e + 0.3 * cw, len(prof) - 1))
            k = int(prof[a:b].argmax())
            errs.append(abs(a + k - e) / cw)
        res.append(float(np.median(errs)))
    return tuple(res)
