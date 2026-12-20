"""磁石リフト（KRS-3304、ICS）を ROS 2 から動かすノード。

  ros2 run magnet_lift magnet_lift_node
  ros2 launch magnet_lift magnet_lift.launch.py

購読
  mag                       std_msgs/Bool     True = くっつける（0 mm へ下げる）、False = 離す（lift_mm へ上げる）
                                              syogi_con_node が配信する
  magnet_lift/target_mm     std_msgs/Float64  目標の高さ [mm]（0〜stroke_max_mm）
配信
  magnet_lift/position_mm   std_msgs/Float64  今の高さ [mm]（publish_rate で）
  magnet_lift/busy          std_msgs/Bool     動かしている間 True
サービス（std_srvs/Trigger）
  magnet_lift/lift   lift_mm へ上げる / magnet_lift/lower  0 mm へ下げる / magnet_lift/free  脱力

指令が続けて来たときは、動いている途中のものは最後まで動かし、そのあとは最新の指令だけを実行する。
通信エラーではノードを落とさず、ログを出してポートを開き直す。
"""
import threading
import time
from pathlib import Path

import rclpy
from rclpy.node import Node
from std_msgs.msg import Bool, Float64
from std_srvs.srv import Trigger

from . import ics_lift as L


class LiftController:
    """ROS に依存しない部分（テストしやすいように分けている）"""

    def __init__(self, cfg, open_ics):
        self.cfg = cfg
        self._open_ics = open_ics      # () -> ICS
        self.ics = None
        self.lock = threading.Lock()   # シリアルポートは1つなので、読み書きはこのロックの中で
        self.prepared = False

    def _ensure(self):
        if self.ics is None:
            self.ics = self._open_ics()
            self.prepared = False
        if not self.prepared:
            L.prepare(self.ics, self.cfg)   # 電源を入れ直すとスピード・電流制限が戻るので毎回設定
            self.prepared = True

    def _drop(self):
        try:
            if self.ics is not None:
                self.ics.close()
        except Exception:
            pass
        self.ics = None

    def move_mm(self, mm):
        tgt = self.cfg.mm_to_pos(mm)            # 範囲外なら ValueError
        with self.lock:
            try:
                self._ensure()
                L.move_smooth(self.ics, self.cfg.servo_id, tgt)
                time.sleep(0.2)
                return self.cfg.pos_to_mm(self.ics.read_pos(self.cfg.servo_id))
            except Exception:
                self._drop()
                raise

    def read_mm(self):
        with self.lock:
            try:
                if self.ics is None:
                    self.ics = self._open_ics()
                return self.cfg.pos_to_mm(self.ics.read_pos(self.cfg.servo_id))
            except Exception:
                self._drop()
                raise

    def free(self):
        with self.lock:
            try:
                if self.ics is None:
                    self.ics = self._open_ics()
                self.ics.free(self.cfg.servo_id)
                self.prepared = False
            except Exception:
                self._drop()
                raise

    def close(self):
        with self.lock:
            self._drop()


def find_port():
    from serial.tools import list_ports
    found = [p.device for p in list_ports.comports() if p.vid == 0x165C]
    if not found:
        raise RuntimeError("近藤のアダプター (VID 165C) が見つかりません。ftdi_sio の設定と USB の接続を確かめてください")
    return found[0]


