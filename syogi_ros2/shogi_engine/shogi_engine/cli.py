"""ターミナルでAIと対局する（ROSなしで動く）。

  python3 shogi_play.py                 # 先手で対局（中級）
  python3 shogi_play.py --side gote     # 後手で対局
  python3 shogi_play.py --level 3       # 強さ 1〜4
  python3 shogi_play.py --time 8        # AIの1手あたりの思考時間（秒）。強さ設定より優先
  python3 shogi_play.py --watch         # AI同士の対局を観戦
  python3 shogi_play.py --pvp           # 人間同士（1台で交互に入力）

AIは C++版エンジン（shogi_cengine）+ 同梱のNNUE評価関数で指す。
C++版が見つからなければ、Python版の探索 + 同じNNUE評価関数で指す（--backend で選べる）。
"""
import argparse
import os
import random
import sys
import time

from .cengine import MATE_CP, UsiEngine, find_cengine
from .core import Board, Engine, GameState, MATE_THRESHOLD, START_SFEN, move_names, parse_usi, usi
from .core.display import enable_vt, render_board
from .core.kifu import kif_text, parse_human_move
from .weights import default_weights_path, load_evaluator

LEVELS = {
    1: dict(limit=0.6, depth=2, noise=150, label="初級"),
    2: dict(limit=3.0, depth=0, noise=0, label="中級"),
    3: dict(limit=8.0, depth=0, noise=0, label="上級"),
    4: dict(limit=20.0, depth=0, noise=0, label="最上級"),
}

HELP = """
指し手の入力方法（どれでも可）
  76歩  ７六歩  同歩  55角打  22角成  23銀不成   … 日本語の棋譜表記
  7776  8822+  2324=                            … 移動元と移動先の数字4桁（+で成る / =で成らない）
  7g7f  8h2b+  P*5e                             … USI形式
  成れる手で指定がない場合は「成りますか？」と聞きます。

コマンド
  moves (m)   指せる手の一覧        hint     AIにおすすめを聞く
  undo  (u)   待った                kifu (k) 棋譜を表示
  board (b)   盤面を再表示          sfen     現在局面をSFENで表示
  save 名前   棋譜をKIF形式で保存   level N  AIの強さを変更 (1〜4)
  resign      投了                  quit (q) 終了
"""


class Thought:
    """AIの考えた結果。score は手番側から見た値（指せる手が1つなら None）、mate は詰みを読み切ったか。"""
    __slots__ = ("move", "score", "mate", "depth", "nodes", "elapsed")

    def __init__(self, move, score, mate, depth, nodes, elapsed):
        self.move, self.score, self.mate = move, score, mate
        self.depth, self.nodes, self.elapsed = depth, nodes, elapsed


