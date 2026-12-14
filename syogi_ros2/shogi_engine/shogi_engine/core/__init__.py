"""ROSに依存しない将棋エンジン本体（標準ライブラリ + numpy）。

学習スクリプトやテストからは、ROSなしでこのパッケージだけを import できる。
"""
from .board import Board
from .constants import START_SFEN
from .features import FEATURE_SET, NUM_FEATURES, active_features
from .notation import GameState, move_names, parse_move, parse_usi, position_from, usi
from .search import MATE, MATE_THRESHOLD, Engine, SearchResult


def load_model(path):
    from .nnue import NNUEModel
    return NNUEModel.load(path)


__all__ = [
    "Board", "START_SFEN", "FEATURE_SET", "NUM_FEATURES", "active_features",
    "GameState", "move_names", "parse_move", "parse_usi", "position_from", "usi",
    "MATE", "MATE_THRESHOLD", "Engine", "SearchResult", "load_model",
]
