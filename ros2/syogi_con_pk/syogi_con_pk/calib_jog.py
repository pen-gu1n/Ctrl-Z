"""キーボードでアームを少しずつ動かし、2 つの磁石の真ん中を駒の中心に目で合わせて記録するツール。

  ros2 run syogi_con_pk calib_jog

事前に起動しておくもの: crane_x7_control, run_move_group（MoveIt）, magnet_lift
座標は syogi_con_node と同じ「グリッパー（crane_x7_gripper_base_link）の位置」[m]、真下向き・手首 yaw=-90°。
マスは盤面認識（エンジン）の座標で指定する。syogi_con_node の xy_to_m(f, r) とは f = 10-段, r = 10-筋 で対応する。
記録は config/board_calib.yaml の points（同じマスは上書き）。
"""
import math
import os
import sys
import termios
import threading
import time
import tty

import numpy as np
import rclpy
import yaml
from builtin_interfaces.msg import Duration
from moveit_msgs.srv import GetPositionFK, GetPositionIK
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from . import syogi_con_node as sc

YAW = -math.pi / 2
INIT = sc.INIT_WAYPOINTS[0][0]
LIM = [(-2.7, 2.7), (-1.6, 1.6), (-2.7, 2.7), (-2.8, 0.0), (-2.7, 2.7), (-1.57, 1.57), (-2.9, 2.9)]
STEPS = {'1': 0.001, '2': 0.002, '3': 0.005, '4': 0.010}
MAX_JUMP = 0.6
SPEED = 0.4
DEFAULT_OFFSET = (0.0015, 0.0026)   # 9九で付いたずらし（最初の目安）

