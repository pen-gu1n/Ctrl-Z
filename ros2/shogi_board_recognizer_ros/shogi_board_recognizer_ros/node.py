"""ROS 2 ノード board_recognizer

カメラ画像（sensor_msgs/Image）を受け取り、盤面を認識して
shogi/board_observation（syogi_interfaces/BoardObservation）に配信する。

  ros2 run shogi_board_recognizer_ros board_recognizer
  ros2 run shogi_board_recognizer_ros board_recognizer --ros-args -p rotate_180:=true -p publish_debug:=true
  ros2 run shogi_board_recognizer_ros board_recognizer --ros-args -p image_file:=/path/to/photo.jpg
"""
import os
import threading
import time

import cv2
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy
from sensor_msgs.msg import CompressedImage, Image
from syogi_interfaces.msg import BoardObservation

from .core.recognizer import BoardRecognizer, Observation, draw_debug, board_text


def default_model_path():
    try:
        from ament_index_python.packages import get_package_share_directory
        return os.path.join(get_package_share_directory('shogi_board_recognizer_ros'), 'models', 'model.pt')
    except Exception:
        return os.path.join(os.path.dirname(__file__), '..', 'models', 'model.pt')


# ---------- sensor_msgs/Image <-> numpy ----------
def imgmsg_to_bgr(msg):
    """sensor_msgs/Image を BGR の numpy 配列に。対応していない形式は ValueError"""
    enc = msg.encoding.lower()
    h, w, step = msg.height, msg.width, msg.step
    buf = np.frombuffer(msg.data, dtype=np.uint8)
    if buf.size < h * step:
        raise ValueError(f'画像データが足りません（{buf.size} < {h}x{step}）')
    rows = buf[:h * step].reshape(h, step)
    if enc in ('bgr8', 'rgb8'):
        img = rows[:, :w * 3].reshape(h, w, 3)
        return img.copy() if enc == 'bgr8' else cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    if enc in ('bgra8', 'rgba8'):
        img = rows[:, :w * 4].reshape(h, w, 4)
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR if enc == 'bgra8' else cv2.COLOR_RGBA2BGR)
    if enc in ('mono8', '8uc1'):
        return cv2.cvtColor(rows[:, :w].copy(), cv2.COLOR_GRAY2BGR)
    if enc in ('yuv422_yuy2', 'yuyv', 'yuv422'):
        # yuv422（ROS の UYVY）と yuv422_yuy2（YUYV）
        code = cv2.COLOR_YUV2BGR_YUY2 if enc != 'yuv422' else cv2.COLOR_YUV2BGR_UYVY
        return cv2.cvtColor(rows[:, :w * 2].reshape(h, w, 2), code)
    raise ValueError(f'未対応の画像形式です: {msg.encoding}（bgr8 / rgb8 などに設定してください）')


def bgr_to_imgmsg(img, header):
    m = Image()
    m.header = header
    m.height, m.width = img.shape[:2]
    m.encoding = 'bgr8'
    m.is_bigendian = 0
    m.step = img.shape[1] * 3
    m.data = np.ascontiguousarray(img).tobytes()
    return m


def load_image_file(path):
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if img is None:
        return None
    try:   # EXIF の回転を反映
        from PIL import Image as PILImage, ImageOps
        im = ImageOps.exif_transpose(PILImage.open(path)).convert('RGB')
        img = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    except Exception:
        pass
    return img


