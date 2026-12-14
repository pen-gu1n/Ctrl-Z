"""シミュレーションの駒を動かすノード（現実の「磁石」と「人間の手」の代わり）。

- 磁石: エンドエフェクタの磁石が下がっていて（ctrlz_magnet_lift_joint < 4mm）、真下に駒があればくっつける。
        くっついている駒は磁石について動く。磁石が上がったら、その場の台（盤・駒台・机）の上に落とす。
- 成り: to_arm で naruka=1 の手は、駒をおろす位置で離したときに裏返す（見た目だけ）。
- 人間の手: shogi/position（play ノードが配信するSFEN）で人間が指したら、その局面どおりに駒を瞬間移動させる。
            アームが動いている間（/ctrlz/arm_busy）は待つ。ロボットが指した直後の局面は、アームが
            置き終わってから、ずれていた駒だけを直す（「待った」で戻したときもこれで盤が戻る）。
- 人間の手（盤面認識で読むとき）: /ctrlz/human_move（std_msgs/String, "7g7f" や "76歩"）で、
            play ノードに知らせずに盤の駒を動かす（現実で人間が駒を動かすのと同じ）。
- 盤面認識の代わり: 盤の上の駒を見て shogi/board_observation（syogi_interfaces/BoardObservation）に配信する。

Gazebo の駒は static モデルで、/world/<world>/set_pose サービス（ros_gz_bridge）で動かす。
"""
import math
import threading

import rclpy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.time import Time
from ros_gz_interfaces.srv import SetEntityPose
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool, String
from shogi_engine.core import parse_move
from syogi_interfaces.msg import BoardObservation, ToArm
from tf2_ros import Buffer, TransformListener

from .layout import PIECE_T, Layout, quat_from_rpy
from .pieces import board_from_sfen, make_pieces, observe, plan_sync

LIFT_JOINT = "ctrlz_magnet_lift_joint"
MAGNET_ON = 0.004      # 磁石がこれより下がっていれば駒にくっつく [m]
GRAB_XY = 0.008        # 駒の中心（磁石の中点）とのずれがこれ以内ならくっつく [m]
GRAB_Z = 0.004         # 駒の上面とエンドエフェクタの底面の距離がこれ以内ならくっつく [m]
SETTLE_SEC = 3.0       # ロボットの手の局面を受け取ってから、アームの動作を待つ時間 [s]


