# 評価関数ファイルの置き場所

`training/train.py` で作った `nnue.npz` をここに置いて `colcon build` すると、
エンジンが起動時に自動で読み込みます（`share/shogi_engine/weights/nnue.npz` にインストールされます）。

ファイルがなければ手書きの評価関数で動きます。
置かずに、起動時に `weights_path:=/path/to/nnue.npz` で指定することもできます。

同梱の `nnue.npz` は第8世代（C++版エンジンの自己対局ループで作った評価関数）です。
C++版で、手書きの評価関数に対して +319、第3世代に対して +158（1手0.2秒, 400局）。
