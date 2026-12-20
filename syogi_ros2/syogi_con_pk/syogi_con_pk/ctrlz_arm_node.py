"""対局用のアームノード（syogi_con_node の定数・座標をそのまま使い、対局で困るところを直したもの）。

  ros2 run syogi_con_pk ctrlz_arm                # 実機
  ros2 run syogi_con_pk ctrlz_arm --robot gote  # ロボットが後手（盤を 180° 回して、1一がアームの手前左）
  ros2 run syogi_con_pk ctrlz_arm --check        # 動かさずに、全マスと駒台の IK が解けるかだけ調べる

syogi_con_node との違い:
  - to_arm のマスは盤面認識・エンジンの座標（x=筋, y=段）。syogi_con_node の xy_to_m とは
    team_x = 10-段, team_y = 10-筋 で対応する（2026-12-19 の実機確認: チームの (1,1) = 9九）
  - 磁石のずれ（グリッパー座標で dx=+1.5, dy=+2.6 mm）を足す。config/board_calib.yaml にマスの記録があればそれを使う
  - 駒を取るときは、取った駒を駒台（盤の 1 筋側の外）の種類ごとの場所へ置いてから、自分の駒を動かす
  - 打つときは駒台のその種類の場所から持ってくる（駒台の中身はこのノードが覚えている。起動し直すと空に戻る）
  - 成るときは裏返せないので、置いたあと「裏返してください」とログに出す
  - 動いている間 /ctrlz/arm_busy = true（TRANSIENT_LOCAL）。終わったら撮影姿勢（INIT）へ戻って false
  - IK は今の関節角度を初期値にして解き、だめなら初期値を少しずらして解き直す。解けなければ動かさずに止める
  - 動かすたびに撮影姿勢へ戻り、盤面認識で結果を確かめる。駒が元のマスに残っていたら（つかみ損ね）
    同じ動作を RETRIES 回までやり直す
  - ctrlz/arm_test（std_msgs/String）で手動の移動: "77 76"（7七→7六）, "77 T1"（駒台の歩の場所へ）, "T1 77", "init"
"""
import argparse
import math
import os
import sys
import threading
import time

import numpy as np
import rclpy
import yaml
from builtin_interfaces.msg import Duration
from moveit_msgs.srv import GetPositionIK
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.utilities import remove_ros_args
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool, String
from syogi_interfaces.msg import BoardObservation, ToArm
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from . import syogi_con_node as sc

YAW = -math.pi / 2
INIT = sc.INIT_WAYPOINTS[0][0]          # 撮影姿勢（真上を向いた姿勢。ここから盤全体が見える）
OFFSET = (0.0015, 0.0026)               # 磁石のずれ [m]（グリッパー座標）
HOVER_Z = sc.MOVE_Z + sc.MG_Z           # 駒の上を移動する高さ（グリッパー）
PICK_Z = sc.PICK_Z + sc.MG_Z            # つかむ高さ
PLACE_Z = sc.PLACE_Z + sc.MG_Z          # 置く高さ
SPEED = 0.6                             # 関節の速さの目安 [rad/s]
MIN_T = 1.2                             # 1 回の移動の最短時間 [s]

# 駒台: 盤の 1 筋側の外（y が負の側）。種類ごとに x 方向に並べ、同じ種類は y 方向（外側）へ並べる
TRAY_X0 = 0.140
TRAY_DX = 0.042
TRAY_Y0 = -0.175
TRAY_DY = -0.037
RETRIES = 3                             # 1 つの動作をやり直す回数の上限
TRAY_N = 3                              # 1 種類あたりの置き場所の数
TRAY_Z = 0.0                            # 駒台が盤より低いときの差 [m]（負で下げる）
NAMES = {1: '歩', 2: '香', 3: '桂', 4: '銀', 5: '金', 6: '角', 7: '飛'}


def grid(sfen):
    """SFEN の盤の部分 → 9x9（[段-1][9-筋]）。空きは ''"""
    rows = []
    for row in sfen.split('/'):
        cells, prom = [], ''
        for c in row:
            if c.isdigit():
                cells += [''] * int(c)
            elif c == '+':
                prom = '+'
            else:
                cells.append(prom + c)
                prom = ''
        rows.append(cells)
    return rows


