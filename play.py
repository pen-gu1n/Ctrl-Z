#!/usr/bin/env python3
"""ターミナルでAIと対局する（ROSなしで動く）。中身は shogi_engine/shogi_engine/cli.py。

  python3 play.py [--side sente|gote|random] [--level 1-4] [--time 秒]
                        [--watch] [--pvp] [--sfen SFEN] [--clear] [--no-color]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ros2", "shogi_engine"))

from shogi_engine.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
