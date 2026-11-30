#!/usr/bin/env python3
"""
3. shogi_ai_bridge.py
無改造の shogi_cli.py を起動し、AIの次の一手だけを抽出して
ROS 2 トピック (/shogi_move) へ JSON 送信するブリッジノード。

実行例:
  python3 shogi_ai_bridge.py --cli-script ~/shogi/shogi_cli.py
  python3 shogi_ai_bridge.py --mode stdin   # 手入力で送信テストしたい場合
"""

from __future__ import annotations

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
from typing import Optional

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from shogi_config import ShogiRobotConfig
from shogi_parser import ShogiBoardTracker, ShogiMove, UniversalMoveParser

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


class ShogiAIBridgeNode(Node):
    def __init__(self, cfg: ShogiRobotConfig, quiet_logs: bool = False):
        super().__init__("shogi_ai_bridge")
        self.cfg = cfg
        self.quiet_logs = quiet_logs
        self.board = ShogiBoardTracker()
        self._lock = threading.Lock()
        self.last_arm_status: str = "IDLE"

        self._pub = self.create_publisher(String, cfg.move_topic, 10)
        self.create_subscription(String, cfg.status_topic, self._status_cb, 10)

    def _status_cb(self, msg: String):
        self.last_arm_status = msg.data
        if not self.quiet_logs:
            self.get_logger().info(f"[アーム応答] {msg.data}")

    def sync_human_move(self, text: str) -> Optional[ShogiMove]:
        """人間側の手は盤面状態だけ進め、トピックには流さない"""
        with self._lock:
            move = UniversalMoveParser.parse(text, self.board)
            if move is None:
                return None
            self.board.apply_move(move)
            if not self.quiet_logs:
                self.get_logger().info(f"[人間手・盤面同期] {move.raw} ({move.src} -> {move.dst})")
            return move

    def publish_ai_move(self, text: str) -> Optional[ShogiMove]:
        """AI側の手をパース・盤面更新し、確定JSONを /shogi_move へ送信"""
        with self._lock:
            move = UniversalMoveParser.parse(text, self.board)
            if move is None:
                return None
            self.board.apply_move(move)

        payload = move.to_json()
        self._pub.publish(String(data=payload))
        if not self.quiet_logs:
            self.get_logger().info(f"[AI手・送信 -> {self.cfg.move_topic}] {payload}")
        return move

    def undo(self):
        with self._lock:
            self.board.undo()


def _sync_pty_winsize(src_fd: int, dst_fd: int):
    """親ターミナルの画面サイズを子プロセス(shogi_cli.py)のptyに同期して表示崩れを防ぐ"""
    try:
        winsize = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\x00" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


def run_unmodified_cli(node: ShogiAIBridgeNode, cli_script_path: str):
    """shogi_cli.py を無改造のまま pty 経由で動かし、AIの出力だけを拾って Publish"""
    script_abs = os.path.abspath(os.path.expanduser(cli_script_path))
    if not os.path.exists(script_abs):
        raise FileNotFoundError(f"shogi_cli.py が見つかりません: {script_abs}")

    master_fd, slave_fd = pty.openpty()
    stdin_fd = sys.stdin.fileno()
    is_tty = os.isatty(stdin_fd)
    if is_tty:
        _sync_pty_winsize(stdin_fd, slave_fd)

    proc = subprocess.Popen(
        [sys.executable, script_abs],
        cwd=os.path.dirname(script_abs),
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    # 端末リサイズ時に pty サイズも追従
    def _on_winch(_signum, _frame):
        if is_tty:
            _sync_pty_winsize(stdin_fd, master_fd)

    prev_winch = signal.signal(signal.SIGWINCH, _on_winch)
    old_tty = termios.tcgetattr(stdin_fd) if is_tty else None

    user_buf = ""
    out_buf = ""
    last_human_input = ""
    awaiting_ai_move = False

    ignore_cmds = {
        "m", "moves", "b", "board", "h", "help",
        "k", "kifu", "sfen", "q", "quit", "resign",
    }

    try:
        if is_tty and old_tty is not None:
            tty.setraw(stdin_fd)

        while proc.poll() is None and rclpy.ok():
            rlist, _, _ = select.select([stdin_fd, master_fd], [], [], 0.05)

            # 1. あなたのキーボード入力を shogi_cli.py へ中継＋内部盤面同期
            if stdin_fd in rlist:
                data = os.read(stdin_fd, 1024)
                if not data:
                    break
                os.write(master_fd, data)

                for ch in data.decode("utf-8", errors="ignore"):
                    if ch in ("\r", "\n"):
                        cmd = user_buf.strip()
                        user_buf = ""
                        if not cmd:
                            continue
                        last_human_input = cmd
                        low = cmd.lower()
                        if low in ("u", "undo"):
                            node.undo()
                        elif low not in ignore_cmds and not low.startswith(("save ", "level ")):
                            if node.sync_human_move(cmd) is not None:
                                awaiting_ai_move = True
                    elif ch in ("\x7f", "\b"):
                        user_buf = user_buf[:-1]
                    else:
                        user_buf += ch

            # 2. shogi_cli.py の出力を画面に表示しつつ、AIの指し手だけを Publish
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

                out_buf += out_bytes.decode("utf-8", errors="ignore")
                while "\n" in out_buf:
                    raw_line, out_buf = out_buf.split("\n", 1)
                    clean = ANSI_ESCAPE_RE.sub("", raw_line).strip()
                    if not clean:
                        continue
                    if last_human_input and clean == last_human_input:
                        continue
                    if "あなた" in clean and ">" in clean:
                        continue

                    is_ai_tagged = any(tag in clean for tag in ("△", "☖", "AI"))
                    if awaiting_ai_move or is_ai_tagged:
                        sent = node.publish_ai_move(clean)
                        if sent is not None:
                            awaiting_ai_move = False

    finally:
        signal.signal(signal.SIGWINCH, prev_winch)
        if is_tty and old_tty is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_tty)
        os.close(master_fd)
        if proc.poll() is None:
            proc.terminate()


def main():
    parser = argparse.ArgumentParser(description="無改造 shogi_cli.py -> ROS 2 送信ブリッジ")
    parser.add_argument(
        "--mode", choices=["cli", "stdin"], default="cli",
        help="cli: shogi_cli.py無改造接続(推奨), stdin: 手入力送信テスト",
    )
    parser.add_argument(
        "--cli-script", type=str,
        default=os.path.expanduser("~/shogi/shogi_cli.py"),
        help="shogi_cli.py のファイルパス",
    )
    args = parser.parse_args()

    cfg = ShogiRobotConfig()
    rclpy.init()
    # cli モード中は盤面画面が乱れないようノードの標準ログを抑制
    node = ShogiAIBridgeNode(cfg, quiet_logs=(args.mode == "cli"))
    spin_thread = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spin_thread.start()

    try:
        if args.mode == "cli":
            run_unmodified_cli(node, args.cli_script)
        else:
            print(f"=== [送信テストモード] 入力した手を {cfg.move_topic} へ JSON 送信します ===")
            print("  例: 76歩 / 3四歩 / 7g7f / P*5e  |  人間手同期のみ: opp 76歩  |  終了: quit")
            for raw in sys.stdin:
                line = raw.strip()
                if line.lower() in ("q", "quit", "exit"):
                    break
                if line.lower() in ("u", "undo"):
                    node.undo()
                elif line.startswith("opp "):
                    node.sync_human_move(line[4:])
                else:
                    node.publish_ai_move(line)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