class AI:
    """このパッケージの探索・評価関数をそのまま使うAI。C++版（USI）かPython版。"""

    def __init__(self, backend="auto", weights="", threads=1, hash_mb=256, engine_path=""):
        self.weights = os.path.expanduser(weights or default_weights_path())
        self.threads, self.hash_mb = threads, hash_mb
        self.path = find_cengine(engine_path) if backend != "python" else ""
        if backend == "cpp" and not self.path:
            raise SystemExit("C++版エンジン（shogi_cengine）が見つかりません。"
                             "cmake -S shogi_cengine -B shogi_cengine/build && "
                             "cmake --build shogi_cengine/build -j でビルドしてください。")
        self.usi, self.usi_noise, self.py = None, None, None
        wname = os.path.basename(self.weights) if self.weights else "手書きの評価関数"
        if self.path:
            self.desc = "C++版エンジン + %s" % wname
        else:
            model, msg = load_evaluator(self.weights)
            self.py = Engine(model)
            self.desc = "Python版エンジン + %s" % (wname if model else "手書きの評価関数")

    def _engine(self, noise):
        if self.usi is None or self.usi_noise != noise:
            self.close()
            self.usi = UsiEngine(self.path, {"WeightsPath": self.weights, "USI_Hash": self.hash_mb,
                                             "Threads": self.threads, "Noise": noise})
            self.usi_noise = noise
            for msg in self.usi.messages:
                if "読めません" in msg or "手書き" in msg:
                    print("  （%s）" % msg)
        return self.usi

    def think(self, game, start_sfen, limit, depth=0, noise=0, on_iter=None):
        """on_iter(深さ, 手番側から見た評価値, 詰みか, 局面数, 経過秒, 最善手) を深さごとに呼ぶ"""
        b = game.board
        if self.py is not None:
            def cb(r):
                if on_iter and r.move is not None and r.score is not None:
                    on_iter(r.depth, r.score, abs(r.score) >= MATE_THRESHOLD, r.nodes, r.elapsed, r.move)
            r = self.py.think(b, limit, depth or 64, noise, seen=game.rep.keys(), on_iter=cb)
            mate = r.score is not None and abs(r.score) >= MATE_THRESHOLD
            return Thought(r.move, r.score, mate, r.depth, r.nodes, r.elapsed)
        e = self._engine(noise)
        legal = b.legal_moves()

        def cb(r):
            if on_iter and r.pv:
                mv = parse_usi(b, r.pv[0], legal)
                if mv is not None:
                    on_iter(r.depth, r.score_cp, r.mate, r.nodes, r.elapsed, mv)
        t0 = time.time()
        r = e.think(start_sfen, [usi(m) for m in game.moves], time_ms=max(1, int(limit * 1000)),
                    depth=depth, on_info=cb)
        mv = None if r.bestmove in ("resign", "win") else parse_usi(b, r.bestmove, legal)
        return Thought(mv, r.score_cp, r.mate, r.depth, r.nodes, time.time() - t0)

    def new_game(self):
        if self.usi is not None:
            self.usi.new_game()

    def close(self):
        if self.usi is not None:
            self.usi.close()
            self.usi = None


