import rclpy
from rclpy.node import Node
from syogi_interfaces.msg import ToArm


class ToArmPublisher(Node):
    def __init__(self):
        # 1. このプログラム(ノード)に名前をつける
        super().__init__('to_arm_publisher')

        # 2. パブリッシャー(送信機)を作る
        #    型: ToArm / トピック名: 'to_arm' / 履歴数: 10
        self.publisher_ = self.create_publisher(ToArm, 'to_arm', 10)
        self.get_logger().info("準備完了！トピック 'to_arm' へ送信できます。")

    def send_move(self, pick_x, pick_y, place_x, place_y, naruka):
        # 3. 入力ミスを防ぐチェック（1〜9と0/1の範囲確認）
        if not all(1 <= v <= 9 for v in (pick_x, pick_y, place_x, place_y)):
            self.get_logger().error('エラー: 位置はすべて 1〜9 の数字にしてください。')
            return
        if naruka not in (0, 1):
            self.get_logger().error('エラー: naruka は 0 か 1 にしてください。')
            return

        # 4. 送るデータ(封筒)を作って中身を詰める
        msg = ToArm()
        msg.naruka = naruka
        msg.pick_x = pick_x
        msg.pick_y = pick_y
        msg.place_x = place_x
        msg.place_y = place_y

        # 5. 実際に送信(パブリッシュ)する
        self.publisher_.publish(msg)
        self.get_logger().info(
            f"送信しました -> 持つ:({msg.pick_x}, {msg.pick_y}) "
            f"置く:({msg.place_x}, {msg.place_y}) 成る:{msg.naruka}"
        )


def main(args=None):
    rclpy.init(args=args)          # ROS 2 の通信機能をオンにする
    node = ToArmPublisher()        # 上で作った送信機を起動する

    print('--------------------------------------------------')
    print('入力方法: 持つx 持つy 置くx 置くy 成るか(0か1)')
    print('入力例  : 7 7 7 6 0   （※終了するときは q を入力）')
    print('--------------------------------------------------')

    try:
        while rclpy.ok():
            text = input('指示を入力 > ').strip()
            if text.lower() in ('q', 'quit', 'exit'):
                break
            if not text:
                continue

            parts = text.split()
            if len(parts) != 5:
                print('5つの数字をスペースで区切って入力してください（例: 7 7 7 6 0）')
                continue

            try:
                pick_x, pick_y, place_x, place_y, naruka = map(int, parts)
            except ValueError:
                print('文字ではなく、半角の数字で入力してください。')
                continue

            node.send_move(pick_x, pick_y, place_x, place_y, naruka)
            rclpy.spin_once(node, timeout_sec=0.1)

    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        node.destroy_node()        # ノードを片付ける
        rclpy.shutdown()           # ROS 2 の通信機能をオフにする


if __name__ == '__main__':
    main()
