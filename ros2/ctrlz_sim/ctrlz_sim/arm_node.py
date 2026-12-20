"""to_arm（syogi_interfaces/msg/ToArm）を受け取り、CRANE-X7 で駒を動かすノード（MoveIt 2 / moveit_py）。

1手の流れ
  1. take≠0 なら、おろす位置にある相手の駒（種類 = take）を持ち上げて、ロボットの駒台に置く
  2. 駒を持ち上げる（utigoma≠0 なら駒台から、そうでなければ pick_x, pick_y のマスから）
  3. place_x, place_y のマスにおろす
  4. 待機位置に戻る

駒のつかみ方（磁石昇降機構）
  磁石を上げた状態で駒の真上まで下り → 磁石を下げて駒にくっつける → 持ち上げる
  置くときは駒を台に置いてから磁石を上げて離す

駒台の何番目に置くか・何の駒を取ったかは、play ノードが配信する shogi/position（SFEN）から求める。
実機でも同じ情報（取った駒の種類）が必要になる点に注意。
"""
import math
import queue
import threading
import time

import rclpy
from control_msgs.action import FollowJointTrajectory
from geometry_msgs.msg import PoseStamped
from moveit.core.robot_state import RobotState
from moveit.core.robot_trajectory import RobotTrajectory
from moveit.planning import MoveItPy, PlanRequestParameters
from moveit_msgs.msg import CollisionObject
from moveit_msgs.msg import RobotTrajectory as RobotTrajectoryMsg
from rclpy.action import ActionClient
from rclpy.duration import Duration
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.time import Time
from sensor_msgs.msg import JointState
from shape_msgs.msg import SolidPrimitive
from shogi_engine.core import parse_usi
from std_msgs.msg import Bool, String
from syogi_interfaces.msg import ToArm
from tf2_ros import Buffer, TransformListener
from trajectory_msgs.msg import JointTrajectoryPoint

from .layout import HAND_KINDS, PIECE_T, SLOT_COLUMNS, Layout, quat_from_rpy
from .pieces import board_from_sfen

LIFT_UP = 0.010            # 磁石を上げた位置（駒から離れる）[m]
LIFT_DOWN = 0.0            # 磁石を下げた位置（駒にくっつく）[m]
PINION_RADIUS = 0.009      # ピニオンのピッチ円半径 [m]（urdf と同じ値）
TRAVEL_Z = 0.06            # 移動するときのエンドエフェクタ底面の高さ [m]
GRIPPER_HOLD = math.radians(9.6)    # つかみ用ブロック（厚さ 19.8 mm）をはさむ角度
YAW_OWN = -math.pi / 2     # 自分の駒をつかむときのグリッパーの向き
YAW_OPP = math.pi / 2      # 相手の駒をつかむとき（180度回して、置いたときに自分の向きにする）
READY = (0.18, 0.0, 0.15)  # 待機位置（エンドエフェクタ底面）
RANKS = "abcdefghi"
# アームの関節の可動範囲（crane_x7_description/urdf/crane_x7.urdf.xacro と同じ）[rad]
ARM_LIMITS = {
    "crane_x7_shoulder_fixed_part_pan_joint": (math.radians(-157), math.radians(157)),
    "crane_x7_shoulder_revolute_part_tilt_joint": (math.radians(-92), math.radians(92)),
    "crane_x7_upper_arm_revolute_part_twist_joint": (math.radians(-157), math.radians(157)),
    "crane_x7_upper_arm_revolute_part_rotate_joint": (math.radians(-161), math.radians(0.001)),
    "crane_x7_lower_arm_fixed_part_joint": (math.radians(-157), math.radians(157)),
    "crane_x7_lower_arm_revolute_part_joint": (math.radians(-90), math.radians(90)),
    "crane_x7_wrist_joint": (math.radians(-167), math.radians(167)),
}


