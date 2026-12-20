"""RealSense（D435 / D435i）のカラー画像だけを pyrealsense2 で読み、sensor_msgs/Image（rgb8）で配信する。

realsense2_camera 4.59.2 は ROS 2 Lyrical では起動時に
  Error starting device: depth_module.enable_auto_exposure
で止まり、画像が出ない（bool のパラメータに整数の範囲を付けようとして rclcpp に拒否される）。
そのため d435.launch.py は既定でこのノードを使う。トピック名とエンコーディングは realsense2_camera と同じ。

  ros2 run shogi_board_recognizer_ros rs_color_publisher --ros-args -p profile:=1280x720x15
"""
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from sensor_msgs.msg import Image

# 指定した大きさが使えないときに順に試すもの（USB 2 では 1920x1080 は 8fps まで）
FALLBACKS = [(1920, 1080, 15), (1280, 720, 15), (1920, 1080, 8), (1280, 720, 6), (640, 480, 30)]


def parse_profile(text):
    w, h, f = (int(v) for v in text.lower().split('x'))
    return w, h, f


class RsColorPublisher(Node):
    def __init__(self):
        super().__init__('rs_color_publisher')
        self.declare_parameter('topic', '/camera/camera/color/image_raw')
        self.declare_parameter('frame_id', 'camera_color_optical_frame')
        self.declare_parameter('profile', '1920x1080x15')
        self.declare_parameter('serial_no', '')

        import pyrealsense2 as rs  # ここで読み込み、無ければ分かりやすく落とす
        self.rs = rs
        ctx = rs.context()
        devs = list(ctx.query_devices())
        if not devs:
            raise RuntimeError('RealSense が見つかりません。USB の接続を確かめてください')
        serial = self.get_parameter('serial_no').value
        dev = next((d for d in devs if not serial or d.get_info(rs.camera_info.serial_number) == serial), None)
        if dev is None:
            raise RuntimeError(f'シリアル番号 {serial} の RealSense が見つかりません')
        name = dev.get_info(rs.camera_info.name)
        sn = dev.get_info(rs.camera_info.serial_number)
        usb = dev.get_info(rs.camera_info.usb_type_descriptor) if dev.supports(rs.camera_info.usb_type_descriptor) else '?'
        self.get_logger().info(f'{name}（シリアル {sn}、USB {usb}）を使います')
        if usb.startswith('2'):
            self.get_logger().warning('USB 2 でつながっています。1920x1080 は 8fps までになります。'
                                   'USB 3 のポートに直接（ハブを通さず）USB 3 のケーブルでつなぐのがおすすめです')

        avail = set()
        for s in dev.query_sensors():
            for p in s.get_stream_profiles():
                if p.stream_type() == rs.stream.color and p.format() == rs.format.rgb8:
                    v = p.as_video_stream_profile()
                    avail.add((v.width(), v.height(), p.fps()))
        want = parse_profile(self.get_parameter('profile').value)
        choice = want if want in avail else next((c for c in FALLBACKS if c in avail), None)
        if choice is None:
            raise RuntimeError(f'使えるカラーの設定がありません: {sorted(avail)}')
        if choice != want:
            self.get_logger().warning('%dx%dx%d は使えないので %dx%dx%d にします（使えるもの: %s）'
                                   % (*want, *choice, sorted(avail)))

        self.pipe = rs.pipeline(ctx)
        cfg = rs.config()
        cfg.enable_device(sn)
        cfg.enable_stream(rs.stream.color, choice[0], choice[1], rs.format.rgb8, choice[2])
        self.pipe.start(cfg)
        self.get_logger().info('カラー %dx%d %dfps を %s に配信します'
                               % (*choice, self.get_parameter('topic').value))

        qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=1)
        self.pub = self.create_publisher(Image, self.get_parameter('topic').value, qos)
        self.frame_id = self.get_parameter('frame_id').value

    def spin_frames(self):
        n, t0 = 0, time.monotonic()
        while rclpy.ok():
            try:
                frames = self.pipe.wait_for_frames(5000)
            except RuntimeError as e:
                self.get_logger().warning(f'画像が届きません: {e}')
                continue
            f = frames.get_color_frame()
            if not f:
                continue
            msg = Image()
            msg.header.stamp = self.get_clock().now().to_msg()
            msg.header.frame_id = self.frame_id
            msg.height = f.get_height()
            msg.width = f.get_width()
            msg.encoding = 'rgb8'
            msg.is_bigendian = 0
            msg.step = f.get_stride_in_bytes()
            msg.data = bytes(f.get_data())
            self.pub.publish(msg)
            n += 1
            if time.monotonic() - t0 >= 30.0:
                self.get_logger().info(f'{n / (time.monotonic() - t0):.1f} fps で配信中')
                n, t0 = 0, time.monotonic()
            rclpy.spin_once(self, timeout_sec=0)

    def close(self):
        try:
            self.pipe.stop()
        except Exception:
            pass


def main():
    rclpy.init()
    node = None
    try:
        node = RsColorPublisher()
        node.spin_frames()
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.close()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
