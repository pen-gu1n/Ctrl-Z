#!/usr/bin/env python3
"""
4. crane_x7_mover.py
ROS 2 トピック (/shogi_move) を受信し、MoveIt 2 経由で CRANE-X7 を動かすノード。

実行例:
  # 実機 / MoveIt 2 なしで通信と座標計算だけ検証する
  python3 crane_x7_mover.py --dry-run

  # MoveIt 2 実機・シミュレータに接続して本番実行
  python3 crane_x7_mover.py --side gote
"""

from __future__ import annotations

import argparse
import json
import queue
import threading
import time
from typing import Tuple

import rclpy
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from geometry_msgs.msg import Pose, Quaternion
from moveit_msgs.action import ExecuteTrajectory, MoveGroup
from moveit_msgs.msg import (
    BoundingVolume,
    CollisionObject,
    Constraints,
    JointConstraint,
    MoveItErrorCodes,
    OrientationConstraint,
    PlanningScene,
    PositionConstraint,
    RobotTrajectory,
)
from moveit_msgs.srv import GetCartesianPath
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String

from shogi_config import BoardCoordinateMapper, ShogiRobotConfig, rpy_deg_to_quat_xyzw
from shogi_parser import ShogiMove, UniversalMoveParser

MOVEIT_ERR_NAMES = {
    MoveItErrorCodes.SUCCESS: "SUCCESS",
    MoveItErrorCodes.PLANNING_FAILED: "PLANNING_FAILED",
    MoveItErrorCodes.INVALID_MOTION_PLAN: "INVALID_MOTION_PLAN",
    MoveItErrorCodes.CONTROL_FAILED: "CONTROL_FAILED",
    MoveItErrorCodes.TIMED_OUT: "TIMED_OUT",
    MoveItErrorCodes.START_STATE_IN_COLLISION: "START_STATE_IN_COLLISION",
    MoveItErrorCodes.GOAL_IN_COLLISION: "GOAL_IN_COLLISION",
    MoveItErrorCodes.NO_IK_SOLUTION: "NO_IK_SOLUTION",
}