HELP = """
━━ キー操作 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  g     : マスへ移動（盤面認識のマス, 例 91）。駒の少し上（つかむ高さ +8mm）で止まる
  w / s : +x / -x      a / d : +y / -y      r / f : 上 / 下
  1 2 3 4 : 1回の移動量 1mm / 2mm / 5mm / 10mm
  m     : 磁石を下げる/上げる（切り替え）
  p     : 今の位置を記録（g で選んだマス。2 つの磁石の真ん中が駒の中心に来たら）
  t     : 試しにつかむ（つかむ高さまで下げて 1 秒待ち、上げる）
  h     : 初期姿勢へ      i : 今の位置      l : 記録の一覧      ? : ヘルプ
  x     : 終了（アームはその場で止まったまま）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""


def config_path():
    here = os.path.dirname(os.path.realpath(__file__))
    return os.path.join(os.path.dirname(here), 'config', 'board_calib.yaml')


def team(F, R):
    return 10 - R, 10 - F


class Jog(Node):
    def __init__(self):
        super().__init__('calib_jog')
        self.js = {}
        self.create_subscription(JointState, '/joint_states', lambda m: self.js.update(zip(m.name, m.position)), 10)
        self.ik_cli = self.create_client(GetPositionIK, '/compute_ik')
        self.fk_cli = self.create_client(GetPositionFK, '/compute_fk')
        self.arm = self.create_publisher(JointTrajectory, '/crane_x7_arm_controller/joint_trajectory', 10)
        self.mag = self.create_publisher(Bool, 'mag', 10)
        self.rng = np.random.default_rng(0)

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

    def ik(self, pos, seed, wide=True):
        """seed の近くから解き、だめなら初期値をばらつかせる。seed にいちばん近い解"""
        best = None
        for i in range(24 if wide else 8):
            if best is not None and i >= 8:
                break
            if i == 0:
                s = seed
            elif i < 8:
                s = list(np.asarray(seed) + self.rng.normal(0, 0.05 * i, 7))
            else:
                s = [self.rng.uniform(a, b) for a, b in LIM]
            q = self.ik_once(pos, s)
            if q is None:
                continue
            d = max(abs(a - b) for a, b in zip(q, seed))
            if best is None or d < best[0]:
                best = (d, q)
            if d < 0.3:
                break
        return None if best is None else best[1]

    def fk(self, q):
        req = GetPositionFK.Request()
        req.header.frame_id = sc.BASE_FRAME
        req.fk_link_names = [sc.TIP_LINK]
        req.robot_state.joint_state.name = list(sc.JOINTS)
        req.robot_state.joint_state.position = [float(v) for v in q]
        res = self.call(self.fk_cli, req)
        if res is None or res.error_code.val != 1 or not res.pose_stamped:
            return None
        p = res.pose_stamped[0].pose.position
        return np.array([p.x, p.y, p.z])

    def send(self, q, sec):
        m = JointTrajectory()
        m.joint_names = list(sc.JOINTS)
        pt = JointTrajectoryPoint()
        pt.positions = [float(v) for v in q]
        sec = max(sec, 0.3)
        pt.time_from_start = Duration(sec=int(sec), nanosec=int((sec % 1) * 1e9))
        m.points.append(pt)
        self.arm.publish(m)
        time.sleep(sec + 0.2)


class Keys:
    def __enter__(self):
        self.fd = sys.stdin.fileno()
        self.old = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)
        return self

    def __exit__(self, *a):
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def get(self):
        return sys.stdin.read(1)

    def line(self, prompt):
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)
        try:
            return input(prompt)
        finally:
            tty.setcbreak(self.fd)


def main():
    rclpy.init(args=sys.argv)
    n = Jog()
    ex = SingleThreadedExecutor()
    ex.add_node(n)
    threading.Thread(target=ex.spin, daemon=True).start()
    print('MoveIt とアームを待っています…')
    for cli in (n.ik_cli, n.fk_cli):
        if not cli.wait_for_service(timeout_sec=15.0):
            print('MoveIt が見つかりません'); return
    t0 = time.time()
    while (n.q() is None or n.arm.get_subscription_count() == 0) and time.time() - t0 < 10:
        time.sleep(0.1)
    if n.q() is None:
        print('/joint_states が来ません'); return

    path = config_path()
    data = {}
    if os.path.exists(path):
        with open(path) as f:
            data = yaml.safe_load(f) or {}
    points = {p['square']: p for p in data.get('points', [])}
    zp = sc.PICK_Z + sc.MG_Z
    pos = None          # 今の目標（グリッパー位置）
    square = None
    step = 0.002
    mag_down = False

    def save():
        data['points'] = list(points.values())
        data.setdefault('note', '盤面認識のマス → グリッパー位置 [m]（syogi_con_node と同じ座標。yaw=-90°）')
        data['pick_z'] = zp
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

    def move_to(new, big=False):
        nonlocal pos
        q0 = n.q()
        q = n.ik(new, q0, wide=big)
        if q is None:
            print('  届きません（IK の解なし）: x=%.1f y=%.1f z=%.1f' % tuple(np.asarray(new) * 1000)); return False
        jump = max(abs(a - b) for a, b in zip(q, q0))
        if not big and jump > MAX_JUMP:
            print('  関節が大きく変わる解なので動かしません（%.2f rad）' % jump); return False
        n.send(q, max(0.4, jump / SPEED) if not big else max(4.0, jump / 0.5))
        pos = np.array(new, float)
        return True

    def show():
        if pos is not None:
            print('  %s x=%.1f y=%.1f z=%.1f mm（つかむ高さ%+.1f mm）' % (
                square or '', pos[0] * 1000, pos[1] * 1000, pos[2] * 1000, (pos[2] - zp) * 1000))

    print(HELP)
    print('g でマスを選ぶと、その駒の少し上へ動きます。')
    try:
        with Keys() as keys:
            while rclpy.ok():
                k = keys.get()
                if k == 'x':
                    break
                if k == '?':
                    print(HELP); continue
                if k in STEPS:
                    step = STEPS[k]; print('  移動量 %.0f mm' % (step * 1000)); continue
                if k == 'm':
                    mag_down = not mag_down
                    n.mag.publish(Bool(data=mag_down))
                    print('  磁石を%s' % ('下げました' if mag_down else '上げました')); continue
                if k == 'h':
                    if pos is not None and pos[2] < zp + 0.03:
                        move_to(pos + [0, 0, zp + 0.03 - pos[2]])
                    q0 = n.q()
                    n.send(INIT, max(4.0, max(abs(a - b) for a, b in zip(q0, INIT)) / 0.5))
                    pos = None; print('  初期姿勢'); continue
                if k == 'g':
                    s = keys.line('  マス（盤面認識の座標, 例 91 / 11 / 19 / 99）> ').strip()
                    if len(s) != 2 or not s.isdigit() or '0' in s:
                        print('  取り消し'); continue
                    F, R = int(s[0]), int(s[1])
                    if s in points:
                        x, y = points[s]['xy']
                    else:
                        bx, by = sc.Syogi_con.xy_to_m(None, *team(F, R))
                        x, y = bx + DEFAULT_OFFSET[0], by + DEFAULT_OFFSET[1]
                    if pos is not None and pos[2] < zp + 0.03:      # 今の駒から離れる前に上げる
                        move_to(pos + [0, 0, zp + 0.03 - pos[2]])
                    for zz in (sc.MOVE_Z + sc.MG_Z, zp + 0.04, zp + 0.025):
                        if move_to((x, y, zz), big=True):
                            break
                    else:
                        continue
                    square = s
                    z = pos[2]
                    while z - 0.005 > zp + 0.008 and move_to((x, y, z - 0.005)):     # 駒の 8mm 上まで下ろす
                        z = pos[2]
                    move_to((x, y, zp + 0.008))
                    show(); continue
                if k == 'i':
                    show(); continue
                if k == 'l':
                    for s, p in sorted(points.items()):
                        print('  %s x=%.1f y=%.1f mm' % (s, p['xy'][0] * 1000, p['xy'][1] * 1000))
                    if not points:
                        print('  （まだありません）')
                    continue
                if k == 'p':
                    if pos is None or square is None:
                        print('  先に g でマスを選んでください'); continue
                    real = n.fk(n.q())
                    if real is None:
                        print('  順運動学に失敗'); continue
                    F, R = int(square[0]), int(square[1])
                    points[square] = {'square': square, 'file': F, 'rank': R,
                                      'xy': [round(float(real[0]), 5), round(float(real[1]), 5)],
                                      'z_recorded': round(float(real[2]), 5), 'method': 'jog'}
                    save()
                    print('  %s を記録しました x=%.1f y=%.1f mm（%s）' % (square, real[0] * 1000, real[1] * 1000, path))
                    continue
                if k == 't':
                    if pos is None:
                        continue
                    top = pos.copy()
                    print('  つかむ高さまで下げます')
                    z = top[2]
                    ok = True
                    while z > zp + 1e-4 and ok:
                        z = max(zp, z - 0.003)
                        ok = move_to((top[0], top[1], z))
                    time.sleep(1.0)
                    while pos[2] < top[2] - 1e-4:
                        if not move_to((top[0], top[1], min(top[2], pos[2] + 0.005))):
                            break
                    print('  上げました（駒が両方の磁石に付いているか見てください。離すには、元の高さへ下ろしてから m）')
                    continue
                moves = {'w': (1, 0, 0), 's': (-1, 0, 0), 'a': (0, 1, 0), 'd': (0, -1, 0), 'r': (0, 0, 1), 'f': (0, 0, -1)}
                if k in moves:
                    if pos is None:
                        print('  先に g でマスを選んでください'); continue
                    if move_to(pos + np.array(moves[k]) * step):
                        show()
                    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except KeyboardInterrupt:
        pass
    finally:
        print('\n終了します（アームはその場で止まっています）')
        ex.shutdown()
        n.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
