#!/usr/bin/env python3
"""
1. shogi_config.py
CRANE-X7 のハードウェア設定・将棋盤キャリブレーション・3D座標変換モジュール（ROS非依存）
単体実行すると、現在の設定で計算される盤面座標（9一 / 5五 / 1九）を確認できます。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Dict, Optional, Tuple


@dataclass
class ShogiRobotConfig:
    # --- ROS 2 トピック名（データのやり取り窓口） ---
    move_topic: str = "/shogi_move"
    status_topic: str = "/shogi_arm_status"

    # --- CRANE-X7 MoveIt 2 構成 (rt-net/crane_x7_ros 準拠) ---
    base_frame: str = "base_link"
    arm_group: str = "arm"
    gripper_group: str = "gripper"
    ee_link: str = "crane_x7_gripper_base_link"
    gripper_joint_name: str = "crane_x7_gripper_finger_a_joint"

    # グリッパー開閉角度 [rad]（実機の駒サイズに合わせて調整）
    gripper_open_rad: float = 0.80
    gripper_close_rad: float = 0.25

    # 速度・加速度スケーリング（実機テスト時は 0.15〜0.25 推奨）
    velocity_scale: float = 0.25
    acceleration_scale: float = 0.25
    cartesian_speed_scale: float = 0.20  # 垂直降下・上昇の速度

    # 手先を盤面に対して真下に向ける姿勢 (Roll, Pitch, Yaw [deg])
    downward_rpy_deg: Tuple[float, float, float] = (180.0, 0.0, 0.0)

    # 待機姿勢（ホームポジションの7軸角度 [rad]）
    home_joints: Dict[str, float] = field(
        default_factory=lambda: {
            "crane_x7_shoulder_fixed_part_pan_joint": 0.0,
            "crane_x7_shoulder_revolute_part_tilt_joint": -0.35,
            "crane_x7_upper_arm_revolute_part_twist_joint": 0.0,
            "crane_x7_upper_arm_revolute_part_rotate_joint": -1.75,
            "crane_x7_lower_arm_fixed_part_joint": 0.0,
            "crane_x7_lower_arm_revolute_part_joint": -0.95,
            "crane_x7_wrist_joint": 0.0,
        }
    )

    # --- 将棋盤の配置・寸法 [m] ---
    # shogi_cli.py では AI が「△後手」のためデフォルトは "gote"
    robot_side: str = "gote"  # "sente" (九段が手前) or "gote" (一段が手前)

    # 簡易設定：5五（盤面中心）の位置と傾き
    board_center_x: float = 0.28       # ロボット正面距離
    board_center_y: float = 0.00       # 左右オフセット
    board_surface_z: float = 0.02      # 盤面上面の高さ (base_link基準)
    board_yaw_deg: float = 0.0         # 盤面の水平回転ズレ [deg]
    square_step_rank: float = 0.036    # 段方向（縦）の1マス幅（約36mm）
    square_step_file: float = 0.033    # 筋方向（横）の1マス幅（約33mm）

    # 【推奨】高精度3点キャリブレーション (9一, 1一, 9九 の (x, y) を実測入力)
    # 3点すべてに座標を入れると上の簡易設定より優先され、盤面の傾きも自動補正される
    calib_91: Optional[Tuple[float, float]] = None
    calib_11: Optional[Tuple[float, float]] = None
    calib_99: Optional[Tuple[float, float]] = None

    # --- 高さオフセット [m] ---
    tool_tip_length_z: float = 0.075      # ee_link から指先までの長さ
    piece_grasp_height_z: float = 0.006   # 盤面から駒を掴む高さ
    approach_clearance_z: float = 0.065   # 移動時の安全高度（駒の上空）

    # --- 駒台（持ち駒置き場）の座標 [m] ---
    komadai_origin_x: float = 0.18
    komadai_origin_y: float = -0.22
    komadai_z: float = 0.02
    komadai_slot_step: float = 0.035

    # 運用オプション
    pause_on_promotion_sec: float = 2.0
    publish_board_collision: bool = True


def rpy_deg_to_quat_xyzw(
    roll_deg: float, pitch_deg: float, yaw_deg: float
) -> Tuple[float, float, float, float]:
    """外部ライブラリなしで RPY(度) を Quaternion (x, y, z, w) に変換"""
    r = math.radians(roll_deg) * 0.5
    p = math.radians(pitch_deg) * 0.5
    y = math.radians(yaw_deg) * 0.5
    cr, sr = math.cos(r), math.sin(r)
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)
    qx = sr * cp * cy - cr * sp * sy
    qy = cr * sp * cy + sr * cp * sy
    qz = cr * cp * sy - sr * sp * cy
    qw = cr * cp * cy + sr * sp * sy
    return (qx, qy, qz, qw)


class BoardCoordinateMapper:
    """将棋の盤面座標 (筋 1..9, 段 1..9) および駒台を 3D座標 (x, y, z) へ変換"""

    PIECE_SLOTS = {"P": 0, "L": 1, "N": 2, "S": 3, "G": 4, "B": 5, "R": 6}

    def __init__(self, cfg: ShogiRobotConfig):
        self.cfg = cfg

    def square_to_xy(self, file_num: int, rank_num: int) -> Tuple[float, float]:
        if not (1 <= file_num <= 9 and 1 <= rank_num <= 9):
            raise ValueError(f"不正なマス座標: ({file_num}, {rank_num})")

        if self.cfg.calib_91 and self.cfg.calib_11 and self.cfg.calib_99:
            x91, y91 = self.cfg.calib_91
            x11, y11 = self.cfg.calib_11
            x99, y99 = self.cfg.calib_99
            ux, uy = (x11 - x91) / 8.0, (y11 - y91) / 8.0
            vx, vy = (x99 - x91) / 8.0, (y99 - y91) / 8.0
            df = 9 - file_num
            dr = rank_num - 1
            return (x91 + df * ux + dr * vx, y91 + df * uy + dr * vy)

        # 先手基準: 9筋が+Y左、一段が+X奥
        lx = (5 - rank_num) * self.cfg.square_step_rank
        ly = (file_num - 5) * self.cfg.square_step_file
        if self.cfg.robot_side.lower() == "gote":
            lx, ly = -lx, -ly

        rad = math.radians(self.cfg.board_yaw_deg)
        wx = self.cfg.board_center_x + lx * math.cos(rad) - ly * math.sin(rad)
        wy = self.cfg.board_center_y + lx * math.sin(rad) + ly * math.cos(rad)
        return (wx, wy)

    def komadai_to_xyz(self, piece_code: str, stack_index: int = 0) -> Tuple[float, float, float]:
        slot = self.PIECE_SLOTS.get(piece_code.upper(), stack_index % 7)
        row, col = divmod(slot, 4)
        x = self.cfg.komadai_origin_x + row * self.cfg.komadai_slot_step
        y = self.cfg.komadai_origin_y - col * self.cfg.komadai_slot_step
        return (x, y, self.cfg.komadai_z)

    def ee_target_z(self, surface_z: float, z_offset: float) -> float:
        """指先を surface_z + z_offset に合わせるための ee_link の目標 Z 座標"""
        return surface_z + self.cfg.tool_tip_length_z + z_offset


if __name__ == "__main__":
    cfg = ShogiRobotConfig()
    mapper = BoardCoordinateMapper(cfg)
    print(f"=== 座標変換チェック (robot_side={cfg.robot_side}) ===")
    for name, sq in [("9一", (9, 1)), ("5五", (5, 5)), ("1九", (1, 9)), ("7六", (7, 6))]:
        x, y = mapper.square_to_xy(*sq)
        print(f"  {name} {sq} -> X={x:+.4f} m, Y={y:+.4f} m, GraspZ={mapper.ee_target_z(cfg.board_surface_z, cfg.piece_grasp_height_z):.4f} m")
