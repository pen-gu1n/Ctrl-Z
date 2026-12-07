#!/usr/bin/env python3
import argparse
import errno
import fcntl
import os
import pty
import re
import select
import signal
import subprocess
import sys
import termios
import threading
import tty

import rclpy
from rclpy.node import Node
from syogi_interfaces.msg import ToArm

# 画面の文字からエスケープシーケンス（色付け記号）を取り除くルール
ANSI_ESCAPE_RE = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

# 全角数字・漢数字を半角の 1〜9 に直す辞書
ZEN_TO_INT = {'１': 1, '２': 2, '３': 3, '４': 4, '５': 5, '６': 6, '７': 7, '８': 8, '９': 9}
KAN_TO_INT = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}

# shogi_cli.py の出力（例: "△３四歩(33)", "△２二角成(88)", "△同 歩(23)"）を分解するルール
MOVE_LINE_RE = re.compile(
    r'([▲△])\s*'
    r'(同|[１-９][一二三四五六七八九])\s*'
    r'(成香|成桂|成銀|[歩香桂銀金角飛玉と杏圭全馬龍])\s*'
    r'(不成|成|打)?'
    r'(?:\(([1-9])([1-9])\))?'
)


class ShogiAiBridge(Node):
    def __init__(self, ai_mark: str):
        super().__init__('shogi_ai_bridge')
        self.ai_mark = ai_mark        # AI側のマーク（通常は '△'）
        self.last_place = None        # 直前の移動先 (x, y) を記憶（「同歩」対策）
        self.ai_sent_locked = False   # 二重送信を防ぐロック（Trueの間は送信しない）

        # 相手のアームへ送るパブリッシャー
        self.arm_pub = self.create_publisher(ToArm, 'to_arm', 10)

    def process_output_line(self, line: str):
        match = MOVE_LINE_RE.search(line)
        if not match:
            return

        mark, dest_str, _piece, suffix, pick_x_s, pick_y_s = match.groups()

        # 1. 移動先 (place_x, place_y) を特定する
        if dest_str == '同':
            if self.last_place is None:
                return
            place_x, place_y = self.last_place
        else:
            place_x = ZEN_TO_INT[dest_str[0]]
            place_y = KAN_TO_INT[dest_str[1]]
            self.last_place = (place_x, place_y)

        # 2. 人間側の手が出たら、ロックを解除して次のAIの手を待てるようにする
        if mark != self.ai_mark:
            self.ai_sent_locked = False
            return

        # 3. すでにこのターンでAIの手を送信済みなら、2回目以降の表示は無視する
        if self.ai_sent_locked:
            return

        # 4. 持ち駒を打つ手（移動元がない）は現在スキップ
        if suffix == '打' or pick_x_s is None or pick_y_s is None:
            return

        pick_x = int(pick_x_s)
        pick_y = int(pick_y_s)
        naruka = 1 if suffix == '成' else 0

        # 5. ToArm メッセージを作って 'to_arm' へ1回だけ送信！
        msg = ToArm()
        msg.naruka = naruka
        msg.pick_x = pick_x
        msg.pick_y = pick_y
        msg.place_x = place_x
        msg.place_y = place_y
        self.arm_pub.publish(msg)

        # 送信完了したのでロックする（次に人間が指すまで二度と送らない）
        self.ai_sent_locked = True


def _sync_winsize(src_fd: int, dst_fd: int):
    try:
        winsize = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b'\x00' * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


def run_cli_with_bridge(node: ShogiAiBridge, cli_path: str, extra_args: list):
    abs_path = os.path.abspath(os.path.expanduser(cli_path))
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"shogi_cli.py が見つかりません: {abs_path}")

    master_fd, slave_fd = pty.openpty()
    stdin_fd = sys.stdin.fileno()
    is_tty = os.isatty(stdin_fd)
    if is_tty:
        _sync_winsize(stdin_fd, slave_fd)

    # 無改造の shogi_cli.py をサブプロセスとして起動
    proc = subprocess.Popen(
        [sys.executable, abs_path] + extra_args,
        cwd=os.path.dirname(abs_path),
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    def _on_winch(_sig, _frame):
        if is_tty:
            _sync_winsize(stdin_fd, master_fd)

    prev_winch = signal.signal(signal.SIGWINCH, _on_winch)
    old_tty = termios.tcgetattr(stdin_fd) if is_tty else None
    out_buf = ''

    try:
        if is_tty and old_tty is not None:
            tty.setraw(stdin_fd)

        while proc.poll() is None and rclpy.ok():
            rlist, _, _ = select.select([stdin_fd, master_fd], [], [], 0.05)

            # キーボード入力を shogi_cli.py へそのまま渡す
            if stdin_fd in rlist:
                data = os.read(stdin_fd, 1024)
                if not data:
                    break
                os.write(master_fd, data)

            # shogi_cli.py の画面出力を自分の画面に出しつつ1行ずつ解析
            if master_fd in rlist:
                try:
                    out_bytes = os.read(master_fd, 4096)
                except OSError as e:
                    if e.errno == errno.EIO:
                        break
                    raise
                if not out_bytes:
                    break

                os.write(sys.stdout.fileno(), out_bytes)
                sys.stdout.flush()

                out_buf += out_bytes.decode('utf-8', errors='ignore')
                while '\n' in out_buf:
                    raw_line, out_buf = out_buf.split('\n', 1)
                    clean_line = ANSI_ESCAPE_RE.sub('', raw_line).strip()
                    if clean_line:
                        node.process_output_line(clean_line)
    finally:
        signal.signal(signal.SIGWINCH, prev_winch)
        if is_tty and old_tty is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_tty)
        os.close(master_fd)
        if proc.poll() is None:
            proc.terminate()


def main(args=None):
    parser = argparse.ArgumentParser(description='無改造 shogi_cli.py と ROS 2 を繋ぐブリッジ')
    parser.add_argument(
        '--cli-script',
        type=str,
        default=os.path.expanduser('~/shogi_cli.py'),
        help='shogi_cli.py の場所',
    )
    parser.add_argument(
        '--side',
        choices=['sente', 'gote'],
        default='sente',
        help='人間の手番: sente(人間が先手▲・AIが後手△) / gote(人間が後手△・AIが先手▲)',
    )
    parser.add_argument(
        '--level',
        type=int,
        default=2,
        help='AIの強さ (1〜4)',
    )
    parsed, _ = parser.parse_known_args()

    ai_mark = '△' if parsed.side == 'sente' else '▲'
    extra_args = ['--side', parsed.side, '--level', str(parsed.level)]

    rclpy.init(args=args)
    node = ShogiAiBridge(ai_mark=ai_mark)
    spin_thread = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spin_thread.start()

    try:
        run_cli_with_bridge(node, parsed.cli_script, extra_args)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
