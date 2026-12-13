"""ターミナルでAIと対局するROS 2ノード（shogi/think アクションのクライアント）。

  ros2 run shogi_engine play                 # 先手で対局
  ros2 run shogi_engine play --side gote     # 後手で対局
  ros2 run shogi_engine play --time 5000     # AIの思考時間 [ms]
  ros2 run shogi_engine play --vision        # 人間の手を盤面認識（shogi/board_observation）で読み取る

指すたびに現在の局面を shogi/position (std_msgs/String, SFEN) に配信する。
AIが指すたびに、その手を to_arm (syogi_interfaces/msg/ToArm) に配信する（ロボットアーム用）。

--vision のとき（キーボードからの入力もそのまま使える）:
  - 認識結果が同じ盤面のまま --hold 秒続いたら確定とみなし、前の局面から指せる合法手のうち、
    指した後の盤がその盤面と一致する手を人間の指し手にする
  - アームが動いている間（/ctrlz/arm_busy が true）と、AIが指してからアームが動き終わるまでは、認識結果を使わない
  - アームが動き終わったら、予定どおりの盤になったかを認識結果で確かめて表示する
"""
import argparse
import queue
import sys
import threading
import time

import rclpy
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.utilities import remove_ros_args
from std_msgs.msg import Bool, String

from shogi_interfaces.action import Think
from syogi_interfaces.msg import BoardObservation, ToArm

from .arm import to_arm_msg
from .vision import BoardWatcher, board_part, diff_squares, find_moves
from .core import GameState, Board, move_names, parse_move, parse_usi, usi
from .core.display import eval_text, render_board, use_color

HELP = """
指し手の入力: 76歩 / 同歩 / 55角打 / 22角成 / 7776 / 8822+ / 7g7f / P*5e
コマンド    : undo(待った)  hint(ヒント)  moves(指せる手)  kifu(棋譜)  sfen  board  resign(投了)  quit
"""


ARM_START_TIMEOUT = 10.0   # AIが指してから、アームが動き出す（arm_busy=true）のを待つ時間 [s]


class PlayNode(Node):
    def __init__(self, events, vision=False, hold=1.0, min_conf=0.5):
        super().__init__("shogi_play")
        self.client = ActionClient(self, Think, "shogi/think")
        self.pos_pub = self.create_publisher(String, "shogi/position", 10)
        self.arm_pub = self.create_publisher(ToArm, "to_arm", 10)
        self.events = events
        self.vision = vision
        self.watcher = BoardWatcher(hold, min_conf)
        self.lock = threading.Lock()
        self.arm_busy = False
        self.arm_wait = None       # AIが指した時刻（アームが動き終わるまで認識結果を使わない）
        self.arm_seen_busy = False
        if vision:
            latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(Bool, "/ctrlz/arm_busy", self.on_busy, latched)
            self.create_subscription(BoardObservation, "shogi/board_observation", self.on_observation, 10)

    # ---------------------------------------------------------------- 盤面認識
    def on_busy(self, msg):
        with self.lock:
            self.arm_busy = msg.data
            if msg.data:
                self.arm_seen_busy = True
            elif self.arm_wait is not None and self.arm_seen_busy:
                self.arm_wait = None
                self.events.put(("arm_done", None))
            self.watcher.reset()

    def expect_arm(self):
        """AIの手を to_arm に送った。アームが動き終わるまで認識結果を使わない"""
        with self.lock:
            self.arm_wait = time.time()
            self.arm_seen_busy = self.arm_busy
            self.watcher.reset()

    def on_observation(self, msg):
        now = time.time()
        with self.lock:
            if self.arm_wait is not None:
                if self.arm_seen_busy or now - self.arm_wait < ARM_START_TIMEOUT:
                    return
                self.arm_wait = None   # アームが動き出さない（アームのノードがない）。認識結果を使う
                self.events.put(("arm_done", None))
            if self.arm_busy:
                return
            sfen = self.watcher.update(msg.valid, msg.board_sfen, list(msg.confidence), now)
        if sfen:
            self.events.put(("board", sfen))

    def publish_position(self, board, ply):
        self.pos_pub.publish(String(data=board.to_sfen(ply)))

    def publish_arm(self, move, msg):
        """AIの指し手（USI）をロボットアームに送る。msg は to_arm_msg で作ったもの"""
        if msg is None:
            return
        # 起動直後はアーム側のノードとまだつながっていないことがあるので、少し待つ
        t0 = time.time()
        while self.arm_pub.get_subscription_count() == 0 and time.time() - t0 < 3.0:
            time.sleep(0.05)
        if self.arm_pub.get_subscription_count() == 0:
            self.get_logger().warning("to_arm を受け取るノードが見つかりません（そのまま配信します）")
        if self.vision:
            self.expect_arm()
        self.arm_pub.publish(msg)
        self.get_logger().info("to_arm: %s -> 成る=%d 打ち駒=%d 取る=%d 持ち上げ(%d,%d) おろす(%d,%d)" % (
            move, msg.naruka, msg.utigoma, msg.take, msg.pick_x, msg.pick_y, msg.place_x, msg.place_y))

    def think(self, moves, time_ms, on_feedback=None):
        """エンジンノードに考えてもらう。戻り値は Think.Result、失敗したら None。"""
        if not self.client.wait_for_server(timeout_sec=5.0):
            print("エンジンが見つかりません。別のターミナルで `ros2 launch shogi_engine engine.launch.py` を起動してください。")
            return None
        goal = Think.Goal()
        goal.position = "startpos"
        goal.moves = [usi(m) for m in moves]
        goal.time_ms = int(time_ms)
        fut = self.client.send_goal_async(
            goal, feedback_callback=(lambda fb: on_feedback(fb.feedback)) if on_feedback else None)
        handle = _wait(fut)
        if handle is None or not handle.accepted:
            print("エンジンがゴールを受け付けませんでした（別の思考中など）。")
            return None
        res_fut = handle.get_result_async()
        try:
            res = _wait(res_fut)
        except KeyboardInterrupt:
            handle.cancel_goal_async()
            res = _wait(res_fut, timeout=10.0)
        return res.result if res else None