class MagnetLiftNode(Node):
    def __init__(self):
        super().__init__('magnet_lift')
        self.declare_parameter('port', '')            # 空なら近藤のアダプターを自動で探す
        self.declare_parameter('baud', 115200)
        self.declare_parameter('config_path', '')     # 空なら default_config_path()
        self.declare_parameter('lift_mm', -1.0)       # 負なら設定ファイルの lift_mm
        self.declare_parameter('publish_rate', 5.0)
        self.declare_parameter('mag_topic', 'mag')

        cp = self.get_parameter('config_path').value
        cfg_path = Path(cp) if cp else L.default_config_path()
        self.cfg = L.LiftConfig.load(cfg_path)
        lm = float(self.get_parameter('lift_mm').value)
        if lm >= 0:
            self.cfg.lift_mm = lm
        self.cfg.mm_to_pos(self.cfg.lift_mm)          # 範囲外ならここで止める
        port = self.get_parameter('port').value or find_port()
        baud = int(self.get_parameter('baud').value)
        self.get_logger().info(f'設定: {cfg_path}（0 mm = pos {self.cfg.pos_down}、上げる高さ {self.cfg.lift_mm} mm）'
                               f'、ポート {port}')
        self.ctl = LiftController(self.cfg, lambda: L.ICS(port, baud))

        self._target = None                           # 次に動かす高さ（最新の1つだけ）
        self._cv = threading.Condition()
        self._stop = False
        self._busy = False

        self.pos_pub = self.create_publisher(Float64, 'magnet_lift/position_mm', 10)
        self.busy_pub = self.create_publisher(Bool, 'magnet_lift/busy', 10)
        self.create_subscription(Bool, self.get_parameter('mag_topic').value, self._on_mag, 10)
        self.create_subscription(Float64, 'magnet_lift/target_mm', self._on_target, 10)
        self.create_service(Trigger, 'magnet_lift/lift', lambda rq, rs: self._srv(rs, self.cfg.lift_mm))
        self.create_service(Trigger, 'magnet_lift/lower', lambda rq, rs: self._srv(rs, 0.0))
        self.create_service(Trigger, 'magnet_lift/free', self._srv_free)
        rate = float(self.get_parameter('publish_rate').value)
        if rate > 0:
            self.create_timer(1.0 / rate, self._publish_pos)
        self._err_t = 0.0

        try:
            self.get_logger().info(f'今の高さ: {self.ctl.read_mm():.2f} mm')
        except Exception as e:
            self.get_logger().error(f'サーボと通信できません: {e}（電源・配線・ICSモードを確かめてください。続けて待ちます）')

        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    # ---------- 指令 ----------
    def _request(self, mm, why):
        try:
            self.cfg.mm_to_pos(mm)
        except ValueError as e:
            self.get_logger().error(f'{why}: {e}')
            return False
        with self._cv:
            self._target = (mm, why)
            self._cv.notify()
        return True

    def _on_mag(self, msg):
        if msg.data:
            self._request(0.0, 'mag=True（くっつける・下げる）')
        else:
            self._request(self.cfg.lift_mm, 'mag=False（離す・上げる）')

    def _on_target(self, msg):
        self._request(float(msg.data), f'target_mm={msg.data}')

    def _srv(self, res, mm):
        res.success = self._request(mm, f'サービス（{mm} mm）')
        res.message = f'{mm} mm へ動かします' if res.success else '範囲外です'
        return res

    def _srv_free(self, req, res):
        with self._cv:
            self._target = None
        try:
            self.ctl.free()
            res.success, res.message = True, '脱力しました'
        except Exception as e:
            res.success, res.message = False, f'通信エラー: {e}'
        self.get_logger().info(res.message)
        return res

    # ---------- 動かす（別スレッド） ----------
    def _loop(self):
        while True:
            with self._cv:
                while self._target is None and not self._stop:
                    self._cv.wait(0.5)
                if self._stop:
                    return
                mm, why = self._target
                self._target = None
            self._set_busy(True)
            try:
                now = self.ctl.move_mm(mm)
                self.get_logger().info(f'{why} → {mm:.2f} mm（今 {now:.2f} mm）')
            except Exception as e:
                self.get_logger().error(f'{why} を実行できません: {e}')
            self._set_busy(False)

    def _set_busy(self, b):
        self._busy = b
        self.busy_pub.publish(Bool(data=b))

    def _publish_pos(self):
        if self._busy:
            return                      # 動かしている間はポートを使っているので読まない
        try:
            self.pos_pub.publish(Float64(data=float(self.ctl.read_mm())))
        except Exception as e:
            if time.monotonic() - self._err_t > 10.0:   # 同じエラーを出し続けない
                self.get_logger().warning(f'高さを読めません: {e}')
                self._err_t = time.monotonic()

    def destroy_node(self):
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._worker.join(timeout=5.0)
        self.ctl.close()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = MagnetLiftNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
