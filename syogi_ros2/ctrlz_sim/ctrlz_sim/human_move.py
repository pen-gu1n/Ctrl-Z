"""シミュレーションで、人間の代わりに盤の駒を動かす（play --vision で読み取らせるとき）。

  ros2 run ctrlz_sim human_move 7g7f
  ros2 run ctrlz_sim human_move 76歩
"""
import sys
import time

import rclpy
from rclpy.utilities import remove_ros_args
from std_msgs.msg import String


def main():
    rclpy.init(args=sys.argv)
    args = remove_ros_args(sys.argv)[1:]
    if not args:
        print("使い方: ros2 run ctrlz_sim human_move 7g7f（または 76歩 など）")
        return
    node = rclpy.create_node("ctrlz_human_move")
    pub = node.create_publisher(String, "/ctrlz/human_move", 10)
    t0 = time.time()
    while pub.get_subscription_count() == 0 and time.time() - t0 < 3.0:
        time.sleep(0.05)
    if pub.get_subscription_count() == 0:
        print("ctrlz_piece_sim が見つかりません（シミュレーションを起動していますか？）")
    pub.publish(String(data=" ".join(args)))
    time.sleep(0.3)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