class PieceSim(Node):
    def __init__(self):
        super().__init__("ctrlz_piece_sim")
        self.declare_parameter("robot_side", "gote")
        self.declare_parameter("board_x", 0.235)
        self.declare_parameter("board_y", 0.0)
        self.declare_parameter("world", "ctrlz")
        self.declare_parameter("start_sfen", "startpos")
        self.declare_parameter("rate", 30.0)
        self.declare_parameter("observation_rate", 4.0)   # 盤面認識の代わりの配信 [回/秒]。0 で配信しない
        p = self.get_parameter
        self.layout = Layout(p("robot_side").value, p("board_x").value, p("board_y").value)
        self.pieces = make_pieces(board_from_sfen(p("start_sfen").value), self.layout)

        self.lock = threading.Lock()
        self.lift = None
        self.held = None          # (piece, dx, dy, dz, dyaw)  ※エンドエフェクタ底面の座標系で
        self.pending_promotions = []   # [(x, y)] 成る手のおろす位置
        self.arm_busy = False
        self.latest_sfen = None
        self.latest_time = None
        self.synced_sfen = None
        self.manual = None        # (そのときの latest_sfen, /ctrlz/human_move で動かした後の局面)

        cb = ReentrantCallbackGroup()
        self.tf = Buffer()
        self.tf_listener = TransformListener(self.tf, self)
        self.create_subscription(JointState, "/joint_states", self.on_joint_states, 10)
        self.create_subscription(ToArm, "to_arm", self.on_to_arm, 10)
        self.create_subscription(String, "shogi/position", self.on_position, 10)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(Bool, "/ctrlz/arm_busy", self.on_busy, latched)
        self.create_subscription(String, "/ctrlz/human_move", self.on_human_move, 10, callback_group=cb)
        self.obs_pub = self.create_publisher(BoardObservation, "shogi/board_observation", 10)
        if p("observation_rate").value > 0:
            self.create_timer(1.0 / p("observation_rate").value, self.publish_observation, callback_group=cb)
        self.pose_cli = self.create_client(SetEntityPose, "/world/%s/set_pose" % p("world").value,
                                           callback_group=cb)
        self.create_timer(1.0 / p("rate").value, self.tick, callback_group=cb)
        self.get_logger().info("駒 %d 枚。ロボットは%s側" % (
            len(self.pieces), "先手" if self.layout.robot_color > 0 else "後手"))

    # ---------------------------------------------------------------- 入力
    def on_joint_states(self, msg):
        if LIFT_JOINT in msg.name:
            self.lift = msg.position[msg.name.index(LIFT_JOINT)]

    def on_to_arm(self, msg):
        if msg.naruka:
            with self.lock:
                self.pending_promotions.append(self.layout.square(msg.place_x, msg.place_y))

    def on_position(self, msg):
        with self.lock:
            self.latest_sfen = msg.data
            self.latest_time = self.get_clock().now()

    def on_busy(self, msg):
        self.arm_busy = msg.data

    def on_human_move(self, msg):
        """人間が盤の駒を動かす（play ノードには知らせない。盤面認識で読み取らせる）"""
        text = msg.data.strip()
        with self.lock:
            if self.manual is not None and self.manual[0] == self.latest_sfen:
                board = self.manual[1]
            else:
                board = board_from_sfen(self.latest_sfen or self.get_parameter("start_sfen").value)
            if board.side == self.layout.robot_color:
                self.get_logger().warning("人間の手: いまはロボットの手番です（%s は動かしません）" % text)
                return
            if self.arm_busy or self.held is not None:
                self.get_logger().warning("人間の手: アームが動いているので動かしません")
                return
            want_promo = text.endswith("+") or text.endswith("成")
            cands, err = parse_move(text, board, board.legal_moves(), -1)
            if err or not cands:
                self.get_logger().error("人間の手: %s を指せません（%s）" % (text, err or "読み取れません"))
                return
            m = [c for c in cands if c[2] == (1 if want_promo else 0)] or cands
            board = board.copy()
            board.make(m[0])
            try:
                moves = plan_sync(self.pieces, board, self.layout)
            except ValueError as e:
                self.get_logger().error("人間の手: 駒を並べられません: %s" % e)
                return
            for pc, promoted, x, y, z, yaw in moves:
                pc.promoted, pc.x, pc.y, pc.z, pc.yaw = promoted, x, y, z, yaw
                self.show(pc)
            self.manual = (self.latest_sfen, board)
            self.get_logger().info("人間の手: %s（%d 枚移動）" % (text, len(moves)))

    def publish_observation(self):
        msg = BoardObservation()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "ctrlz_sim"
        with self.lock:
            msg.board_sfen = observe(self.pieces, self.layout)
        msg.valid = True
        msg.confidence = [1.0] * 81
        self.obs_pub.publish(msg)

    # ---------------------------------------------------------------- Gazebo
    def set_pose(self, name, x, y, z, yaw):
        req = SetEntityPose.Request()
        req.entity.name = name
        req.entity.type = req.entity.MODEL
        req.pose.position.x, req.pose.position.y, req.pose.position.z = float(x), float(y), float(z)
        q = quat_from_rpy(0.0, 0.0, yaw)
        req.pose.orientation.x, req.pose.orientation.y, req.pose.orientation.z, req.pose.orientation.w = q
        return self.pose_cli.call_async(req)

    def show(self, piece):
        """piece の今の位置・表裏を Gazebo に反映する"""
        self.set_pose(piece.visible_name, piece.x, piece.y, piece.z, piece.yaw)
        other = piece.name if piece.promoted else piece.pro_name
        if other:
            self.set_pose(other, *piece.hidden_pose(not piece.promoted))

    # ---------------------------------------------------------------- 毎周期
    def tip_pose(self):
        """エンドエフェクタ底面（ctrlz_ee_tip）の (x, y, z, yaw)。yaw はエンドエフェクタの X（磁石が並ぶ向き）"""
        try:
            t = self.tf.lookup_transform("base_link", "ctrlz_ee_tip", Time(), timeout=Duration(seconds=0.0))
        except Exception:
            return None
        tr, q = t.transform.translation, t.transform.rotation
        # ee_tip の X 軸を世界座標で
        xx = 1 - 2 * (q.y * q.y + q.z * q.z)
        xy = 2 * (q.x * q.y + q.w * q.z)
        return tr.x, tr.y, tr.z, math.atan2(xy, xx)

    def tick(self):
        if not self.pose_cli.service_is_ready():
            return
        if not getattr(self, "_shown", False):
            for pc in self.pieces:
                self.show(pc)
            self._shown = True
        tip = self.tip_pose()
        with self.lock:
            if tip is not None and self.lift is not None:
                self.update_magnet(tip)
            if (not self.arm_busy and self.held is None and self.latest_sfen
                    and self.latest_sfen != self.synced_sfen):
                self.sync_position(self.latest_sfen)

    def update_magnet(self, tip):
        x, y, z, yaw = tip
        on = self.lift < MAGNET_ON
        if self.held is None and on:
            for pc in self.pieces:
                top = pc.z + PIECE_T
                if math.hypot(pc.x - x, pc.y - y) <= GRAB_XY and abs(top - z) <= GRAB_Z:
                    c, s = math.cos(-yaw), math.sin(-yaw)
                    dx, dy = pc.x - x, pc.y - y
                    self.held = (pc, c * dx - s * dy, s * dx + c * dy, pc.z - z, pc.yaw - yaw)
                    self.get_logger().info("磁石: %s をつかみました" % pc)
                    break
        elif self.held is not None:
            pc, dx, dy, dz, dyaw = self.held
            c, s = math.cos(yaw), math.sin(yaw)
            pc.x, pc.y = x + c * dx - s * dy, y + s * dx + c * dy
            pc.yaw = math.atan2(math.sin(yaw + dyaw), math.cos(yaw + dyaw))
            if on:
                pc.z = z + dz
            else:
                pc.z = self.layout.surface_z(pc.x, pc.y)
                self.held = None
                if pc.promoted and self.layout.on_komadai(pc.x, pc.y):
                    pc.promoted = False   # 取った成駒は、駒台では表に戻す
                    self.get_logger().info("駒台: %s を表に戻しました" % pc)
                for i, (px, py) in enumerate(self.pending_promotions):
                    if math.hypot(px - pc.x, py - pc.y) <= 0.012 and pc.pro_name and not pc.promoted:
                        pc.promoted = True
                        del self.pending_promotions[i]
                        self.get_logger().info("成り: %s を裏返しました" % pc)
                        break
                self.get_logger().info("磁石: %s を離しました" % pc)
            self.show(pc)

    def sync_position(self, sfen):
        """人間が指した局面に合わせて駒を動かす（ロボットの手番になった局面だけ）"""
        try:
            board = board_from_sfen(sfen)
        except Exception as e:
            self.get_logger().error("SFENを読めません: %s (%s)" % (sfen, e))
            self.synced_sfen = sfen
            return
        if board.side != self.layout.robot_color:
            # ロボットが指した直後の局面（または「待った」）。駒はアームが動かすので、
            # アームが受け取って動き出すまで少し待ち、止まってからずれだけを直す
            if self.get_clock().now() - self.latest_time < Duration(seconds=SETTLE_SEC):
                return
        try:
            moves = plan_sync(self.pieces, board, self.layout)
        except ValueError as e:
            self.get_logger().error("駒を並べられません: %s" % e)
            self.synced_sfen = sfen
            return
        for pc, promoted, x, y, z, yaw in moves:
            if board.side != self.layout.robot_color:
                self.get_logger().warning("%s が局面どおりの位置にないので、置き直します" % pc)
            pc.promoted, pc.x, pc.y, pc.z, pc.yaw = promoted, x, y, z, yaw
            self.show(pc)
        if moves and board.side == self.layout.robot_color:
            self.get_logger().info("人間の手を反映しました（%d 枚移動）" % len(moves))
        self.synced_sfen = sfen


def main(args=None):
    rclpy.init(args=args)
    node = PieceSim()
    ex = MultiThreadedExecutor()
    ex.add_node(node)
    try:
        ex.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
