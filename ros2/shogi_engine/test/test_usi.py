"""USIエンジンとして対話できるかのテスト（ROSなしで実行できる）。"""
import os
import subprocess
import sys

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_usi(commands, timeout=60):
    env = dict(os.environ, PYTHONPATH=PKG_DIR + os.pathsep + os.environ.get("PYTHONPATH", ""))
    p = subprocess.run([sys.executable, "-m", "shogi_engine.usi_main"], input="\n".join(commands) + "\n",
                       capture_output=True, text=True, timeout=timeout, env=env, cwd=PKG_DIR)
    return p.stdout.splitlines()


def test_usi_handshake_and_bestmove():
    lines = run_usi(["usi", "isready", "usinewgame", "position startpos moves 7g7f 3c3d",
                     "go btime 0 wtime 0 byoyomi 1000", "quit"])
    assert "usiok" in lines and "readyok" in lines
    best = [ln for ln in lines if ln.startswith("bestmove")]
    assert len(best) == 1 and len(best[0].split()[1]) >= 4


def test_usi_resign_when_mated():
    # 後手玉が詰んでいる局面（後手番）
    lines = run_usi(["usi", "isready", "position sfen 7nk/7G1/7G1/9/9/9/9/9/K8 w - 1", "go movetime 200", "quit"])
    assert "bestmove resign" in lines
