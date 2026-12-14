"""受け入れテスト（ROS 2 経由）: カメラの代わりに写真を一定の速さで配信し、認識ノードの出力を確かめる

  ros2 run shogi_board_recognizer_ros pipeline_check --samples <フォルダ> --gt <gt.json> --fps 10 --seconds 20
    --same   同じ写真を送り続け、毎回同じ結果になるかを確かめる

確かめること:
  - 配信の回数が max_rate 以下か
  - 配信された盤面が、その header.stamp の画像のものか（正解と一致）
  - 配信された盤面が古くないか（stamp から配信までの遅れ）
"""
import argparse, json, os, sys, time, threading
import cv2
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from syogi_interfaces.msg import BoardObservation
from .node import bgr_to_imgmsg, load_image_file
from .check_samples import gt_sfen


def stamp_key(st):
    return st.sec * 1_000_000_000 + st.nanosec


class Checker(Node):
    def __init__(self, a):
        super().__init__('pipeline_check')
        self.a = a
        gt = json.load(open(a.gt, encoding='utf-8'))
        names = [b for b in sorted(gt) if os.path.exists(os.path.join(a.samples, f'{b}.jpg'))][: a.images]
        if a.same:
            names = names[:1]
        self.frames = []
        for b in names:
            img = load_image_file(os.path.join(a.samples, f'{b}.jpg'))
            s = a.width / img.shape[1]
            img = cv2.resize(img, (a.width, int(img.shape[0] * s)), interpolation=cv2.INTER_AREA)
            self.frames.append((b, img, gt_sfen(gt[b])))
        self.pub = self.create_publisher(Image, a.topic, qos_profile_sensor_data)
        self.sub = self.create_subscription(BoardObservation, 'shogi/board_observation', self.on_obs, 10)
        self.sent = {}       # stamp -> (写真名, 正解SFEN, 送信時刻)
        self.got = []
        self.i = 0
        self.t0 = time.monotonic()
        self.timer = self.create_timer(1.0 / a.fps, self.send)

    def send(self):
        if time.monotonic() - self.t0 > self.a.seconds:
            return
        # 写真は hold 枚ごとに切り替える（盤面が変わったときに最新の画像の結果が出るか）
        b, img, exp = self.frames[(self.i // self.a.hold) % len(self.frames)]
        self.i += 1
        h = Image().header
        h.stamp = self.get_clock().now().to_msg()
        h.frame_id = 'test_camera'
        self.sent[stamp_key(h.stamp)] = (b, exp, time.monotonic())
        self.pub.publish(bgr_to_imgmsg(img, h))

    def on_obs(self, m):
        k = stamp_key(m.header.stamp)
        now = time.monotonic()
        if k not in self.sent:
            return
        b, exp, ts = self.sent[k]
        # 配信時点で、送信済みの画像のうちどれだけ新しいものがあったか（処理中に届いた分は除く）
        newer = sum(1 for kk, v in self.sent.items() if kk > k)
        self.got.append(dict(t=now, img=b, ok=m.valid and m.board_sfen == exp, valid=m.valid, sfen=m.board_sfen,
                             lag=now - ts, newer=newer, msg=m.message))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--samples', required=True)
    ap.add_argument('--gt', required=True)
    ap.add_argument('--topic', default='/image_raw')
    ap.add_argument('--fps', type=float, default=10.0)
    ap.add_argument('--seconds', type=float, default=20.0)
    ap.add_argument('--hold', type=int, default=15, help='同じ写真を何枚続けて送るか')
    ap.add_argument('--images', type=int, default=6)
    ap.add_argument('--width', type=int, default=1920, help='送る画像の幅（カメラ相当）')
    ap.add_argument('--max-rate', type=float, default=2.0, help='認識ノードの max_rate（判定用）')
    ap.add_argument('--same', action='store_true')
    a, rest = ap.parse_known_args()
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    rclpy.init(args=rest)
    node = Checker(a)
    end = time.monotonic() + a.seconds + 5.0
    while rclpy.ok() and time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.05)
    g = node.got
    print(f'送った画像: {node.i} 枚（{a.fps} 枚/秒, 幅 {a.width}px）  受け取った認識結果: {len(g)} 件')
    ok = True
    if len(g) >= 2:
        dur = g[-1]['t'] - g[0]['t']
        rate = (len(g) - 1) / dur if dur > 0 else 0
        gaps = np.diff([x['t'] for x in g])
        print(f'配信の速さ: 平均 {rate:.2f} 回/秒（max_rate={a.max_rate}）, 最短間隔 {gaps.min() * 1000:.0f} ms')
        ok &= rate <= a.max_rate * 1.05
    n_ok = sum(x['ok'] for x in g)
    print(f'その stamp の画像の正解と一致: {n_ok}/{len(g)}')
    ok &= n_ok == len(g) and len(g) > 0
    lags = np.array([x['lag'] for x in g]) if g else np.zeros(1)
    print(f'stamp から配信までの遅れ: 平均 {lags.mean() * 1000:.0f} ms / 最大 {lags.max() * 1000:.0f} ms')
    if a.same:
        s = {x['sfen'] for x in g}
        print(f'同じ写真を送り続けたときの結果の種類: {len(s)}（1 なら毎回同じ）')
        ok &= len(s) == 1
    for x in g:
        if not x['ok']:
            print('  不一致:', x['img'], x['valid'], x['sfen'], x['msg'])
    print('結果:', '合格' if ok else '不合格')
    node.destroy_node()
    rclpy.shutdown()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