def fmt_time(sec):
    sec = int(sec)
    return "%d:%02d" % (sec // 60, sec % 60)


def eval_text(score_sente, mate, viewer):
    """score_sente: 先手から見た評価値。viewer: 1/-1 なら「あなた」から見た言葉にする（0なら先手基準）"""
    if mate:
        winner = 1 if score_sente > 0 else -1
        if viewer:
            return "あなたの勝ちを読み切り" if winner == viewer else "AIの勝ちを読み切り"
        return "%s勝ちを読み切り" % ("先手" if winner > 0 else "後手")
    v = score_sente * (viewer or 1)
    if abs(v) < 150:
        note = "互角"
    elif viewer:
        note = "あなたが有利" if v > 0 else "AIが有利"
    else:
        note = "先手有利" if v > 0 else "後手有利"
    return "%s%d（%s）" % ("+" if v > 0 else "", v, note)


class Game:
    def __init__(self, args, ai):
        self.args, self.ai = args, ai
        self.start_sfen = args.sfen or START_SFEN
        try:
            board = Board.from_sfen(self.start_sfen)
        except (ValueError, KeyError, IndexError) as e:
            raise SystemExit("SFENを読めませんでした: %s" % e)
        self.start_board = board.copy()
        self.g = GameState(board)
        self.level = args.level
        self.records = []
        self.times = {1: 0.0, -1: 0.0}
        self.result = None
        self.last_eval = None  # (先手から見た評価値, 詰みか)
        if args.watch:
            self.ctrl = {1: "ai", -1: "ai"}
        elif args.pvp:
            self.ctrl = {1: "human", -1: "human"}
        else:
            hs = args.human_side
            self.ctrl = {hs: "human", -hs: "ai"}
        self.human = 0 if (args.watch or args.pvp) else args.human_side
        self.flip = self.human == -1
        lab = {"ai": "AI", "human": "あなた"}
        self.labels = ("先手", "後手") if args.pvp else (lab[self.ctrl[1]], lab[self.ctrl[-1]])

    @property
    def pos(self):
        return self.g.board

    # ---- 基本操作 ----
    def play(self, m, sec):
        disp, kif = move_names(self.pos, m, self.g.last_to)
        side = self.pos.side
        self.times[side] += sec
        self.g.play(m)
        self.records.append(dict(disp=disp, kif=kif, sec=sec, total=self.times[side]))
        if self.g.repetitions() >= 4:
            self.result = (0, "千日手")
        elif self.args.max_moves and len(self.records) >= self.args.max_moves:
            self.result = (0, "持将棋")
        return disp

    def undo(self, plies):
        done = 0
        while plies > 0 and self.g.moves:
            self.g.undo()
            rec = self.records.pop()
            self.times[self.pos.side] -= rec["sec"]
            plies -= 1
            done += 1
        self.result = None
        return done

    def label_of(self, side):
        return self.labels[0 if side > 0 else 1]

    def show(self):
        if self.args.clear and self.args.vt:
            sys.stdout.write("\033[2J\033[H")
        print()
        print(render_board(self.pos, self.g.last_to, self.flip, self.labels, self.args.color))
        print("消費時間  ▲%s  △%s" % (fmt_time(self.times[1]), fmt_time(self.times[-1])))
        if self.records:
            print("直前の手：%s" % self.records[-1]["disp"])
        if self.last_eval is not None:
            print("評価値：%s" % eval_text(self.last_eval[0], self.last_eval[1], self.human))
        if not self.result and self.pos.in_check():
            print(self.color("1;31", "王手です！"))

    def color(self, code, text):
        return "\033[%sm%s\033[0m" % (code, text) if self.args.color else text

    # ---- AI ----
    def ai_think(self, limit=None, quiet=False):
        L = LEVELS[self.level]
        limit = limit or self.args.time or L["limit"]
        depth = 0 if self.args.time else L["depth"]
        noise = 0 if self.args.time else L["noise"]
        pos, last_to = self.pos, self.g.last_to
        live = sys.stdout.isatty() and self.args.vt and not quiet

        def on_iter(d, sc, mate, nodes, el, mv):
            if not live:
                return
            name = move_names(pos, mv, last_to)[0]
            v = sc * pos.side
            ev = ("%s勝ちの詰みあり" % ("先手" if v > 0 else "後手")) if mate else "評価値%+d" % v
            sys.stdout.write("\r\033[K  考え中… 深さ%d  %s  %s  %s局面  %.1f秒" %
                             (d, name, ev, format(nodes, ","), el))
            sys.stdout.flush()

        if not quiet:
            sys.stdout.write("  考え中…")
            sys.stdout.flush()
        r = self.ai.think(self.g, self.start_sfen, limit, depth, noise, on_iter)
        if not quiet:
            sys.stdout.write("\r\033[K" if (sys.stdout.isatty() and self.args.vt) else "\n")
            sys.stdout.flush()
        return r

    def thought_text(self, r):
        sc = r.score * self.pos.side  # 先手から見た値（指す前の手番で換算）
        return "深さ%d / %s局面 / %.1f秒 / 評価値 %s" % (
            r.depth, format(r.nodes, ","), r.elapsed, eval_text(sc, r.mate, self.human))

    # ---- 終局処理 ----
    def finish(self):
        winner, why = self.result
        n = len(self.records)
        print()
        if winner == 0:
            print("━━ %s で引き分けです（%d手）━━" % (why, n))
        else:
            if self.human:
                msg = "あなたの勝ちです！" if winner == self.human else "AIの勝ちです。"
            else:
                msg = "%sの勝ちです。" % ("先手" if winner > 0 else "後手")
            print("━━ %s（%s・%d手）%s ━━" % (why, "先手" if winner > 0 else "後手", n, msg))
        self.print_kifu()
        try:
            name = input("棋譜を保存するファイル名（Enterで保存せず終了）> ").strip()
        except EOFError:
            print()
            name = ""
        if name:
            self.save(name)

    def print_kifu(self):
        if not self.records:
            print("（まだ指していません）")
            return
        line = []
        for i, r in enumerate(self.records):
            line.append("%3d %s" % (i + 1, r["disp"]))
            if len(line) == 4:
                print("   ".join(line))
                line = []
        if line:
            print("   ".join(line))

    def save(self, name):
        if not name.endswith(".kif"):
            name += ".kif"
        text = kif_text(self.records, self.start_sfen, self.labels[0], self.labels[1], self.result,
                        start_board=self.start_board)
        try:
            with open(name, "w", encoding="utf-8") as fh:
                fh.write(text)
            print("棋譜を保存しました：%s" % os.path.abspath(name))
        except OSError as e:
            print("保存できませんでした：%s" % e)

    # ---- 人間の手番 ----
    def human_turn(self, legal):
        t0 = time.time()
        side = self.pos.side
        prompt = "%s %s %d手目 > " % ("▲" if side > 0 else "△", self.label_of(side), len(self.records) + 1)
        while True:
            try:
                text = input(prompt).strip()
            except EOFError:
                print()
                return ("quit",)
            if not text:
                continue
            cmd, _, arg = text.partition(" ")
            low = cmd.lower()
            if low in ("q", "quit", "exit", "終了"):
                return ("quit",)
            if low in ("h", "help", "?", "ヘルプ"):
                print(HELP)
            elif low in ("b", "board", "盤"):
                self.show()
            elif low in ("k", "kifu", "棋譜"):
                self.print_kifu()
            elif low == "sfen":
                print(self.pos.to_sfen(len(self.records) + 1))
            elif low in ("m", "moves", "手"):
                names = sorted(move_names(self.pos, x, self.g.last_to)[0][1:] for x in legal)
                print("指せる手（%d通り）" % len(names))
                for i in range(0, len(names), 6):
                    print("  " + "  ".join("%-10s" % n for n in names[i:i + 6]))
            elif low in ("hint", "ヒント"):
                if len(legal) == 1:
                    r = Thought(legal[0], None, False, 0, 0, 0.0)
                else:
                    r = self.ai_think(limit=min(3.0, self.args.time or 3.0))
                if r.move is None:
                    print("  ヒント：指せる手がありません。")
                else:
                    name = move_names(self.pos, r.move, self.g.last_to)[0]
                    ev = ("指せる手はこれだけです" if r.score is None else
                          "評価値 " + eval_text(r.score * self.pos.side, r.mate, self.human or side))
                    print("  ヒント：%s（%s）%s" % (name, usi(r.move), ev))
            elif low == "level":
                if arg.strip() in ("1", "2", "3", "4"):
                    self.level = int(arg)
                    self.args.time = None
                    print("AIの強さを %s にしました。" % LEVELS[self.level]["label"])
                else:
                    print("level 1〜4 で指定してください（1:初級 2:中級 3:上級 4:最上級）。")
            elif low == "save":
                if arg.strip():
                    self.save(arg.strip())
                else:
                    print("save ファイル名 の形で入力してください。")
            elif low in ("u", "undo", "待った"):
                n = 2 if (self.human and len(self.records) >= 2 and self.ctrl[-side] == "ai") else 1
                if self.ctrl[-side] == "ai" and len(self.records) < 2:
                    # 後手番で、AIの初手しか指されていない（戻すと自分の手番でなくなる）
                    print("戻せる手がありません。")
                    continue
                if self.undo(n):
                    print("%d手戻しました。" % n)
                    return ("undo",)
                print("戻せる手がありません。")
            elif low in ("resign", "投了"):
                return ("resign",)
            else:
                cands, err = parse_human_move(text, self.pos, legal, self.g.last_to)
                if err:
                    print("  " + err)
                    continue
                if not cands:
                    print("  入力を読み取れませんでした。help で入力方法を表示します。")
                    continue
                if len(cands) > 1:
                    while True:
                        try:
                            a = input("  成りますか？ [y/n] > ").strip().lower()
                        except EOFError:
                            return ("quit",)
                        if a in ("y", "yes", "成", "成る", "1"):
                            m = [x for x in cands if x[2] == 1][0]
                            break
                        if a in ("n", "no", "不成", "成らない", "0"):
                            m = [x for x in cands if x[2] == 0][0]
                            break
                else:
                    m = cands[0]
                return ("move", m, time.time() - t0)

    # ---- メインループ ----
    def run(self):
        print("━━ ターミナル将棋（shogi_ros）━━")
        print("AI：%s" % self.ai.desc)
        if self.args.watch:
            print("AI同士の対局を観戦します（Ctrl+C で中断）。")
        elif self.args.pvp:
            print("人間同士で交互に入力します。")
        else:
            print("あなたは%sです。AIの強さ：%s%s" % (
                "▲先手" if self.human > 0 else "△後手", LEVELS[self.level]["label"],
                "（1手 %.1f秒）" % self.args.time if self.args.time else ""))
        print("入力例：76歩 / 7776 / 7g7f    コマンド一覧：help")
        self.ai.new_game()
        need_show = True
        while True:
            legal = self.pos.legal_moves()
            if not self.result and not legal:
                self.result = (-self.pos.side, "詰み")
            if self.result:
                self.show()
                self.finish()
                return
            side = self.pos.side
            if self.ctrl[side] == "human":
                if need_show:
                    self.show()
                r = self.human_turn(legal)
                if r[0] == "quit":
                    print("対局を中断しました。")
                    return
                if r[0] == "resign":
                    self.result = (-side, "投了")
                    continue
                if r[0] == "undo":
                    self.last_eval = None
                    need_show = True
                    continue
                _, m, sec = r
                disp = self.play(m, sec)
                need_show = True
                if self.ctrl[-side] == "ai":
                    print("  あなた：%s" % disp)
            else:
                if self.args.watch:
                    self.show()
                if len(legal) == 1:
                    disp = self.play(legal[0], 0.0)
                    print("  %s：%s   [指せる手はこれだけ]" % (self.label_of(side), disp))
                    continue
                r = self.ai_think()
                if r.move is None:
                    print("  %s：投了しました。" % self.label_of(side))
                    self.result = (-side, "投了")
                    continue
                text = self.thought_text(r)
                self.last_eval = (r.score * side, r.mate)
                disp = self.play(r.move, r.elapsed)
                print("  %s：%s   [%s]" % (self.label_of(side), disp, text))
                need_show = True


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="ターミナル将棋：ターミナル上でAIと対局します。")
    ap.add_argument("--side", choices=["sente", "gote", "random"], default="sente",
                    help="あなたの手番（sente=先手, gote=後手, random）")
    ap.add_argument("--level", type=int, choices=[1, 2, 3, 4], default=2,
                    help="AIの強さ 1:初級 2:中級 3:上級 4:最上級（既定 2）")
    ap.add_argument("--time", type=float, default=None, help="AIの1手あたりの思考時間（秒）。指定すると強さ設定より優先")
    ap.add_argument("--watch", action="store_true", help="AI同士の対局を観戦")
    ap.add_argument("--pvp", action="store_true", help="人間同士で対局")
    ap.add_argument("--sfen", default=None, help="開始局面をSFENで指定")
    ap.add_argument("--clear", action="store_true", help="毎手、画面を消して描き直す")
    ap.add_argument("--no-color", action="store_true", help="色を使わない")
    g = ap.add_argument_group("エンジンの設定")
    g.add_argument("--backend", choices=["auto", "cpp", "python"], default="auto",
                   help="auto: C++版があれば使う / cpp / python")
    g.add_argument("--weights", default="", help="評価関数ファイル（.npz）。省略時は同梱のNNUE")
    g.add_argument("--threads", type=int, default=1, help="探索スレッド数（C++版）")
    g.add_argument("--hash", type=int, default=256, help="置換表の大きさ [MB]（C++版）")
    g.add_argument("--engine-path", default="", help="C++版エンジンの実行ファイル（省略時は自動で探す）")
    g.add_argument("--max-moves", type=int, default=512, help="この手数に達したら持将棋（引き分け）にする。0で無制限")
    args = ap.parse_args(argv)
    args.vt = sys.stdout.isatty() and enable_vt()
    args.color = args.vt and not args.no_color and "NO_COLOR" not in os.environ
    args.human_side = {"sente": 1, "gote": -1}.get(args.side) or random.choice((1, -1))
    try:
        import readline  # noqa: F401  （Linux/macOSで矢印キーの入力履歴を使えるようにする）
    except ImportError:
        pass
    ai = AI(args.backend, args.weights, args.threads, args.hash, args.engine_path)
    try:
        Game(args, ai).run()
    except KeyboardInterrupt:
        print("\n対局を中断しました。")
    finally:
        ai.close()


if __name__ == "__main__":
    main()