def _wait(fut, timeout=None):
    t0 = time.time()
    while not fut.done():
        if timeout is not None and time.time() - t0 > timeout:
            return None
        time.sleep(0.02)
    return fut.result()


class Keyboard:
    """キーボードの入力を別スレッドで読み、events に ("text", 文字列) として入れる"""

    def __init__(self, events):
        self.events = events
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                line = sys.stdin.readline()
            except Exception:
                line = ""
            if not line:
                self.events.put(("eof", None))
                return
            self.events.put(("text", line.rstrip("\n")))


def ask(events, prompt):
    """キーボードの入力を1行待つ（盤面認識の結果は捨てる）"""
    sys.stdout.write(prompt)
    sys.stdout.flush()
    while True:
        kind, value = events.get()
        if kind == "text":
            return value
        if kind == "eof":
            raise EOFError


def run_game(node, args):
    color = use_color(args.no_color)
    human = 1 if args.side == "sente" else -1
    g = GameState(Board.from_sfen("startpos"))
    labels = ("あなた", "AI") if human > 0 else ("AI", "あなた")
    kifu, last_eval = [], None
    live = sys.stdout.isatty()

    def show():
        print()
        print(render_board(g.board, g.last_to, flip=human < 0, labels=labels, color=color))
        if kifu:
            print("直前の手：%s" % kifu[-1])
        if last_eval is not None:
            print("評価値（あなたから見て）：%s" % eval_text(last_eval))

    def feedback_line(fb):
        if live:
            pv = " ".join(fb.pv[:5])
            sys.stdout.write("\r\033[K  考え中… 深さ%d  評価値%+d  %s局面  %.1f秒  %s" % (
                fb.depth, fb.score_cp, format(fb.nodes, ","), fb.elapsed_sec, pv))
            sys.stdout.flush()

    print("━━ ROS 2 将棋 ━━  あなたは%s です。help でコマンド一覧" % ("▲先手" if human > 0 else "△後手"))
    if args.vision:
        print("盤面認識で指し手を読み取ります（shogi/board_observation）。盤の駒を動かすか、キーボードで入力してください。")
    events = node.events
    node.publish_position(g.board, 1)
    need_show = True
    verify = False         # ロボットが指した後の盤を確かめる
    warned = set()         # 合法手と合わないと表示した盤面（同じ表示をくり返さない）

    def drain_boards():
        """AIが指す前の認識結果を捨てる（キーボードの入力は残す）"""
        keep = []
        while True:
            try:
                ev = events.get_nowait()
            except queue.Empty:
                break
            if ev[0] != "board":
                keep.append(ev)
        for ev in keep:
            events.put(ev)

    def on_board(sfen):
        """確定した盤面。人間の指し手なら返す"""
        nonlocal verify
        b = g.board
        current = board_part(b)
        if sfen == current:
            if verify:
                print("\n  盤面認識：ロボットの手どおりの盤になりました。")
                verify = False
            return None
        if b.side == human:
            ms = find_moves(b, b.legal_moves(), sfen)
            if ms:
                verify = False
                return ms[0]
        if sfen not in warned:
            warned.add(sfen)
            title = "ロボットが指した後の盤が予定と違います" if verify else "盤面認識：指せる手と合いません"
            print("\n  %s（直してください）" % title)
            for line in diff_squares(current, sfen)[:8]:
                print("    " + line)
        return None
    while True:
        b = g.board
        legal = b.legal_moves()
        if not legal:
            show()
            print("\n━━ 詰み：%s ━━" % ("あなたの勝ちです！" if b.side != human else "AIの勝ちです。"))
            break
        if g.repetitions() >= 4:
            show()
            print("\n━━ 千日手で引き分けです ━━")
            break
        if b.side == human:
            if need_show:
                show()
                if b.in_check():
                    print("王手です！")
                need_show = False
            prompt = "%s あなた %d手目 > " % ("▲" if human > 0 else "△", len(g.moves) + 1)
            sys.stdout.write(prompt)
            sys.stdout.flush()
            kind, value = events.get()
            if kind == "eof":
                break
            if kind == "arm_done":
                print()
                continue
            if kind == "board":
                m = on_board(value)
                if m is None:
                    continue
                kifu.append(move_names(b, m, g.last_to)[0])
                g.play(m)
                warned.clear()
                node.publish_position(g.board, len(g.moves) + 1)
                print("\n  あなた（盤面認識）：%s" % kifu[-1])
                need_show = True
                continue
            text = value.strip()
            if not text:
                continue
            low = text.lower()
            need_show = False
            if low in ("q", "quit", "exit"):
                break
            if low in ("h", "help", "?"):
                print(HELP)
                continue
            if low in ("b", "board"):
                need_show = True
                continue
            if low in ("k", "kifu"):
                print("  ".join("%d %s" % (i + 1, k) for i, k in enumerate(kifu)) or "（まだ指していません）")
                continue
            if low == "sfen":
                print(b.to_sfen(len(g.moves) + 1))
                continue
            if low in ("m", "moves"):
                print(" ".join(sorted(move_names(b, m, g.last_to)[0][1:] for m in legal)))
                continue
            if low in ("resign", "投了"):
                print("━━ 投了：AIの勝ちです ━━")
                break
            if low in ("u", "undo", "待った"):
                n = 2 if len(g.moves) >= 2 else len(g.moves)
                for _ in range(n):
                    g.undo()
                    kifu.pop()
                last_eval = None
                need_show = True
                print("%d手戻しました。" % n if n else "戻せる手がありません。")
                continue
            if low in ("hint", "ヒント"):
                r = node.think(g.moves, min(args.time, 3000), feedback_line)
                if live:
                    sys.stdout.write("\r\033[K")
                if r and r.bestmove not in ("", "resign"):
                    m = parse_usi(b, r.bestmove, legal)
                    print("  ヒント：%s（評価値 %s）" % (move_names(b, m, g.last_to)[0], eval_text(r.score_cp)))
                continue
            cands, err = parse_move(text, b, legal, g.last_to)
            if err or not cands:
                print("  " + (err or "入力を読み取れませんでした。help で入力方法を表示します。"))
                continue
            m = cands[0]
            if len(cands) > 1:
                try:
                    a = ask(events, "  成りますか？ [y/n] > ").strip().lower()
                except EOFError:
                    break
                m = [x for x in cands if x[2] == (1 if a in ("y", "yes", "成") else 0)][0]
            kifu.append(move_names(b, m, g.last_to)[0])
            g.play(m)
            node.publish_position(g.board, len(g.moves) + 1)
            print("  あなた：%s" % kifu[-1])
        else:
            if live:
                sys.stdout.write("  考え中…")
                sys.stdout.flush()
            r = node.think(g.moves, args.time, feedback_line)
            if live:
                sys.stdout.write("\r\033[K")
            if r is None:
                break
            if r.bestmove in ("", "resign"):
                print("━━ AIが投了しました。あなたの勝ちです！ ━━" if r.bestmove == "resign" else r.message)
                break
            m = parse_usi(b, r.bestmove, legal)
            if m is None:
                print("エンジンから不正な指し手が返りました: %s" % r.bestmove)
                break
            arm_msg = to_arm_msg(r.bestmove, b)  # 駒を取るかは指す前の盤面で判定する
            kifu.append(move_names(b, m, g.last_to)[0])
            g.play(m)
            last_eval = -r.score_cp  # AI（手番側）から見た値を、あなたから見た値にする
            node.publish_position(g.board, len(g.moves) + 1)
            node.publish_arm(r.bestmove, arm_msg)
            verify = args.vision
            warned.clear()
            drain_boards()
            print("  AI：%s   [深さ%d / %s局面]" % (kifu[-1], r.depth, format(r.nodes, ",")))
            need_show = True
    if kifu:
        print("棋譜：" + " ".join(kifu))


def main():
    rclpy.init(args=sys.argv)
    ap = argparse.ArgumentParser(description="ターミナルでAIと対局する（shogi/think のクライアント）")
    ap.add_argument("--side", choices=["sente", "gote"], default="sente")
    ap.add_argument("--time", type=int, default=3000, help="AIの思考時間 [ms]")
    ap.add_argument("--no-color", action="store_true")
    ap.add_argument("--vision", action="store_true", help="人間の手を盤面認識（shogi/board_observation）で読み取る")
    ap.add_argument("--hold", type=float, default=1.0, help="同じ盤面がこの秒数続いたら確定とみなす")
    ap.add_argument("--min-conf", type=float, default=0.5, help="マスの確信度がこれより低い認識結果は使わない")
    args = ap.parse_args(remove_ros_args(sys.argv)[1:])
    events = queue.Queue()
    node = PlayNode(events, args.vision, args.hold, args.min_conf)
    Keyboard(events)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    spinner = threading.Thread(target=executor.spin, daemon=True)
    spinner.start()
    try:
        run_game(node, args)
    except KeyboardInterrupt:
        print("\n対局を中断しました。")
    finally:
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