def calib_path():
    here = os.path.dirname(os.path.realpath(__file__))
    return os.path.join(os.path.dirname(here), 'config', 'board_calib.yaml')


def load_calib():
    try:
        with open(calib_path()) as f:
            data = yaml.safe_load(f) or {}
        return {str(p['square']): tuple(p['xy']) for p in data.get('points', [])}
    except OSError:
        return {}


class CtrlzArm(Node):
    def __init__(self, robot='sente'):
        super().__init__('ctrlz_arm')
        self.flip = robot == 'gote'     # 盤を 180° 回して置いた（アームの手前左が 1一）
        self.js = {}
        cb = ReentrantCallbackGroup()
        self.create_subscription(JointState, '/joint_states', self.on_js, 10, callback_group=cb)
        self.ik_cli = self.create_client(GetPositionIK, '/compute_ik', callback_group=cb)
        self.arm = self.create_publisher(JointTrajectory, '/crane_x7_arm_controller/joint_trajectory', 10)
        self.mag = self.create_publisher(Bool, 'mag', 10)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.busy_pub = self.create_publisher(Bool, '/ctrlz/arm_busy', latched)
        self.lift_busy = False
        self.lift_seen = False
        self.create_subscription(Bool, 'magnet_lift/busy', self.on_lift, 10, callback_group=cb)
        self.obs = None                 # (受け取った時刻, valid, board_sfen)
        self.create_subscription(BoardObservation, 'shogi/board_observation',
                                 lambda m: setattr(self, 'obs', (time.time(), m.valid, m.board_sfen)), 10,
                                 callback_group=cb)
        self.calib = load_calib()
        self.tray = {k: 0 for k in NAMES}       # 駒台の種類ごとの駒の数
        self.rng = np.random.default_rng(0)
        self.jobs = []
        self.job_cv = threading.Condition()
        self.worker_group = MutuallyExclusiveCallbackGroup()
        self.create_subscription(ToArm, 'to_arm', lambda m: self.enqueue(('move', m)), 10, callback_group=cb)
        self.create_subscription(String, 'ctrlz/arm_test', lambda m: self.enqueue(('test', m.data)), 10,
                                 callback_group=cb)

    # ------------------------------------------------------------------ 受け取り
    def on_js(self, msg):
        self.js.update(zip(msg.name, msg.position))

    def on_lift(self, msg):
        self.lift_busy = msg.data
        if msg.data:
            self.lift_seen = True

    def enqueue(self, job):
        with self.job_cv:
            self.jobs.append(job)
            self.job_cv.notify()

    def worker(self):
        while rclpy.ok():
            with self.job_cv:
                while not self.jobs:
                    self.job_cv.wait(0.5)
                    if not rclpy.ok():
                        return
                kind, data = self.jobs.pop(0)
            self.set_busy(True)
            try:
                if kind == 'move':
                    self.do_move(data)
                else:
                    self.do_test(data)
            except Exception as e:      # noqa: BLE001  失敗しても対局は続けられるように
                self.get_logger().error('動作を中止しました: %s' % e)
            finally:
                try:
                    self.go_init()
                except Exception as e:  # noqa: BLE001
                    self.get_logger().error('撮影姿勢へ戻れません: %s' % e)
                time.sleep(1.0)         # 止まってから認識させる
                self.set_busy(False)

    def set_busy(self, v):
        self.busy_pub.publish(Bool(data=v))

    # ------------------------------------------------------------------ 座標
    def square_xy(self, f, r):
        """盤面認識・エンジンのマス（筋 f, 段 r）→ グリッパーの位置 [m]"""
        if self.flip:                   # 物理的な位置は、ロボットが先手のときの (10-筋, 10-段)
            f, r = 10 - f, 10 - r
        key = '%d%d' % (f, r)
        if key in self.calib:
            return self.calib[key]
        x, y = sc.Syogi_con.xy_to_m(None, 10 - r, 10 - f)
        return x + OFFSET[0], y + OFFSET[1]

    @staticmethod
    def tray_xy(kind, i):
        return TRAY_X0 + TRAY_DX * (kind - 1) + OFFSET[0], TRAY_Y0 + TRAY_DY * i + OFFSET[1]

    # ------------------------------------------------------------------ IK と移動
    def q(self):
        try:
            return [self.js[j] for j in sc.JOINTS]
        except KeyError:
            return None

    def call(self, cli, req, timeout=3.0):
        fut = cli.call_async(req)
        t0 = time.time()
        while not fut.done():
            if time.time() - t0 > timeout:
                return None
            time.sleep(0.005)
        return fut.result()

    def ik_once(self, pos, seed):
        req = GetPositionIK.Request()
        r = req.ik_request
        r.group_name = sc.GROUP
        r.ik_link_name = sc.TIP_LINK
        r.avoid_collisions = False
        r.timeout = Duration(sec=1)
        r.robot_state.joint_state.name = list(sc.JOINTS)
        r.robot_state.joint_state.position = [float(v) for v in seed]
        ps = r.pose_stamped
        ps.header.frame_id = sc.BASE_FRAME
        ps.pose.position.x, ps.pose.position.y, ps.pose.position.z = (float(v) for v in pos)
        ps.pose.orientation.x = math.cos(YAW / 2)
        ps.pose.orientation.y = math.sin(YAW / 2)
        ps.pose.orientation.z = 0.0
        ps.pose.orientation.w = 0.0
        res = self.call(self.ik_cli, req)
        if res is None or res.error_code.val != 1:
            return None
        t = dict(zip(res.solution.joint_state.name, res.solution.joint_state.position))
        return [t[j] for j in sc.JOINTS]

    def ik(self, pos, seed):
        """seed にいちばん近い解。解けなければ None"""
        best, bd = None, 1e9
        for i in range(10):
            if best is not None and i >= 4:
                break
            s = seed if i == 0 else list(np.asarray(seed) + self.rng.normal(0, 0.08 * i, 7))
            q = self.ik_once(pos, s)
            if q is None:
                continue
            d = max(abs(a - b) for a, b in zip(q, seed))
            if d < bd:
                best, bd = q, d
        return best

    def send(self, q, sec=None):
        q0 = self.q() or q
        jump = max(abs(a - b) for a, b in zip(q, q0))
        if sec is None:
            sec = max(MIN_T, jump / SPEED)
        m = JointTrajectory()
        m.joint_names = list(sc.JOINTS)
        p = JointTrajectoryPoint()
        p.positions = [float(v) for v in q]
        p.time_from_start = Duration(sec=int(sec), nanosec=int((sec % 1) * 1e9))
        m.points = [p]
        self.arm.publish(m)
        time.sleep(sec + 0.3)

    def move(self, pos, seed=None):
        seed = seed or self.q()
        q = self.ik(pos, seed)
        if q is None:
            raise RuntimeError('IK が解けません (%.3f, %.3f, %.3f)' % tuple(pos))
        self.send(q)
        return q

    def hover(self, xy):
        """駒の上の移動の高さへ。遠いマス（9一など）は届かないので、届く高さまで下げる"""
        for dz in (0.0, -0.02, -0.035):
            q = self.ik((xy[0], xy[1], HOVER_Z + dz), self.q())
            if q is not None:
                self.send(q)
                return
        raise RuntimeError('IK が解けません (%.3f, %.3f, 移動の高さ)' % tuple(xy))

    def go_init(self):
        q0 = self.q()
        if q0 is not None and max(abs(a - b) for a, b in zip(q0, INIT)) < 0.02:
            return
        self.send(INIT)

    def magnet(self, down):
        """True = 磁石を下げる（くっつける）, False = 上げる（離す）。動き終わるまで待つ"""
        self.lift_seen = False
        self.mag.publish(Bool(data=down))
        t0 = time.time()
        while not self.lift_seen and time.time() - t0 < 1.0:
            time.sleep(0.02)
        while self.lift_busy and time.time() - t0 < 6.0:
            time.sleep(0.02)
        time.sleep(0.3)

    # ------------------------------------------------------------------ 動作
    def carry(self, src, dst, src_z=PICK_Z, dst_z=PLACE_Z):
        """src の駒を dst へ運ぶ（位置はグリッパー座標 (x, y)）"""
        self.magnet(False)
        self.hover(src)
        self.magnet(True)
        self.move((src[0], src[1], src_z))
        time.sleep(0.3)
        self.hover(src)
        self.hover(dst)
        self.move((dst[0], dst[1], dst_z))
        self.magnet(False)
        self.hover(dst)

    # ------------------------------------------------------------------ 盤面認識で確かめる
    def look(self, timeout=10.0):
        """撮影姿勢で、止まってから撮った認識結果（2 回続けて同じ盤）。9x9 の文字（空きは ''）。読めなければ None"""
        self.go_init()
        t0 = time.time()
        time.sleep(1.0)
        last = None
        while time.time() - t0 < timeout:
            o = self.obs
            if o and o[0] > t0 + 1.0 and o[1]:
                if last is not None and last[0] != o[0] and last[2] == o[2]:
                    return grid(o[2])
                if last is None or last[0] != o[0]:
                    last = o
            time.sleep(0.05)
        self.get_logger().warning('盤面認識の結果が来ないので、確かめずに進みます')
        return None

    def occupied(self, g, sq):
        f, r = sq
        return bool(g[r - 1][9 - f])

    def retry(self, what, action, done, failed_src):
        """action を実行し、done(盤) が真になるまで繰り返す。failed_src(盤) が真ならつかみ損ねとみなしてやり直す"""
        for i in range(1, RETRIES + 1):
            action()
            g = self.look()
            if g is None or done(g):
                if i > 1:
                    self.get_logger().info('%s: %d 回目で成功しました' % (what, i))
                return True
            if not failed_src(g):
                self.get_logger().error('%s: 駒がどこかへ落ちたようです。手で直してください' % what)
                return False
            self.get_logger().warning('%s: つかみ損ねました。やり直します（%d/%d）' % (what, i, RETRIES))
        self.get_logger().error('%s: %d 回やってもできませんでした。手で動かしてください' % (what, RETRIES))
        return False

    def carry_sq(self, a, b):
        """盤のマス a の駒をマス b へ。置いた駒が違う駒に見えたら（ねじれて置かれた）手で直してもらう"""
        o = self.obs
        before = grid(o[2]) if o and o[1] and time.time() - o[0] < 3.0 else None
        piece = before[a[1] - 1][9 - a[0]] if before else ''
        last = {}

        def done(g):
            last['g'] = g
            return not self.occupied(g, a) and self.occupied(g, b)
        ok = self.retry('%d%d→%d%d' % (a + b), lambda: self.carry(self.square_xy(*a), self.square_xy(*b)),
                        done, lambda g: self.occupied(g, a) and not self.occupied(g, b))
        g = last.get('g')
        if ok and piece and g is not None and g[b[1] - 1][9 - b[0]] != piece:
            self.get_logger().warning('★ %d%d の駒の向きがずれているようです（%s のはずが %s に見える）。手でまっすぐに直してください ★'
                                      % (b + (piece, g[b[1] - 1][9 - b[0]])))

    def to_tray(self, a, kind):
        """盤のマス a の駒を駒台へ"""
        def act():
            i = self.tray[kind]
            if i >= TRAY_N:
                self.get_logger().warning('駒台の%sの場所がいっぱいです。最後の場所に重ねるので、手で並べ直してください' % NAMES[kind])
                i = TRAY_N - 1
            self.carry(self.square_xy(*a), self.tray_xy(kind, i), dst_z=PLACE_Z + TRAY_Z)
        ok = self.retry('%d%d→駒台(%s)' % (a + (NAMES[kind],)), act,
                        lambda g: not self.occupied(g, a), lambda g: self.occupied(g, a))
        if ok:
            self.tray[kind] = min(self.tray[kind] + 1, TRAY_N)
        return ok

    def from_tray(self, kind, b):
        """駒台の駒を盤のマス b へ"""
        if self.tray[kind] <= 0:
            self.get_logger().warning('駒台に%sがありません（このノードを起動してから取った駒ではない）。'
                                      '駒台の%sの 1 番目の場所にあるものとして取りに行きます' % (NAMES[kind], NAMES[kind]))
            self.tray[kind] = 1
        i = self.tray[kind] - 1
        ok = self.retry('駒台(%s)→%d%d' % ((NAMES[kind],) + b),
                        lambda: self.carry(self.tray_xy(kind, i), self.square_xy(*b), src_z=PICK_Z + TRAY_Z),
                        lambda g: self.occupied(g, b), lambda g: not self.occupied(g, b))
        if ok:
            self.tray[kind] = i
        return ok

    def do_move(self, m):
        self.get_logger().info('to_arm: 成る=%d 打ち駒=%d 取る=%d (%d,%d)→(%d,%d)' % (
            m.naruka, m.utigoma, m.take, m.pick_x, m.pick_y, m.place_x, m.place_y))
        dst = (m.place_x, m.place_y)
        if m.utigoma:
            self.from_tray(m.utigoma, dst)
            return
        if m.take:
            self.get_logger().info('%d%d の駒（%s）を駒台へ' % (m.place_x, m.place_y, NAMES.get(m.take, '?')))
            if not self.to_tray(dst, m.take):
                return
        self.carry_sq((m.pick_x, m.pick_y), dst)
        if m.naruka:
            self.get_logger().warning('★ 成りました。%d%d の駒を手で裏返してください ★' % (m.place_x, m.place_y))

    def parse_place(self, s):
        if s.upper().startswith('T') and s[1:].isdigit():
            return ('T', int(s[1:]))
        if len(s) == 2 and s.isdigit() and '0' not in s:
            return ('S', int(s[0]), int(s[1]))
        raise ValueError('場所が読めません: %s' % s)

    def do_test(self, text):
        t = text.split()
        if t == ['init']:
            return
        if len(t) != 2:
            raise ValueError('"77 76" / "77 T1" / "T1 77" の形で送ってください')
        a, b = self.parse_place(t[0]), self.parse_place(t[1])
        if a[0] == 'S' and b[0] == 'S':
            self.carry_sq(a[1:], b[1:])
        elif a[0] == 'S':
            self.to_tray(a[1:], b[1])
        elif b[0] == 'S':
            self.from_tray(a[1], b[1:])
        else:
            raise ValueError('駒台から駒台へは動かせません')

    # ------------------------------------------------------------------ 確認
    def check(self):
        """全マスと駒台の場所で、移動・つかむ高さの IK が解けるか（動かさない）"""
        seed = list(INIT)
        bad = []
        pts = [('%d%d' % (f, r), self.square_xy(f, r)) for r in range(1, 10) for f in range(9, 0, -1)]
        pts += [('T%d-%d' % (k, i), self.tray_xy(k, i)) for k in NAMES for i in range(TRAY_N)]
        for name, (x, y) in pts:
            qh = None
            for dz in (0.0, -0.02, -0.035):
                qh = qh or self.ik((x, y, HOVER_Z + dz), seed)
            qp = self.ik((x, y, PICK_Z), qh) if qh else None
            if qh is None or qp is None:
                bad.append(name)
            else:
                seed = qh
        print('IK が解けない場所: %s' % (' '.join(bad) or 'なし'), flush=True)
        return not bad


