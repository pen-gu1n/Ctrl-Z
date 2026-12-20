"""評価関数ファイルの場所を決めて読み込む（ROSノードとUSIエンジンで共通）。"""
import os

DEFAULT_NAME = "nnue.npz"


def default_weights_path():
    """パッケージの share/shogi_engine/weights/nnue.npz、なければソースの weights/nnue.npz"""
    try:
        from ament_index_python.packages import get_package_share_directory
        p = os.path.join(get_package_share_directory("shogi_engine"), "weights", DEFAULT_NAME)
        if os.path.exists(p):
            return p
    except Exception:
        pass
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "weights", DEFAULT_NAME)
    return p if os.path.exists(p) else ""


def load_evaluator(path):
    """(NNUEModelまたはNone, 説明文) を返す。path が空なら既定の場所を探す。"""
    from .core import load_model
    path = os.path.expanduser(path or default_weights_path())
    if not path:
        return None, "評価関数ファイルがないため、手書きの評価関数を使います"
    try:
        m = load_model(path)
    except Exception as e:  # ファイルが壊れている・形式が違う
        return None, "評価関数ファイル %s を読めませんでした（%s）。手書きの評価関数を使います" % (path, e)
    return m, "NNUE評価関数を読み込みました: %s（隠れ層 %d）" % (path, m.hidden)
