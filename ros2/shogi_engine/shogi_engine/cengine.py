"""C++版エンジン（shogi_cengine）を子プロセスとして動かす（ROSなしでも使える）。

C++版はUSIエンジンなので、標準入出力でUSIコマンドをやり取りする。
実行ファイルは次の順に探す:
  1) 引数 path / 環境変数 SHOGI_CENGINE
  2) ROS 2 でインストールされた shogi_cengine パッケージ（lib/shogi_cengine/shogi_cengine）
  3) ソースツリーの shogi_cengine/build/shogi_cengine（cmake で直接ビルドしたもの）
  4) PATH 上の shogi_cengine
"""
import os
import re
import shutil
import subprocess
import threading

_SCORE = re.compile(r"\bscore (cp|mate) ([+-]?\d+)")
MATE_CP = 30000


def find_cengine(path=""):
    cands = [path, os.environ.get("SHOGI_CENGINE", "")]
    try:
        from ament_index_python.packages import get_package_prefix
        cands.append(os.path.join(get_package_prefix("shogi_cengine"), "lib", "shogi_cengine", "shogi_cengine"))
    except Exception:
        pass
    here = os.path.dirname(os.path.abspath(__file__))
    cands.append(os.path.normpath(os.path.join(here, "..", "..", "shogi_cengine", "build", "shogi_cengine")))
    cands.append(shutil.which("shogi_cengine") or "")
    for c in cands:
        if c and os.path.isfile(os.path.expanduser(c)) and os.access(os.path.expanduser(c), os.X_OK):
            return os.path.abspath(os.path.expanduser(c))
    return ""


class ThinkResult:
    __slots__ = ("bestmove", "score_cp", "mate", "depth", "nodes", "elapsed", "pv")

    def __init__(self):
        self.bestmove, self.score_cp, self.mate = "resign", 0, False
        self.depth, self.nodes, self.elapsed, self.pv = 0, 0, 0.0, []


def parse_info(line, r=None):
    """'info depth ... score ... pv ...' を ThinkResult に読み込む。score がない行なら None。"""
    tok = line.split()
    m = _SCORE.search(line)
    if not m:
        return None
    r = r or ThinkResult()
    kind, v = m.group(1), int(m.group(2))
    if kind == "cp":
        r.score_cp, r.mate = v, False
    else:
        r.score_cp, r.mate = (MATE_CP if v > 0 or m.group(2) == "+0" else -MATE_CP), True
    for key, attr, conv in (("depth", "depth", int), ("nodes", "nodes", int), ("time", "elapsed", lambda x: int(x) / 1000.0)):
        if key in tok:
            i = tok.index(key)
            if i + 1 < len(tok):
                try:
                    setattr(r, attr, conv(tok[i + 1]))
                except ValueError:
                    pass
    if "pv" in tok:
        r.pv = tok[tok.index("pv") + 1:]
    return r


class UsiEngine:
    """USIエンジンを1つ起動して、局面ごとに考えさせる。think() は同時に1つだけ呼べる。"""

    def __init__(self, path, options=None, timeout=30.0):
        self.path = path
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._lock = threading.Lock()
        self.messages = []
        self._send("usi")
        self._wait("usiok")
        for k, v in (options or {}).items():
            self._send("setoption name %s value %s" % (k, v if v != "" else "<empty>"))
        self._send("isready")
        self._wait("readyok")

    def _send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def _wait(self, token):
        for line in self.p.stdout:
            line = line.strip()
            if line.startswith("info string "):
                self.messages.append(line[len("info string "):])
            if line == token:
                return
        raise RuntimeError("C++エンジンが %s を返さずに終了しました" % token)

    def new_game(self):
        with self._lock:
            self._send("usinewgame")

    def think(self, position="startpos", moves=(), time_ms=3000, depth=0, nodes=0, on_info=None):
        """局面を考えさせて ThinkResult を返す。on_info は深さごとに ThinkResult を受け取る。"""
        with self._lock:
            pos = position.strip() or "startpos"
            if pos.startswith("sfen "):
                pos = pos[5:]
            cmd = "position startpos" if pos == "startpos" else "position sfen " + pos
            if moves:
                cmd += " moves " + " ".join(moves)
            self._send(cmd)
            go = "go"
            if time_ms:
                go += " movetime %d" % time_ms
            if depth:
                go += " depth %d" % depth
            if nodes:
                go += " nodes %d" % nodes
            if go == "go":
                go = "go movetime 3000"
            self._send(go)
            r = ThinkResult()
            for line in self.p.stdout:
                line = line.strip()
                if line.startswith("info string "):
                    self.messages.append(line[len("info string "):])
                elif line.startswith("info"):
                    if parse_info(line, r) is not None and on_info:
                        on_info(r)
                elif line.startswith("bestmove"):
                    r.bestmove = line.split()[1]
                    return r
            raise RuntimeError("C++エンジンが bestmove を返さずに終了しました")

    def stop(self):
        """think() を別スレッドから止める（その時点の最善手が返る）"""
        try:
            self._send("stop")
        except (BrokenPipeError, ValueError):
            pass

    def close(self):
        try:
            self._send("quit")
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()
