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

ANSI_ESCAPE_RE = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

ZEN_TO_INT = {'１': 1, '２': 2, '３': 3, '４': 4, '５': 5, '６': 6, '７': 7, '８': 8, '９': 9}
KAN_TO_INT = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}

# 駒名 -> 1~7の番号対応（成駒を取ったときも元の駒種1~7を返す）
PIECE_TO_ID = {
    '歩': 1, 'と': 1,
    '香': 2, '成香': 2, '杏': 2,
    '桂': 3, '成桂': 3, '圭': 3,
    '銀': 4, '成銀': 4, '全': 4,
    '金': 5,
    '角': 6, '馬': 6,
    '飛': 7, '龍': 7,
    '玉': 8, '王': 8,
}

MOVE_LINE_RE = re.compile(
    r'([▲△])\s*'
    r'(同|[１-９][一二三四五六七八九])\s*'
    r'(成香|成桂|成銀|[歩香桂銀金角飛玉と杏圭全馬龍])\s*'
    r'(不成|成|打)?'
    r'(?:\(([1-9])([1-9])\))?'
)


def create_initial_board() -> dict:
    """将棋の初期盤面 {(x, y): 駒番号1~8} を作成する"""
    board = {}
    # 1段目(後手) と 9段目(先手)
    back_row = [(9, 2), (8, 3), (7, 4), (6, 5), (5, 8), (4, 5), (3, 4), (2, 3), (1, 2)]
    for x, pid in back_row:
        board[(x, 1)] = pid
        board[(x, 9)] = pid
    # 2段目(後手) と 8段目(先手)
    board[(8, 2)] = 7  # 飛
    board[(2, 2)] = 6  # 角
    board[(8, 8)] = 6  # 角
    board[(2, 8)] = 7  # 飛
    # 3段目(後手) と 7段目(先手) の歩
    for x in range(1, 10):
        board[(x, 3)] = 1
        board[(x, 7)] = 1
    return board


class ShogiAiBridge(Node):
    def __init__(self, ai_mark: str):
        super().__init__('shogi_ai_bridge')
        self.ai_mark = ai_mark
        self.last_place = None
        self.last_move_sig = None  # 同じ指し手が画面に2回出たときの二重処理防止
        self.board = create_initial_board()

        self.arm_pub = self.create_publisher(ToArm, 'to_arm', 10)

    def process_output_line(self, line: str):
        match = MOVE_LINE_RE.search(line)
        if not match:
            return

        mark, dest_str, piece_name, suffix, pick_x_s, pick_y_s = match.groups()

        # 1. 移動先 (place_x, place_y) を特定
        if dest_str == '同':
            if self.last_place is None:
                return
            place_x, place_y = self.last_place
        else:
            place_x = ZEN_TO_INT[dest_str[0]]
            place_y = KAN_TO_INT[dest_str[1]]

        # 画面に同じ行が2回出力された場合は無視する
        move_sig = (mark, place_x, place_y, piece_name, suffix, pick_x_s, pick_y_s)
        if move_sig == self.last_move_sig:
            return
        self.last_move_sig = move_sig
        self.last_place = (place_x, place_y)

        piece_id = PIECE_TO_ID.get(piece_name, 0)
        is_drop = (suffix == '打')

        # 2. 盤面を更新しつつ、取った駒(take)と打ち駒(utigoma)を判定
        if is_drop:
            utigoma = piece_id if 1 <= piece_id <= 7 else 0
            take = 0
            pick_x, pick_y = 0, 0
            naruka = 0
            self.board[(place_x, place_y)] = piece_id
        else:
            if pick_x_s is None or pick_y_s is None:
                return
            pick_x = int(pick_x_s)
            pick_y = int(pick_y_s)
            utigoma = 0
            naruka = 1 if suffix == '成' else 0

            # 移動先にいた駒の種類を取得（なければ0）
            captured = self.board.get((place_x, place_y), 0)
            take = captured if 1 <= captured <= 7 else 0

            # 記憶している盤面の駒を移動させる
            moved = self.board.pop((pick_x, pick_y), piece_id)
            self.board[(place_x, place_y)] = moved

        # 3. 人間側の手は盤面更新だけして送信しない
        if mark != self.ai_mark:
            return

        # 4. 新しい ToArm メッセージを作って送信！
        msg = ToArm()
        msg.naruka = naruka
        msg.utigoma = utigoma
        msg.take = take
        msg.pick_x = pick_x
        msg.pick_y = pick_y
        msg.place_x = place_x
        msg.place_y = place_y
        self.arm_pub.publish(msg)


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

            if stdin_fd in rlist:
                data = os.read(stdin_fd, 1024)
                if not data:
                    break
                os.write(master_fd, data)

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
    parser.add_argument('--cli-script', type=str, default=os.path.expanduser('~/shogi_cli.py'))
    parser.add_argument('--side', choices=['sente', 'gote'], default='sente')
    parser.add_argument('--level', type=int, default=2)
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