class CraneX7MoverNode(Node):
    def __init__(self, cfg: ShogiRobotConfig, dry_run: bool = False):
        super().__init__("crane_x7_shogi_mover")
        self.cfg = cfg
        self.dry_run = dry_run
        self.mapper = BoardCoordinateMapper(cfg)

        self._cb_group = ReentrantCallbackGroup()
        self._move_queue: queue.Queue[ShogiMove] = queue.Queue()
        self._stop_event = threading.Event()

        # トピック送受信
        self.create_subscription(
            String, cfg.move_topic, self._move_cb, 10, callback_group=self._cb_group
        )
        self._status_pub = self.create_publisher(String, cfg.status_topic, 10)
        self._scene_pub = self.create_publisher(PlanningScene, "/planning_scene", 10)

        # MoveIt 2 クライアント
        self._move_group_client = ActionClient(
            self, MoveGroup, "/move_action", callback_group=self._cb_group
        )
        self._exec_traj_client = ActionClient(
            self, ExecuteTrajectory, "/execute_trajectory", callback_group=self._cb_group
        )
        self._cartesian_client = self.create_client(
            GetCartesianPath, "/compute_cartesian_path", callback_group=self._cb_group
        )

        # 動作実行専用ワーカースレッド（コールバックのデッドロックを防止）
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------
    # トピック受信・ステータス送信
    # ------------------------------------------------------------------
    def _move_cb(self, msg: String):
        move = UniversalMoveParser.parse_stateless(msg.data)
        if move is None:
            self.get_logger().warn(f"[受信無視] 解釈できない形式: {msg.data}")
            return
        self.get_logger().info(f"[受信 <- {self.cfg.move_topic}] {move.raw} (dst={move.dst})")
        self._move_queue.put(move)

    def _publish_status(self, status: str, raw: str, detail: str = ""):
        payload = json.dumps({"status": status, "raw": raw, "detail": detail}, ensure_ascii=False)
        self._status_pub.publish(String(data=payload))

    # ------------------------------------------------------------------
    # 起動準備 & 盤面衝突モデルの登録
    # ------------------------------------------------------------------
    def wait_until_ready(self, timeout_sec: float = 15.0) -> bool:
        if self.dry_run:
            self.get_logger().info(
                f"[DRY-RUN] MoveIt 2 接続なし。{self.cfg.move_topic} の受信待機を開始します。"
            )
            return True

        self.get_logger().info("MoveIt 2 (/move_action, /compute_cartesian_path) へ接続中...")
        ok1 = self._move_group_client.wait_for_server(timeout_sec=timeout_sec)
        ok2 = self._exec_traj_client.wait_for_server(timeout_sec=timeout_sec)
        ok3 = self._cartesian_client.wait_for_service(timeout_sec=timeout_sec)

        if not (ok1 and ok2 and ok3):
            self.get_logger().error(
                "MoveIt 2 サーバーが見つかりません。先に CRANE-X7 の MoveIt 2 Launch を起動してください。"
            )
            return False

        if self.cfg.publish_board_collision:
            time.sleep(0.5)  # Publisher 確立待ち
            self._register_board_collision()

        self.get_logger().info("MoveIt 2 接続完了。ホーム姿勢へ移動して待機します。")
        self.move_to_home()
        self.set_gripper(open_gripper=True)
        return True

    def _register_board_collision(self):
        co = CollisionObject()
        co.header.frame_id = self.cfg.base_frame
        co.id = "shogi_board"

        box = SolidPrimitive()
        box.type = SolidPrimitive.BOX
        thickness = 0.03
        box.dimensions = [
            self.cfg.square_step_rank * 9.5,
            self.cfg.square_step_file * 9.5,
            thickness,
        ]

        qx, qy, qz, qw = rpy_deg_to_quat_xyzw(0.0, 0.0, self.cfg.board_yaw_deg)
        pose = Pose()
        pose.position.x = self.cfg.board_center_x
        pose.position.y = self.cfg.board_center_y
        pose.position.z = self.cfg.board_surface_z - (thickness / 2.0) - 0.003
        pose.orientation = Quaternion(x=qx, y=qy, z=qz, w=qw)

        co.primitives.append(box)
        co.primitive_poses.append(pose)
        co.operation = CollisionObject.ADD

        scene = PlanningScene(is_diff=True)
        scene.world.collision_objects.append(co)
        self._scene_pub.publish(scene)
        self.get_logger().info("PlanningScene に将棋盤の衝突モデルを登録しました。")

    # ------------------------------------------------------------------
    # 指し手の実行シーケンス
    # ------------------------------------------------------------------
    def _worker_loop(self):
        while not self._stop_event.is_set():
            try:
                move = self._move_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            try:
                self._publish_status("MOVING", move.raw)
                ok = self._execute_move(move)
                self._publish_status("DONE" if ok else "ERROR", move.raw)
            except Exception as e:
                self.get_logger().error(f"実行エラー ({move.raw}): {e}")
                self._publish_status("ERROR", move.raw, str(e))
            finally:
                self._move_queue.task_done()

    def _execute_move(self, move: ShogiMove) -> bool:
        self.get_logger().info(f"========== [動作開始] {move.raw} ==========")
        dst_x, dst_y = self.mapper.square_to_xy(*move.dst)
        dst_z = self.cfg.board_surface_z

        # 1. 駒取りがある場合は先に相手の駒を駒台へ退避
        if move.captured_piece:
            kx, ky, kz = self.mapper.komadai_to_xyz(move.captured_piece, move.captured_index)
            self.get_logger().info(f"[駒取り退避] {move.dst} ({move.captured_piece}) -> 駒台")
            if not self._pick_and_place((dst_x, dst_y, dst_z), (kx, ky, kz)):
                return False

        # 2. 移動元座標を決定（駒打ち or 盤上移動）
        if move.is_drop:
            piece = move.drop_piece or "P"
            src_x, src_y, src_z = self.mapper.komadai_to_xyz(piece)
            self.get_logger().info(f"[駒打ち] 駒台({piece}) -> {move.dst}")
        else:
            if move.src is None:
                self.get_logger().error("移動元 (src) が不明なため実行できません。")
                return False
            src_x, src_y = self.mapper.square_to_xy(*move.src)
            src_z = self.cfg.board_surface_z
            self.get_logger().info(f"[駒移動] {move.src} -> {move.dst}")

        # 3. Pick & Place 実行
        if not self._pick_and_place((src_x, src_y, src_z), (dst_x, dst_y, dst_z)):
            return False

        # 4. ホーム待機 & 成り通知
        self.move_to_home()
        if move.promote:
            self.get_logger().warn(f"[成り] {move.dst} の駒を裏返してください。")
            if not self.dry_run and self.cfg.pause_on_promotion_sec > 0:
                time.sleep(self.cfg.pause_on_promotion_sec)

        self.get_logger().info(f"========== [動作完了] {move.raw} ==========")
        return True

    def _make_pose(self, x: float, y: float, surface_z: float, z_offset: float) -> Pose:
        qx, qy, qz, qw = rpy_deg_to_quat_xyzw(*self.cfg.downward_rpy_deg)
        pose = Pose()
        pose.position.x = x
        pose.position.y = y
        pose.position.z = self.mapper.ee_target_z(surface_z, z_offset)
        pose.orientation = Quaternion(x=qx, y=qy, z=qz, w=qw)
        return pose

    def _pick_and_place(
        self, pick_xyz: Tuple[float, float, float], place_xyz: Tuple[float, float, float]
    ) -> bool:
        """上空移動 -> 垂直降下 -> 把持 -> 垂直上昇 -> 移動先上空 -> 垂直降下 -> 解放 -> 垂直上昇"""
        px, py, pz = pick_xyz
        tx, ty, tz = place_xyz
        grasp_z = self.cfg.piece_grasp_height_z
        safe_z = self.cfg.approach_clearance_z

        pick_above = self._make_pose(px, py, pz, safe_z)
        pick_grasp = self._make_pose(px, py, pz, grasp_z)
        place_above = self._make_pose(tx, ty, tz, safe_z)
        place_drop = self._make_pose(tx, ty, tz, grasp_z + 0.002)

        if self.dry_run:
            self.get_logger().info(
                f"[DRY-RUN 軌道] "
                f"Pick({px:+.3f}, {py:+.3f}, ee_z={pick_grasp.position.z:.3f}) -> "
                f"Place({tx:+.3f}, {ty:+.3f}, ee_z={place_drop.position.z:.3f})"
            )
            return True

        steps = [
            lambda: self.set_gripper(open_gripper=True),
            lambda: self.move_to_pose(pick_above),
            lambda: self.move_cartesian_linear(pick_grasp),
            lambda: self.set_gripper(open_gripper=False),
            lambda: (time.sleep(0.15) or True),
            lambda: self.move_cartesian_linear(pick_above),
            lambda: self.move_to_pose(place_above),
            lambda: self.move_cartesian_linear(place_drop),
            lambda: self.set_gripper(open_gripper=True),
            lambda: (time.sleep(0.15) or True),
            lambda: self.move_cartesian_linear(place_above),
        ]
        for step in steps:
            if not step():
                return False
        return True

    # ------------------------------------------------------------------
    # MoveIt 2 低レベル制御
    # ------------------------------------------------------------------
    def _wait_future(self, future, timeout_sec: float = 30.0):
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(timeout=timeout_sec):
            raise TimeoutError("MoveIt 2 応答がタイムアウトしました。")
        return future.result()

    def _send_move_group_goal(self, goal: MoveGroup.Goal) -> bool:
        goal.request.num_planning_attempts = 5
        goal.request.allowed_planning_time = 5.0
        goal.request.max_velocity_scaling_factor = self.cfg.velocity_scale
        goal.request.max_acceleration_scaling_factor = self.cfg.acceleration_scale
        goal.request.start_state.is_diff = True
        goal.planning_options.plan_only = False
        goal.planning_options.replan = True
        goal.planning_options.replan_attempts = 3

        gh = self._wait_future(self._move_group_client.send_goal_async(goal))
        if not gh or not gh.accepted:
            self.get_logger().error("MoveGroup ゴールが拒否されました。")
            return False

        res_wrap = self._wait_future(gh.get_result_async(), timeout_sec=45.0)
        code = res_wrap.result.error_code.val
        if code != MoveItErrorCodes.SUCCESS:
            name = MOVEIT_ERR_NAMES.get(code, f"CODE_{code}")
            self.get_logger().error(f"MoveGroup 実行失敗: {name} ({code})")
            return False
        return True

    def move_to_pose(self, target_pose: Pose) -> bool:
        goal = MoveGroup.Goal()
        goal.request.group_name = self.cfg.arm_group

        ws = goal.request.workspace_parameters
        ws.header.frame_id = self.cfg.base_frame
        ws.min_corner.x, ws.min_corner.y, ws.min_corner.z = -0.6, -0.6, -0.2
        ws.max_corner.x, ws.max_corner.y, ws.max_corner.z = 0.8, 0.6, 0.8

        pc = PositionConstraint()
        pc.header.frame_id = self.cfg.base_frame
        pc.link_name = self.cfg.ee_link
        box = SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[0.006, 0.006, 0.006])
        box_pose = Pose(position=target_pose.position, orientation=Quaternion(w=1.0))
        pc.constraint_region = BoundingVolume(primitives=[box], primitive_poses=[box_pose])
        pc.weight = 1.0

        oc = OrientationConstraint()
        oc.header.frame_id = self.cfg.base_frame
        oc.link_name = self.cfg.ee_link
        oc.orientation = target_pose.orientation
        oc.absolute_x_axis_tolerance = 0.08
        oc.absolute_y_axis_tolerance = 0.08
        oc.absolute_z_axis_tolerance = 0.15
        oc.weight = 1.0

        goal.request.goal_constraints.append(
            Constraints(position_constraints=[pc], orientation_constraints=[oc])
        )
        return self._send_move_group_goal(goal)

    def move_cartesian_linear(self, target_pose: Pose) -> bool:
        req = GetCartesianPath.Request()
        req.header.frame_id = self.cfg.base_frame
        req.group_name = self.cfg.arm_group
        req.link_name = self.cfg.ee_link
        req.waypoints = [target_pose]
        req.max_step = 0.005
        req.avoid_collisions = True
        req.start_state.is_diff = True
        if hasattr(req, "jump_threshold"):
            req.jump_threshold = 0.0

        res = self._wait_future(self._cartesian_client.call_async(req))
        if res is None or res.fraction < 0.90:
            return self.move_to_pose(target_pose)

        traj = self._scale_trajectory(res.solution, self.cfg.cartesian_speed_scale)
        gh = self._wait_future(
            self._exec_traj_client.send_goal_async(ExecuteTrajectory.Goal(trajectory=traj))
        )
        if not gh or not gh.accepted:
            return False
        res_wrap = self._wait_future(gh.get_result_async(), timeout_sec=30.0)
        return res_wrap.result.error_code.val == MoveItErrorCodes.SUCCESS

    @staticmethod
    def _scale_trajectory(traj: RobotTrajectory, scale: float) -> RobotTrajectory:
        scale = max(0.05, min(1.0, scale))
        for pt in traj.joint_trajectory.points:
            t = pt.time_from_start.sec + pt.time_from_start.nanosec * 1e-9
            nt = t / scale
            pt.time_from_start.sec = int(nt)
            pt.time_from_start.nanosec = int((nt - int(nt)) * 1e9)
            pt.velocities = [v * scale for v in pt.velocities]
            pt.accelerations = [a * (scale ** 2) for a in pt.accelerations]
        return traj

    def set_gripper(self, open_gripper: bool) -> bool:
        if self.dry_run:
            return True
        target = self.cfg.gripper_open_rad if open_gripper else self.cfg.gripper_close_rad
        goal = MoveGroup.Goal()
        goal.request.group_name = self.cfg.gripper_group
        jc = JointConstraint(
            joint_name=self.cfg.gripper_joint_name,
            position=target,
            tolerance_above=0.03,
            tolerance_below=0.03,
            weight=1.0,
        )
        goal.request.goal_constraints.append(Constraints(joint_constraints=[jc]))
        return self._send_move_group_goal(goal)

    def move_to_home(self) -> bool:
        if self.dry_run or not self.cfg.home_joints:
            return True
        goal = MoveGroup.Goal()
        goal.request.group_name = self.cfg.arm_group
        jcs = [
            JointConstraint(
                joint_name=name, position=pos, tolerance_above=0.02, tolerance_below=0.02, weight=1.0
            )
            for name, pos in self.cfg.home_joints.items()
        ]
        goal.request.goal_constraints.append(Constraints(joint_constraints=jcs))
        return self._send_move_group_goal(goal)

    def shutdown(self):
        self._stop_event.set()


def main():
    parser = argparse.ArgumentParser(description="CRANE-X7 MoveIt 2 受信・動作ノード")
    parser.add_argument("--side", choices=["sente", "gote"], default="gote", help="ロボットの手番側")
    parser.add_argument("--dry-run", action="store_true", help="MoveIt 2 なしで通信と座標だけテスト")
    args = parser.parse_args()

    cfg = ShogiRobotConfig(robot_side=args.side)
    rclpy.init()
    node = CraneX7MoverNode(cfg, dry_run=args.dry_run)
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    spin_thread = threading.Thread(target=executor.spin, daemon=True)
    spin_thread.start()

    try:
        if not node.wait_until_ready():
            return
        while rclpy.ok():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown()
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
