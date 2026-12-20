"""盤・駒台・駒の位置（ROSに依存しない）。

座標はロボットの base_link（＝シミュレーションの world）基準 [m]。
  +X: ロボットの正面（盤の奥）, +Y: ロボットの左, +Z: 上。机の上面が z=0。

盤の向き（robot_side）
  "gote": ロボットが後手側に座る。ロボットに近い段が一段目、ロボットの左が１筋
  "sente": ロボットが先手側に座る。ロボットに近い段が九段目、ロボットの右が１筋

駒の向き（yaw）: 駒の先（とがった方）が向く向き。ロボットの駒は +X（0）、相手の駒は -X（π）。
駒台: ロボットの駒台はロボットの右（-Y 側）、相手の駒台はロボットの左（+Y 側）。
"""
import math

# 盤（Ctrl-Z の syougiban.stl）
FILE_PITCH = 0.0352     # 筋の間隔（横）
RANK_PITCH = 0.0386     # 段の間隔（縦）
BOARD_SIZE = (0.3635, 0.3325)   # (段の方向, 筋の方向)
BOARD_T = 0.002         # 盤の厚さ（上面の高さ）
PIECE_T = 0.0053        # 駒の厚さ

# 駒台
KOMADAI_SIZE = (0.30, 0.13)     # (X, Y)
KOMADAI_T = 0.002
KOMADAI_GAP = 0.03              # 盤の端から駒台の端まで
SLOT_PITCH_X = 0.038            # 駒の種類ごとの列の間隔
SLOT_PITCH_Y = 0.030            # 同じ種類を並べる間隔
SLOT_COLUMNS = 4                # 駒台に1種類あたり並べられる数（超えたら外側にはみ出して置く）
KOMADAI_OFFSET_X = -0.03        # 駒台の中心を盤の中心よりロボット寄りにずらす量（奥の隅にアームが届くように）

# 駒台に並べる順（打ち駒の番号 1〜7 と同じ）
HAND_KINDS = "PLNSGBR"


class Layout:
    def __init__(self, robot_side="gote", board_x=0.235, board_y=0.0):
        if robot_side not in ("sente", "gote"):
            raise ValueError("robot_side は sente か gote: %r" % robot_side)
        self.robot_side = robot_side
        self.robot_color = 1 if robot_side == "sente" else -1   # core.Board の手番の表し方
        self.board_x = board_x
        self.board_y = board_y

    # ---- 盤 ----
    def square(self, file_, rank):
        """筋・段（1〜9）→ マスの中心 (x, y)"""
        if not (1 <= file_ <= 9 and 1 <= rank <= 9):
            raise ValueError("マスは1〜9: (%r, %r)" % (file_, rank))
        if self.robot_side == "gote":
            return (self.board_x + (rank - 5) * RANK_PITCH, self.board_y + (5 - file_) * FILE_PITCH)
        return (self.board_x + (5 - rank) * RANK_PITCH, self.board_y + (file_ - 5) * FILE_PITCH)

    def nearest_square(self, x, y, tol=0.012):
        """(x, y) に一番近いマス。盤の外、またはマスの中心から tol より離れていれば None"""
        if self.robot_side == "gote":
            rank = 5 + (x - self.board_x) / RANK_PITCH
            file_ = 5 - (y - self.board_y) / FILE_PITCH
        else:
            rank = 5 - (x - self.board_x) / RANK_PITCH
            file_ = 5 + (y - self.board_y) / FILE_PITCH
        f, r = round(file_), round(rank)
        if not (1 <= f <= 9 and 1 <= r <= 9):
            return None
        cx, cy = self.square(f, r)
        if math.hypot(cx - x, cy - y) > tol:
            return None
        return f, r

    def yaw(self, robots):
        """駒の向き。robots=True ならロボットの駒"""
        return 0.0 if robots else math.pi

    # ---- 駒台 ----
    def komadai_center(self, robots):
        side = -1 if robots else 1
        y = self.board_y + side * (BOARD_SIZE[1] / 2 + KOMADAI_GAP + KOMADAI_SIZE[1] / 2)
        return (self.board_x + KOMADAI_OFFSET_X, y)

    def slot(self, robots, kind, index):
        """駒台の置き場所。kind は "P" など、index はその種類の何枚目か（0から）"""
        row = HAND_KINDS.index(kind)
        cx, cy = self.komadai_center(robots)
        side = -1 if robots else 1
        # 自分から見て手前に歩、奥に飛車。ロボットの駒台では盤に近い側から外へ並べる
        x = cx + (row - 3) * SLOT_PITCH_X * (1 if robots else -1)
        y0 = cy - side * (KOMADAI_SIZE[1] / 2 - 0.02)
        return (x, y0 + side * index * SLOT_PITCH_Y)

    def on_komadai(self, x, y):
        for robots in (True, False):
            cx, cy = self.komadai_center(robots)
            if abs(x - cx) <= KOMADAI_SIZE[0] / 2 + 0.02 and abs(y - cy) <= KOMADAI_SIZE[1] / 2 + 0.02:
                return True
        return False

    def surface_z(self, x, y):
        """(x, y) にある台（盤・駒台）の上面の高さ。何もなければ机（0）"""
        if abs(x - self.board_x) <= BOARD_SIZE[0] / 2 and abs(y - self.board_y) <= BOARD_SIZE[1] / 2:
            return BOARD_T
        for robots in (True, False):
            cx, cy = self.komadai_center(robots)
            if abs(x - cx) <= KOMADAI_SIZE[0] / 2 and abs(y - cy) <= KOMADAI_SIZE[1] / 2:
                return KOMADAI_T
        return 0.0


def quat_from_rpy(roll, pitch, yaw):
    """RPY（固定軸 X→Y→Z の順に回す）→ クォータニオン (x, y, z, w)"""
    cr, sr = math.cos(roll / 2), math.sin(roll / 2)
    cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
    cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
    return (sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy)


def yaw_from_quat(x, y, z, w):
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