def main():
    ap = argparse.ArgumentParser(description='対局用のアームノード')
    ap.add_argument('--robot', choices=['sente', 'gote'], default='sente',
                    help='ロボットの手番。gote は盤を 180° 回して置いたとき（画像の上が先手側）')
    ap.add_argument('--check', action='store_true', help='動かさずに IK だけ調べる')
    args = ap.parse_args(remove_ros_args(sys.argv)[1:])
    rclpy.init()
    node = CtrlzArm(args.robot)
    ex = MultiThreadedExecutor()
    ex.add_node(node)
    threading.Thread(target=ex.spin, daemon=True).start()
    try:
        while not node.ik_cli.wait_for_service(timeout_sec=1.0):
            node.get_logger().info('/compute_ik（MoveIt）を待っています…')
        t0 = time.time()
        while node.q() is None and time.time() - t0 < 10:
            time.sleep(0.1)
        if node.q() is None:
            node.get_logger().error('/joint_states が来ません')
            return
        if args.check:
            node.check()
            return
        node.get_logger().info('ロボットは%s' % ('後手（盤を 180° 回した向き）' if node.flip else '先手'))
        node.get_logger().info('磁石の記録（先手の向きのマス）: %s' % (', '.join(sorted(node.calib)) or 'なし（計算した位置を使う）'))
        node.magnet(False)
        node.set_busy(True)
        node.go_init()
        time.sleep(0.5)
        node.set_busy(False)
        node.get_logger().info('to_arm を待っています（撮影姿勢）')
        node.worker()
    except KeyboardInterrupt:
        pass
    finally:
        ex.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
