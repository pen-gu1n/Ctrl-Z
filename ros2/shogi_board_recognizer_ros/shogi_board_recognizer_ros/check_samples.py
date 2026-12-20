"""受け入れテスト（ROS 不要）: samples の写真を認識して gt.json と比べる

  ros2 run shogi_board_recognizer_ros check_samples --samples <samples フォルダ> --gt <gt.json>
    --rotate     180° 回した画像を rotate_180=True で認識し、回す前と同じ SFEN になるかも確かめる
    --invalid    盤を切った画像・盤のない画像で valid=False になるかも確かめる
"""
import argparse, glob, json, os, sys, time
import cv2
import numpy as np
from .core.recognizer import BoardRecognizer, board_to_sfen, index_to_square, square_to_index
from .node import default_model_path, load_image_file


def gt_sfen(g):
    sq = {(int(k[0]), int(k[1])): (v[0], v[1], 1.0) for k, v in g.items()}
    return board_to_sfen(sq)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--samples', required=True)
    ap.add_argument('--gt', required=True)
    ap.add_argument('--model', default='')
    ap.add_argument('--device', default='cuda')
    ap.add_argument('--rotate', action='store_true')
    ap.add_argument('--invalid', action='store_true')
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    rec = BoardRecognizer(args.model or default_model_path(), device=args.device)
    print('device:', rec.device_name())
    gt = json.load(open(args.gt, encoding='utf-8'))
    ok_b = ok_p = tot_p = ok_rot = n = 0
    times = []
    fails = []
    for b in sorted(gt):
        path = os.path.join(args.samples, f'{b}.jpg')
        if not os.path.exists(path):
            continue
        img = load_image_file(path)
        obs = rec.recognize(img)
        times.append(obs.elapsed)
        n += 1
        exp = gt_sfen(gt[b])
        g = {(int(k[0]), int(k[1])): (v[0], v[1]) for k, v in gt[b].items()}
        # 駒単位
        for sq, tv in g.items():
            tot_p += 1
            ok_p += obs.valid and sq in obs.squares and obs.squares[sq][:2] == tuple(tv)
        extra = [sq for sq in obs.squares if sq not in g]
        good = obs.valid and obs.board_sfen == exp
        ok_b += good
        if not good:
            fails.append(f'  {b}: valid={obs.valid} {obs.message} 認識={obs.board_sfen} 正解={exp} 余分={extra}')
        # confidence の並び: 駒のあるマスの確信度が、そのマスの番号に入っているか
        for (f, r), (typ, d, c) in obs.squares.items():
            assert abs(obs.confidence[square_to_index(f, r)] - c) < 1e-6
        if args.rotate:
            obs2 = rec.recognize(cv2.rotate(img, cv2.ROTATE_180), rotate_180=True)
            same = obs2.valid and obs2.board_sfen == obs.board_sfen
            ok_rot += same
            if not same:
                fails.append(f'  {b}: 180°回転で不一致 {obs2.board_sfen} / {obs2.message}')
    print(f'盤面一致: {ok_b}/{n}   駒単位: {ok_p}/{tot_p}   1枚あたり 平均 {np.mean(times) * 1000:.0f} ms / 最大 {np.max(times) * 1000:.0f} ms')
    if args.rotate:
        print(f'180°回転 (rotate_180=True) で同じ SFEN: {ok_rot}/{n}')
    assert index_to_square(4) == (5, 1) and index_to_square(0) == (9, 1) and index_to_square(80) == (1, 9)
    print('マス番号の対応: i=0→９一, i=4→５一, i=80→１九  OK')
    for s in fails:
        print(s)

    inv_ok = inv_n = 0
    if args.invalid:
        print('--- valid=false になるべき画像 ---')
        b = sorted(gt)[0]
        img = load_image_file(os.path.join(args.samples, f'{b}.jpg'))
        h, w = img.shape[:2]
        cases = {
            '右を切った': img[:, : int(w * 0.7)],
            '左を切った': img[:, int(w * 0.3):],
            '上を切った': img[int(h * 0.3):],
            '下を切った': img[: int(h * 0.7)],
            '盤なし（灰色）': np.full((1080, 1920, 3), 90, np.uint8),
            '盤なし（ノイズ）': np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), dtype=np.uint8),
            '空の画像': None,
        }
        for name, im in cases.items():
            for rot in (False, True):
                if rot and im is None:
                    continue
                src = cv2.rotate(im, cv2.ROTATE_180) if (rot and im is not None) else im
                o = rec.recognize(src, rotate_180=rot)
                inv_n += 1
                inv_ok += (not o.valid) and bool(o.message)
                print(f'  {name}{"（rotate_180）" if rot else ""}: valid={o.valid}  message={o.message}')
        print(f'valid=false になった: {inv_ok}/{inv_n}')
    passed = ok_b == n and (not args.rotate or ok_rot == n) and inv_ok == inv_n
    print('結果:', '合格' if passed else '不合格')
    sys.exit(0 if passed else 1)


if __name__ == '__main__':
    main()
