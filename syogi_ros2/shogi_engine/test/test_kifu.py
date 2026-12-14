"""人間の入力の解釈（core/kifu.py）と、ターミナル対局（cli.py）のテスト。ROSなしで動く。"""
import os
import subprocess
import sys

import pytest

from shogi_engine.core import Board, usi
from shogi_engine.core.kifu import kif_text, parse_human_move
from shogi_engine.core.notation import sq_of

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse(sfen, text, last_to=-1):
    b = Board.from_sfen(sfen)
    c, err = parse_human_move(text, b, b.legal_moves(), last_to)
    return [usi(m) for m in c], err


def perft(b, d):
    if d == 0:
        return 1
    n = 0
    for m in b.legal_moves():
        b.make(m)
        n += perft(b, d - 1)
        b.unmake(m)
    return n


def test_perft_startpos():
    assert [perft(Board.from_sfen("startpos"), d) for d in (1, 2, 3)] == [30, 900, 25470]


@pytest.mark.parametrize("text", ["76歩", "７六歩", "7776", "7g7f", "▲７六歩(77)", "7六歩"])
def test_input_forms(text):
    assert parse("startpos", text) == (["7g7f"], None)


@pytest.mark.parametrize("sfen,text,word", [
    ("7nk/9/7G1/9/9/9/9/9/K8 b P 1", "12歩", "打ち歩詰め"),
    ("7nk/9/7G1/9/9/9/9/9/K8 b P 1", "P*1b", "打ち歩詰め"),
    ("4k4/9/9/9/9/9/4P4/9/4K4 b P 1", "53歩", "二歩"),
    ("4k4/9/9/9/9/9/9/9/4K4 b N 1", "52桂", "行き所のない駒"),
    ("4k4/P8/9/9/9/9/9/9/4K4 b - 1", "9291=", "行き所のない駒"),
    ("4k4/9/9/9/9/9/9/4r4/4K4 b G 1", "19金", "王手放置"),
    ("4k4/9/9/9/9/4r4/4G4/9/4K4 b - 1", "67金", "王手放置"),
    ("4k4/9/9/9/9/9/2P6/9/4K4 b - 1", "7776+", "成れません"),
    ("startpos", "P*5e", "持ち駒に歩がありません"),
    ("startpos", "88角成", "自分の駒"),
    ("4k4/9/9/9/9/9/9/9/G1G1K4 b - 1", "88金", "9988 / 7988"),
])
def test_illegal_moves_are_explained(sfen, text, word):
    moves, err = parse(sfen, text)
    assert moves == [] and word in err


def test_promotion_choice_and_same_square():
    assert parse("4k4/9/1P7/9/9/9/9/9/4K4 b - 1", "82歩") == (["8c8b+", "8c8b"], None)
    assert parse("4k4/9/1P7/9/9/9/9/9/4K4 b - 1", "82歩不成") == (["8c8b"], None)
    b = Board.from_sfen("lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 3")
    assert [usi(m) for m in parse_human_move("22角成", b, b.legal_moves(), -1)[0]] == ["8h2b+"]
    b.make([m for m in b.legal_moves() if usi(m) == "8h2b+"][0])
    assert [usi(m) for m in parse_human_move("同銀", b, b.legal_moves(), sq_of(2, 2))[0]] == ["3a2b"]


def test_kif_text():
    recs = [dict(kif="７六歩(77)", sec=3, total=3), dict(kif="３四歩(33)", sec=1, total=1)]
    t = kif_text(recs, "startpos", "あなた", "AI", (1, "投了"))
    assert "手合割：平手" in t and "   1 ７六歩(77)" in t and "   3 投了" in t and "先手の勝ち" in t
    b = Board.from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b P 1")
    t = kif_text([], b.to_sfen(), "先手", "後手", start_board=b)
    assert "先手の持駒：歩" in t and "| ・ ・ ・ ・ ・ ・ ・v桂v玉|一" in t


def run_cli(args, stdin, timeout=120):
    return subprocess.run([sys.executable, "-m", "shogi_engine.cli"] + args, input=stdin, cwd=PKG,
                          capture_output=True, text=True, timeout=timeout)


def test_cli_piped_game():
    p = run_cli(["--time", "0.2"], "76歩\nhint\nundo\nresign\n\n")
    assert p.returncode == 0, p.stderr
    assert "ヒント：" in p.stdout and "2手戻しました" in p.stdout and "投了" in p.stdout


def test_cli_rejects_uchifuzume():
    p = run_cli(["--sfen", "7nk/9/7G1/9/9/9/9/9/K8 b P 1", "--time", "0.2"], "12歩\nquit\n")
    assert p.returncode == 0 and "打ち歩詰め" in p.stdout


def test_cli_watch_reaches_the_end():
    p = run_cli(["--watch", "--time", "0.05", "--backend", "python", "--max-moves", "60"], "\n", timeout=300)
    assert p.returncode == 0, p.stderr
    assert "━━" in p.stdout.split("ターミナル将棋", 1)[1]
