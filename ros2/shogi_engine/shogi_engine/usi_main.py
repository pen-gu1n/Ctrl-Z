"""USIプロトコルで動く将棋エンジン（ROSなしでも動く）。

将棋GUI（ShogiGUI, 将棋所など）に登録して対局させたり、強さを測ったりするのに使う。
  ros2 run shogi_engine shogi_usi
  python3 -m shogi_engine.usi_main
"""
import sys
import threading

from .core import MATE, MATE_THRESHOLD, Engine, GameState, Board, position_from, usi
from .weights import default_weights_path, load_evaluator

_out_lock = threading.Lock()


def out(line):
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def score_str(score):
    if score is None:
        return "cp 0"
    if abs(score) >= MATE_THRESHOLD:
        plies = MATE - abs(score)
        return "mate %s%d" % ("" if score > 0 else "-", plies)
    return "cp %d" % score


def think_time(args, side):
    """go コマンドの引数から、この1手に使う秒数を決める"""
    if "movetime" in args:
        return args["movetime"] / 1000.0
    if "infinite" in args:
        return 1e9
    rest = args.get("btime" if side > 0 else "wtime", 0)
    inc = args.get("binc" if side > 0 else "winc", 0)
    byo = args.get("byoyomi", 0)
    if not (rest or inc or byo):
        return 3.0
    ms = rest / 40 + inc * 0.8 + max(0, byo - 300)
    ms = min(ms, max(rest + byo + inc - 500, 100))
    return max(ms, 100) / 1000.0


def parse_go(tokens):
    args, i = {}, 0
    while i < len(tokens):
        k = tokens[i]
        if k in ("infinite", "ponder"):
            args[k] = True
            i += 1
        elif i + 1 < len(tokens):
            try:
                args[k] = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        else:
            i += 1
    return args


def main():
    options = {"WeightsPath": default_weights_path(), "Noise": 0}
    engine = Engine(None)
    game = GameState(Board.from_sfen("startpos"))
    worker = None

    def search(args):
        def on_iter(r):
            out("info depth %d score %s nodes %d time %d pv %s" % (
                r.depth, score_str(r.score), r.nodes, int(r.elapsed * 1000), " ".join(usi(m) for m in r.pv)))
        r = engine.think(game.board, think_time(args, game.board.side), args.get("depth", 64),
                         int(options["Noise"]), seen=game.rep.keys(), on_iter=on_iter)
        out("bestmove %s" % (usi(r.move) if r.move else "resign"))

    def wait_search():
        nonlocal worker
        if worker is not None:
            engine.stop = True
            worker.join()
            worker = None

    for raw in sys.stdin:
        tok = raw.split()
        if not tok:
            continue
        cmd = tok[0]
        if cmd == "usi":
            out("id name shogi_engine (alpha-beta + NNUE)")
            out("id author kageyama-sha3")
            out("option name WeightsPath type string default %s" % (options["WeightsPath"] or "<empty>"))
            out("option name Noise type spin default 0 min 0 max 1000")
            out("usiok")
        elif cmd == "setoption" and "name" in tok:
            name = tok[tok.index("name") + 1]
            value = " ".join(tok[tok.index("value") + 1:]) if "value" in tok else ""
            options[name] = "" if value == "<empty>" else value
        elif cmd == "isready":
            model, msg = load_evaluator(options["WeightsPath"])
            out("info string " + msg)
            engine = Engine(model)
            out("readyok")
        elif cmd == "usinewgame":
            engine.new_game()
        elif cmd == "position":
            wait_search()
            pos = "startpos"
            moves = []
            if len(tok) > 1 and tok[1] == "sfen":
                end = tok.index("moves") if "moves" in tok else len(tok)
                pos = " ".join(tok[2:end])
            if "moves" in tok:
                moves = tok[tok.index("moves") + 1:]
            try:
                game = position_from(pos, moves)
            except (ValueError, KeyError) as e:
                out("info string 局面を作れません: %s" % e)
        elif cmd == "go":
            wait_search()
            worker = threading.Thread(target=search, args=(parse_go(tok[1:]),), daemon=True)
            worker.start()
        elif cmd == "stop":
            wait_search()
        elif cmd == "quit":
            wait_search()
            break


if __name__ == "__main__":
    main()