def usi_of(msg):
    dest = "%d%s" % (msg.place_x, RANKS[msg.place_y - 1])
    if msg.utigoma:
        return "%s*%s" % (HAND_KINDS[msg.utigoma - 1], dest)
    return "%d%s%s%s" % (msg.pick_x, RANKS[msg.pick_y - 1], dest, "+" if msg.naruka else "")


def same_position(a, b):
    return a.to_sfen().split()[:3] == b.to_sfen().split()[:3]


class ArmIO(Node):
    """トピック・TF・磁石のアクション（moveit_py とは別のノード）"""

    def __init__(self):
        super().__init__("ctrlz_arm_io")
        self.declare_parameter("robot_side", "gote")
        self.declare_parameter("board_x", 0.235)
        self.declare_parameter("board_y", 0.0)
        self.declare_parameter("velocity_scaling", 0.5)
        self.declare_parameter("reach_sweep", False)
        self.jobs = queue.Queue()
        self.history = []          # 受け取った局面（新しいものが後ろ）
        self.hlock = threading.Lock()
        self.create_subscription(ToArm, "to_arm", lambda m: self.jobs.put(m), 10)
        self.create_subscription(String, "shogi/position", self.on_position, 10)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.busy_pub = self.create_publisher(Bool, "/ctrlz/arm_busy", latched)
        self.magnet = ActionClient(self, FollowJointTrajectory,
                                   "/ctrlz_magnet_controller/follow_joint_trajectory")
        self.tf = Buffer()
        self.tf_listener = TransformListener(self.tf, self)
        self.lift = None
        self.create_subscription(JointState, "/joint_states", self.on_joint_states, 10)

    def on_joint_states(self, msg):
        if "ctrlz_magnet_lift_joint" in msg.name:
            self.lift = msg.position[msg.name.index("ctrlz_magnet_lift_joint")]

    def on_position(self, msg):
        with self.hlock:
            self.history.append(msg.data)
            del self.history[:-8]

    def set_busy(self, busy):
        self.busy_pub.publish(Bool(data=busy))

    def move_magnet(self, lift, sec=0.8):
        """磁石を lift [m] へ動かし、届いたことを joint_states で確かめる（届かなければやり直す）"""
        for attempt in range(3):
            self._send_magnet(lift, sec)
            t0 = time.time()
            while time.time() - t0 < 2.0:
                if self.lift is not None and abs(self.lift - lift) < 0.001:
                    time.sleep(0.2)   # 磁石が駒にくっつく・離れるのを待つ
                    return True
                time.sleep(0.05)
            self.get_logger().warning("磁石が %.1f mm に届きません（今 %s mm）。やり直します" % (
                lift * 1000, "?" if self.lift is None else "%.1f" % (self.lift * 1000)))
        raise RuntimeError("磁石が動きません")

    def _send_magnet(self, lift, sec):
        if not self.magnet.wait_for_server(timeout_sec=5.0):
            raise RuntimeError("磁石のコントローラ（ctrlz_magnet_controller）が見つかりません")
        goal = FollowJointTrajectory.Goal()
        goal.trajectory.joint_names = ["ctrlz_magnet_lift_joint", "ctrlz_pinion_joint"]
        pt = JointTrajectoryPoint()
        pt.positions = [lift, lift / PINION_RADIUS]
        pt.time_from_start = Duration(seconds=sec).to_msg()
        goal.trajectory.points = [pt]
        fut = self.magnet.send_goal_async(goal)
        while not fut.done():
            time.sleep(0.01)
        handle = fut.result()
        if not handle or not handle.accepted:
            return
        res = handle.get_result_async()
        t0 = time.time()
        while not res.done() and time.time() - t0 < sec + 3.0:
            time.sleep(0.01)

    def tip_offset(self):
        """crane_x7_gripper_base_link から見た ctrlz_ee_tip の位置（姿勢は同じ）"""
        for _ in range(100):
            try:
                t = self.tf.lookup_transform("crane_x7_gripper_base_link", "ctrlz_ee_tip", Time())
                v = t.transform.translation
                return (v.x, v.y, v.z)
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("TF crane_x7_gripper_base_link → ctrlz_ee_tip が取れません")

    def board_before(self, msg, timeout=3.0):
        """この to_arm の手を指す前の局面。見つからなければ None"""
        mv = usi_of(msg)
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self.hlock:
                hist = list(self.history)
            for a, b in zip(reversed(hist[:-1]), reversed(hist[1:])):
                try:
                    before, after = board_from_sfen(a), board_from_sfen(b)
                except Exception:
                    continue
                m = parse_usi(before, mv)
                if m is None:
                    continue
                trial = before.copy()
                trial.make(m)
                if same_position(trial, after):
                    return before
            time.sleep(0.1)
        return None


