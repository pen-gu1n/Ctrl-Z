"""将棋AIのROS 2ノード。

Action  shogi/think  (shogi_interfaces/action/Think)
    局面を受け取って考え、読みの途中経過をフィードバックで返し、最善手を結果で返す。
Topic   shogi/bestmove  (std_msgs/String)
    決まった最善手（USI形式）を配信する。
Parameters
    backend          "auto"（C++版があれば使う）/ "cpp"（C++版のみ）/ "python"（Python版のみ）
    cengine_path     C++版エンジンの実行ファイル。空なら shogi_cengine パッケージから探す
    hash_mb          C++版の置換表の大きさ [MB]
    threads          C++版の探索スレッド数
    weights_path     評価関数ファイル（.npz）。空なら share/shogi_engine/weights/nnue.npz、なければ手書き評価
    default_time_ms  ゴールで time_ms=0 のときの思考時間
    max_depth        ゴールで max_depth=0 のときの最大深さ
    noise            評価値に加える乱数の幅（弱くしたいとき。0で無効）
"""
import os
import threading

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String

from shogi_interfaces.action import Think

from .cengine import UsiEngine, find_cengine
from .core import MATE_THRESHOLD, Engine, position_from, usi
from .weights import default_weights_path, load_evaluator

MATE_CP = 30000


def to_cp(score):
    if score is None:
        return 0
    if abs(score) >= MATE_THRESHOLD:
        return MATE_CP if score > 0 else -MATE_CP
    return int(max(-MATE_CP + 1, min(MATE_CP - 1, score)))


class EngineNode(Node):
    def __init__(self):
        super().__init__("shogi_engine")
        self.declare_parameter("backend", "auto")
        self.declare_parameter("cengine_path", "")
        self.declare_parameter("hash_mb", 256)
        self.declare_parameter("threads", 1)
        self.declare_parameter("weights_path", "")
        self.declare_parameter("default_time_ms", 3000)
        self.declare_parameter("max_depth", 64)
        self.declare_parameter("noise", 0)

        backend = self.get_parameter("backend").value
        weights = self.get_parameter("weights_path").value
        self.engine = None   # Python版
        self.cengine = None  # C++版
        if backend in ("auto", "cpp"):
            path = find_cengine(self.get_parameter("cengine_path").value)
            if path:
                wpath = os.path.expanduser(weights or default_weights_path())
                self.cengine = UsiEngine(path, {
                    "WeightsPath": wpath,
                    "USI_Hash": int(self.get_parameter("hash_mb").value),
                    "Threads": int(self.get_parameter("threads").value),
                    "Noise": int(self.get_parameter("noise").value),
                })
                for msg in self.cengine.messages:
                    (self.get_logger().warning if "読めません" in msg or "手書き" in msg else self.get_logger().info)(msg)
                self.get_logger().info("C++版エンジンを使います: %s" % path)
            elif backend == "cpp":
                raise RuntimeError("C++版エンジン（shogi_cengine）が見つかりません")
            else:
                self.get_logger().warning("C++版エンジンが見つからないので、Python版を使います")
        if self.cengine is None:
            model, msg = load_evaluator(weights)
            (self.get_logger().info if model else self.get_logger().warning)(msg)
            self.engine = Engine(model)
        self.busy = threading.Lock()

        self.bestmove_pub = self.create_publisher(String, "shogi/bestmove", 10)
        self.server = ActionServer(
            self, Think, "shogi/think",
            execute_callback=self.execute,
            goal_callback=self.on_goal,
            cancel_callback=self.on_cancel,
            callback_group=ReentrantCallbackGroup(),
        )
        self.get_logger().info("shogi/think で待機しています")

    def on_goal(self, request):
        if self.busy.locked():
            self.get_logger().warning("思考中のため、新しいゴールを断りました")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def on_cancel(self, goal_handle):
        if self.cengine is not None:
            self.cengine.stop()
        else:
            self.engine.stop = True
        return CancelResponse.ACCEPT

    def execute(self, goal_handle):
        req = goal_handle.request
        result = Think.Result()
        with self.busy:
            try:
                game = position_from(req.position, list(req.moves))
            except (ValueError, KeyError) as e:
                result.message = "局面を作れません: %s" % e
                self.get_logger().error(result.message)
                goal_handle.abort()
                return result
            if goal_handle.is_cancel_requested:
                goal_handle.canceled()
                result.message = "思考を始める前に取り消されました"
                return result

            time_ms = req.time_ms if req.time_ms > 0 else self.get_parameter("default_time_ms").value
            depth = req.max_depth if req.max_depth > 0 else self.get_parameter("max_depth").value
            noise = int(self.get_parameter("noise").value)

            if self.cengine is not None:
                def on_info(r):
                    fb = Think.Feedback()
                    fb.depth, fb.score_cp, fb.nodes = r.depth, int(r.score_cp), r.nodes
                    fb.elapsed_sec = float(r.elapsed)
                    fb.pv = list(r.pv)
                    goal_handle.publish_feedback(fb)

                # 局面は position_from で確認済み（不正な手があれば上で abort している）
                r = self.cengine.think(req.position, list(req.moves), time_ms, depth, on_info=on_info)
                result.bestmove = r.bestmove
                result.score_cp = int(r.score_cp)
                result.depth, result.nodes, result.pv = r.depth, r.nodes, list(r.pv)
                elapsed = r.elapsed
            else:
                def on_iter(r):
                    fb = Think.Feedback()
                    fb.depth = r.depth
                    fb.score_cp = to_cp(r.score)
                    fb.nodes = r.nodes
                    fb.elapsed_sec = float(r.elapsed)
                    fb.pv = [usi(m) for m in r.pv]
                    goal_handle.publish_feedback(fb)

                r = self.engine.think(game.board, time_ms / 1000.0, depth, noise,
                                      seen=game.rep.keys(), on_iter=on_iter)
                result.bestmove = usi(r.move) if r.move else "resign"
                result.score_cp = to_cp(r.score)
                result.depth = r.depth
                result.nodes = r.nodes
                result.pv = [usi(m) for m in r.pv]
                elapsed = r.elapsed

        if goal_handle.is_cancel_requested:
            result.message = "取り消されたので、その時点の最善手を返します"
            goal_handle.canceled()
        else:
            goal_handle.succeed()
            self.bestmove_pub.publish(String(data=result.bestmove))
        self.get_logger().info("bestmove %s  評価値 %d  深さ %d  %d局面  %.1f秒" % (
            result.bestmove, result.score_cp, result.depth, result.nodes, elapsed))
        return result


def main(args=None):
    rclpy.init(args=args)
    node = EngineNode()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node.cengine is not None:
            node.cengine.close()
        else:
            node.engine.stop = True
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