class BoardRecognizerNode(Node):
    def __init__(self):
        super().__init__('board_recognizer')
        self.declare_parameter('image_topic', '/image_raw')
        self.declare_parameter('rotate_180', False)
        self.declare_parameter('max_rate', 2.0)
        self.declare_parameter('model_path', '')
        self.declare_parameter('device', 'cuda')
        self.declare_parameter('publish_debug', False)
        self.declare_parameter('image_file', '')
        self.declare_parameter('frame_id', '')            # 空なら画像の frame_id をそのまま使う
        self.declare_parameter('print_board', False)      # 認識結果の盤面図をログに出す
        # 1080p の画像（約 6MB）は BEST_EFFORT ではほとんど届かないので、既定は RELIABLE（depth 1 なので最新の1枚だけ）
        self.declare_parameter('image_reliable', True)
        self.declare_parameter('debug_max_width', 960)    # 確認用画像をこの幅まで縮める（0 なら縮めない）

        model_path = self.get_parameter('model_path').value or default_model_path()
        device = self.get_parameter('device').value
        self.get_logger().info(f'モデルを読み込みます: {model_path}')
        self.rec = BoardRecognizer(model_path, device=device, logger=self.get_logger())
        self.get_logger().info(f'推論デバイス: {self.rec.device_name()}')

        self.pub = self.create_publisher(BoardObservation, 'shogi/board_observation', 10)
        self.debug_pub = self.create_publisher(Image, 'shogi/board_debug', 1)
        # rqt_image_view は BEST_EFFORT で購読するので、大きな生画像は届かないことがある。JPEG（約 100KB）も出しておく
        self.debug_jpeg_pub = self.create_publisher(CompressedImage, 'shogi/board_debug/compressed', 1)

        self.image_file = self.get_parameter('image_file').value
        self.done = False
        if self.image_file:
            self.get_logger().info(f'テスト用モード: {self.image_file} を1回認識して終了します')
            self._file_timer = self.create_timer(0.1, self._run_file_once)
            return

        # 画像は最新の1枚だけ保持（処理中に届いた古い画像は捨てる）
        rel = (ReliabilityPolicy.RELIABLE if self.get_parameter('image_reliable').value
               else ReliabilityPolicy.BEST_EFFORT)
        qos = QoSProfile(reliability=rel, history=HistoryPolicy.KEEP_LAST,
                         depth=1, durability=DurabilityPolicy.VOLATILE)
        topic = self.get_parameter('image_topic').value
        self.sub = self.create_subscription(Image, topic, self._on_image, qos)
        self._latest = None
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = False
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()
        self._n = 0
        self._last_pub = 0.0
        self._t_stat = time.monotonic()
        self.get_logger().info(f'{topic} を購読して認識します（最大 {self.get_parameter("max_rate").value} 回/秒）')

    # ---------- カメラ画像 ----------
    def _on_image(self, msg):
        with self._lock:
            self._latest = msg          # 前の未処理画像は上書きして捨てる
        self._event.set()

    def _loop(self):
        last_start = 0.0
        while not self._stop and rclpy.ok():
            if not self._event.wait(timeout=0.5):
                continue
            rate = max(float(self.get_parameter('max_rate').value), 1e-3)
            wait = last_start + 1.0 / rate - time.monotonic()
            if wait > 0:
                time.sleep(wait)        # 待っている間に届いた画像があれば、その最新の1枚を使う
            with self._lock:
                msg, self._latest = self._latest, None
                self._event.clear()
            if msg is None:
                continue
            last_start = time.monotonic()
            try:
                img = imgmsg_to_bgr(msg)
            except Exception as e:
                self._publish(Observation(False, message=f'画像が読めません: {e}'), msg.header)
                continue
            self._process(img, msg.header, pace=True)

    # ---------- 写真ファイル（テスト用） ----------
    def _run_file_once(self):
        self._file_timer.cancel()
        img = load_image_file(self.image_file) if os.path.exists(self.image_file) else None
        from std_msgs.msg import Header
        h = Header()
        h.stamp = self.get_clock().now().to_msg()
        h.frame_id = os.path.basename(self.image_file)
        # 受信側が見つかるまで少し待つ（ros2 topic echo などで取りこぼさないため）
        t_end = time.monotonic() + 3.0
        while self.pub.get_subscription_count() == 0 and time.monotonic() < t_end:
            time.sleep(0.05)
        obs = self._process(img, h, force_print=True)
        time.sleep(0.5)
        self.done = True

    # ---------- 共通 ----------
    def _process(self, img, header, force_print=False, pace=False):
        rotate = bool(self.get_parameter('rotate_180').value)
        try:
            obs = self.rec.recognize(img, rotate_180=rotate)
        except Exception as e:   # 想定外のエラーでもノードは止めない
            self.get_logger().error(f'認識中にエラー: {e}')
            obs = Observation(False, message=f'認識中にエラー: {e}')
        if pace:
            # 処理時間のばらつきで配信の間隔が 1/max_rate より短くならないようにする
            period = 1.0 / max(float(self.get_parameter('max_rate').value), 1e-3)
            wait = self._last_pub + period - time.monotonic()
            if 0 < wait < period:
                time.sleep(wait)
            self._last_pub = time.monotonic()
        self._publish(obs, header)
        if self.get_parameter('publish_debug').value:
            dbg = draw_debug(obs)
            mw = int(self.get_parameter('debug_max_width').value)
            if mw > 0 and dbg.shape[1] > mw:
                dbg = cv2.resize(dbg, (mw, round(dbg.shape[0] * mw / dbg.shape[1])), interpolation=cv2.INTER_AREA)
            self.debug_pub.publish(bgr_to_imgmsg(dbg, header))
            ok, jpg = cv2.imencode('.jpg', dbg, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                cm = CompressedImage()
                cm.header = header
                cm.format = 'bgr8; jpeg compressed bgr8'
                cm.data = jpg.tobytes()
                self.debug_jpeg_pub.publish(cm)
        if force_print or self.get_parameter('print_board').value:
            if obs.valid:
                self.get_logger().info(f'認識結果（{obs.elapsed * 1000:.0f} ms）\n{board_text(obs.squares)}\nSFEN: {obs.board_sfen}')
            else:
                self.get_logger().warning(f'認識できません: {obs.message}')
        self._stats(obs)
        return obs

    def _publish(self, obs, header):
        m = BoardObservation()
        m.header = header
        fid = self.get_parameter('frame_id').value
        if fid:
            m.header.frame_id = fid
        m.valid = bool(obs.valid)
        m.board_sfen = obs.board_sfen if obs.valid else ''
        m.confidence = [float(c) for c in obs.confidence] if obs.valid else [0.0] * 81
        m.message = obs.message
        self.pub.publish(m)

    def _stats(self, obs):
        if self.image_file:
            return
        self._n += 1
        now = time.monotonic()
        if now - self._t_stat >= 10.0:
            self.get_logger().info(f'{self._n / (now - self._t_stat):.2f} 回/秒で配信中（直近 {obs.elapsed * 1000:.0f} ms/枚）')
            self._n, self._t_stat = 0, now

    def destroy_node(self):
        self._stop = True
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = BoardRecognizerNode()
    try:
        while rclpy.ok() and not node.done:
            rclpy.spin_once(node, timeout_sec=0.1)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