class Arm:
    def __init__(self, io):
        self.io = io
        self.log = io.get_logger()
        p = io.get_parameter
        self.layout = Layout(p("robot_side").value, p("board_x").value, p("board_y").value)
        self.robot = MoveItPy(node_name="ctrlz_moveit_py")
        self.arm = self.robot.get_planning_component("arm")
        self.gripper = self.robot.get_planning_component("gripper")
        self.model = self.robot.get_robot_model()
        scale = float(p("velocity_scaling").value)
        self.params = {}
        for name in ("pilz_ptp", "ompl_rrtc"):
            prm = PlanRequestParameters(self.robot, name)
            prm.max_velocity_scaling_factor = scale
            prm.max_acceleration_scaling_factor = scale
            self.params[name] = prm
        self.offset = io.tip_offset()
        self.arm_names = list(self.model.get_joint_model_group("arm").active_joint_model_names)
        self.home_q = [0.0, 0.4, 0.0, -2.2, 0.0, 0.5, 0.0]   # 届く範囲を調べるときの初期値（SRDF の home に近い）
        self.extra_captures = 0
        self.add_table()

    # ---------------------------------------------------------------- 基本動作
    def add_table(self):
        co = CollisionObject()
        co.header.frame_id = "base_link"
        co.id = "table"
        box = SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[1.0, 1.0, 0.04])
        pose = PoseStamped().pose
        pose.position.x, pose.position.z = 0.25, -0.0215
        pose.orientation.w = 1.0
        co.primitives, co.primitive_poses, co.operation = [box], [pose], CollisionObject.ADD
        with self.robot.get_planning_scene_monitor().read_write() as scene:
            scene.apply_collision_object(co)
            scene.current_state.update()

    def execute(self, component, params):
        result = component.plan(single_plan_parameters=params)
        if not result:
            return False
        return self.robot.execute(result.trajectory, controllers=[])

    def gripper_pose(self, x, y, z, yaw):
        """エンドエフェクタ底面を (x, y, z)・下向き・向き yaw にするときの、グリッパーの姿勢（Pose）"""
        ox, oy, oz = self.offset
        # グリッパーの姿勢: 下向き（roll=π）で yaw 回転。tip = gripper + R・offset
        c, s = math.cos(yaw), math.sin(yaw)
        rx, ry, rz = ox, -oy, -oz            # Rx(π)・offset
        pose = PoseStamped().pose
        pose.position.x = x - (c * rx - s * ry)
        pose.position.y = y - (s * rx + c * ry)
        pose.position.z = z - rz
        q = quat_from_rpy(math.pi, 0.0, yaw)
        pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w = q
        return pose

    # ---- 関節の状態 ----
    def clamp(self, q):
        """関節の可動範囲の内側におさめる（Gazebo でわずかに範囲を超えると MoveIt が計画を断るため）"""
        out = []
        for n, v in zip(self.arm_names, q):
            lo, hi = ARM_LIMITS[n]
            out.append(min(max(v, lo + 0.005), hi - 0.005))
        return out

    def current_arm(self, settle=2.0):
        """今の関節角。Gazebo でアームが止まりきるまで（最大 settle 秒）待ってから読む"""
        def read():
            with self.robot.get_planning_scene_monitor().read_only() as scene:
                return list(scene.current_state.get_joint_group_positions("arm"))
        q = read()
        t0 = time.time()
        while time.time() - t0 < settle:
            time.sleep(0.1)
            nq = read()
            moved = max(abs(a - b) for a, b in zip(q, nq))
            q = nq
            if moved < 0.001:
                break
        return self.clamp(q)

    def state_of(self, q):
        st = RobotState(self.model)
        st.set_to_default_values()
        st.set_joint_group_positions("arm", list(q))
        st.set_joint_group_positions("gripper", [GRIPPER_HOLD])
        st.update()
        return st

    def collides(self, q):
        """関節角 q でロボット自身や机にぶつかるか"""
        with self.robot.get_planning_scene_monitor().read_only() as scene:
            return scene.is_state_colliding(robot_state=self.state_of(q), joint_model_group_name="arm",
                                            verbose=False)

    def ik_solutions(self, seed, pose, tries=12):
        """pose になる関節角の候補。seed に近い解を最初に、そのあと別の初期値から探した解を返す"""
        st = self.state_of(seed)
        if st.set_from_ik("arm", pose, "crane_x7_gripper_base_link", 0.1):
            yield self.clamp(st.get_joint_group_positions("arm"))
        found = []
        for _ in range(tries):
            st = RobotState(self.model)
            st.set_to_random_positions()
            if st.set_from_ik("arm", pose, "crane_x7_gripper_base_link", 0.05):
                found.append(self.clamp(st.get_joint_group_positions("arm")))
        found.sort(key=lambda q: sum((a - b) ** 2 for a, b in zip(q, seed)))
        yield from found

    def ik(self, seed, pose, tries=12):
        """ぶつからない解のうち、seed に近いもの。なければ None"""
        for q in self.ik_solutions(seed, pose, tries):
            if not self.collides(q):
                return q
        return None

    # ---- 動かす ----
    def run_path(self, path, scale):
        """関節角の列をなめらかにつないで実行する"""
        msg = RobotTrajectoryMsg()
        msg.joint_trajectory.joint_names = list(self.arm_names)
        for i, q in enumerate(path):
            pt = JointTrajectoryPoint()
            pt.positions = [float(v) for v in q]
            pt.time_from_start = Duration(seconds=0.1 * i).to_msg()
            msg.joint_trajectory.points.append(pt)
        traj = RobotTrajectory(self.model)
        traj.set_robot_trajectory_msg(self.state_of(path[0]), msg)
        traj.joint_model_group_name = "arm"
        traj.apply_totg_time_parameterization(scale, scale)
        if not self.robot.execute(traj, controllers=[]):
            raise RuntimeError("軌道を実行できませんでした")

    def straight(self, q0, x, y, z0, z1, yaw):
        """(x, y) の真上で z0 → z1 にまっすぐ動く関節角の列（q0 は z0 での関節角）。
        途中でぶつかる・関節が大きく飛ぶなら None"""
        n = max(2, int(abs(z1 - z0) / 0.005) + 1)
        path, q = [q0], q0
        for i in range(1, n + 1):
            z = z0 + (z1 - z0) * i / n
            st = self.state_of(q)
            if not st.set_from_ik("arm", self.gripper_pose(x, y, z, yaw), "crane_x7_gripper_base_link", 0.1):
                return None
            nq = self.clamp(st.get_joint_group_positions("arm"))
            if max(abs(a - b) for a, b in zip(nq, q)) > 0.25 or self.collides(nq):
                return None
            path.append(nq)
            q = nq
        return path

    def descent(self, seed, x, y, z_low, yaw, tries=12):
        """移動の高さ（TRAVEL_Z）から z_low までまっすぐ下りられる関節角の列。なければ None"""
        for q_hi in self.ik_solutions(seed, self.gripper_pose(x, y, TRAVEL_Z, yaw), tries):
            if self.collides(q_hi):
                continue
            path = self.straight(q_hi, x, y, TRAVEL_Z, z_low, yaw)
            if path is not None:
                return path
        return None

    def move_joints(self, goal):
        """今の姿勢から関節角 goal へ（ぶつからない経路を計画して）動く"""
        q0 = self.current_arm()
        if max(abs(a - b) for a, b in zip(q0, goal)) < 0.002:
            return
        for name in ("pilz_ptp", "ompl_rrtc"):
            self.arm.set_start_state(robot_state=self.state_of(q0))
            self.arm.set_goal_state(robot_state=self.state_of(goal))
            if self.execute(self.arm, self.params[name]):
                return
            self.log.warning("%s で動けませんでした" % name)
        raise RuntimeError("アームが目標の姿勢まで動けません")

    def move_tip(self, x, y, z, yaw):
        """エンドエフェクタ底面（磁石の中点の真下）を (x, y, z) へ。下向き、グリッパーの向きは yaw"""
        goal = self.ik(self.current_arm(), self.gripper_pose(x, y, z, yaw))
        if goal is None:
            raise RuntimeError("その位置に届きません: (%.3f, %.3f, %.3f)" % (x, y, z))
        self.move_joints(goal)

    def reachable(self, x, y, z_low, yaw):
        """(x, y) の真上から z_low まで、ぶつからずにまっすぐ下りられるか"""
        return self.descent(self.home_q, x, y, z_low, yaw, tries=6) is not None

    def check_reach(self):
        """全部のマスと駒台に届くかを調べて表示する（駒の上面の高さと、移動の高さの両方）"""
        L = self.layout
        bad = []
        lines = []
        for r in range(1, 10):
            row = ""
            for f in range(9, 0, -1):
                x, y = L.square(f, r)
                z = L.surface_z(x, y)
                ok = all(self.reachable(x, y, z + PIECE_T, yaw) for yaw in (YAW_OWN, YAW_OPP))
                row += "○" if ok else "×"
                if not ok:
                    bad.append("%d%s" % (f, "一二三四五六七八九"[r - 1]))
            lines.append("  %s %s" % (row, "一二三四五六七八九"[r - 1]))
        kd = 0
        for kind in HAND_KINDS:
            for i in range(SLOT_COLUMNS):
                x, y = L.slot(True, kind, i)
                if not self.reachable(x, y, L.surface_z(x, y) + PIECE_T, YAW_OWN):
                    kd += 1
        self.log.info("届くか（○/×、上が一段目、左が９筋）:\n  ９８７６５４３２１\n" + "\n".join(lines))
        if bad or kd:
            self.log.warning("届かないマス: %s / 駒台で届かない置き場所: %d か所。board_x, board_y を調整してください"
                             % (" ".join(bad) or "なし", kd))
        else:
            self.log.info("すべてのマスと駒台に届きます")
        return not bad and not kd

    def reach_sweep(self):
        """盤の位置（board_x）を変えながら、届かない場所の数を数える"""
        orig = self.layout
        res = []
        for bx in [0.22 + 0.01 * i for i in range(11)]:
            self.layout = Layout(orig.robot_side, bx, orig.board_y)
            n = 0
            for f in range(1, 10):
                for r in range(1, 10):
                    x, y = self.layout.square(f, r)
                    z = self.layout.surface_z(x, y)
                    if not all(self.reachable(x, y, z + PIECE_T, yw) for yw in (YAW_OWN, YAW_OPP)):
                        n += 1
            k = 0
            for kind in HAND_KINDS:
                for i in range(SLOT_COLUMNS):
                    x, y = self.layout.slot(True, kind, i)
                    if not self.reachable(x, y, self.layout.surface_z(x, y) + PIECE_T, YAW_OWN):
                        k += 1
            res.append("board_x=%.2f: 届かないマス %d / 駒台 %d" % (bx, n, k))
        self.layout = orig
        self.log.info("盤の位置と届く範囲:\n" + "\n".join(res))

    def hold_block(self):
        self.gripper.set_start_state_to_current_state()
        st = RobotState(self.model)
        st.set_joint_group_positions("gripper", [GRIPPER_HOLD])
        self.gripper.set_goal_state(robot_state=st)
        self.execute(self.gripper, self.params["ompl_rrtc"])

    def ready(self):
        self.move_tip(*READY, YAW_OWN)

    def down_up(self, x, y, z_low, yaw, magnet):
        """(x, y) の真上へ行き、まっすぐ下りて磁石を magnet にし、まっすぐ上がる"""
        path = self.descent(self.current_arm(), x, y, z_low, yaw)
        if path is None:
            raise RuntimeError("(%.3f, %.3f) にぶつからずに下りられません" % (x, y))
        self.move_joints(path[0])
        self.run_path(path, 0.15)
        self.io.move_magnet(magnet)
        self.run_path(path[::-1], 0.15)

    def pick(self, x, y, surface, yaw):
        self.io.move_magnet(LIFT_UP)
        self.down_up(x, y, surface + PIECE_T, yaw, LIFT_DOWN)

    def place(self, x, y, surface):
        self.down_up(x, y, surface + PIECE_T, YAW_OWN, LIFT_UP)

    # ---------------------------------------------------------------- 1手
    def do_move(self, msg):
        L = self.layout
        self.log.info("to_arm: %s（成る=%d 打ち駒=%d 取る=%d）" % (usi_of(msg), msg.naruka, msg.utigoma, msg.take))
        before = self.io.board_before(msg)
        if before is None:
            self.log.warning("指す前の局面（shogi/position）が見つかりません。駒台の位置は推定で決めます")
        si = 0 if L.robot_color > 0 else 1
        px, py = L.square(msg.place_x, msg.place_y)

        if msg.take:
            kind = HAND_KINDS[msg.take - 1]
            if before is not None:
                index = before.hand[si][msg.take]
            else:
                index = 8 + self.extra_captures if kind == "P" else 2 + self.extra_captures
                self.extra_captures += 1
            sx, sy = L.slot(True, kind, index)
            self.log.info("駒を取る: %s を駒台（%s の %d 枚目）へ" % (kind, kind, index + 1))
            self.pick(px, py, L.surface_z(px, py), YAW_OPP)
            self.place(sx, sy, L.surface_z(sx, sy))

        if msg.utigoma:
            kind = HAND_KINDS[msg.utigoma - 1]
            n = before.hand[si][msg.utigoma] if before is not None else 1
            fx, fy = L.slot(True, kind, max(n - 1, 0))
        else:
            fx, fy = L.square(msg.pick_x, msg.pick_y)
        self.pick(fx, fy, L.surface_z(fx, fy), YAW_OWN)
        self.place(px, py, L.surface_z(px, py))
        self.ready()

    def run(self):
        if self.io.get_parameter("reach_sweep").value:
            self.reach_sweep()
        self.check_reach()
        self.io.set_busy(True)
        try:
            self.hold_block()
            self.io.move_magnet(LIFT_UP)
            self.ready()
        finally:
            self.io.set_busy(False)
        self.log.info("準備ができました。to_arm を待っています")
        while rclpy.ok():
            try:
                msg = self.io.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            self.io.set_busy(True)
            try:
                self.do_move(msg)
            except Exception as e:
                self.log.error("動作に失敗しました: %s" % e)
                try:
                    self.ready()
                except Exception:
                    pass
            finally:
                self.io.set_busy(self.io.jobs.qsize() > 0)


def main(args=None):
    rclpy.init(args=args)
    io = ArmIO()
    ex = MultiThreadedExecutor()
    ex.add_node(io)
    threading.Thread(target=ex.spin, daemon=True).start()
    try:
        Arm(io).run()
    except KeyboardInterrupt:
        pass
    finally:
        ex.shutdown()
        io.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
