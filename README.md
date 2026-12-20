# Ctrl-Z ｜ 将棋AIと対局するロボット

Ctrl-Z は、PCの画面に将棋盤を表示してAIと対局できるプログラムです。カメラやロボットがなくても、Python と NumPy だけで一局指せます。学習済みの評価ファイルを同梱しています。

実物の盤で遊ぶ場合は、カメラが駒の配置を読み取り、AIが次の手を選びます。ロボットアーム CRANE-X7 が磁石で駒を持ち上げ、指し手を盤上に再現します。

## まずはPCで一手指す

1. ZIPをすべて展開します。中の **play.py と README.md が並んでいるフォルダ** を開いてください。
2. Python 3.12 を用意します。未導入なら [Python の配布ページ](https://www.python.org/downloads/) から入手できます。
3. そのフォルダでターミナルを開きます。Windows ではエクスプローラーのアドレス欄に `powershell` と入力して Enter を押すと開けます。
4. 次のうち、自分のOSの手順を上から1行ずつ実行します。最初の2行で、このフォルダ専用のPython環境を準備します。初回のインストールにはインターネット接続が必要です。

**Windows（PowerShell）**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe play.py --level 1
```

**macOS / Linux（ターミナル）**

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python play.py --level 1
```

**次回からは最後の1行だけ** で起動できます。盤が表示されたら、半角で `7776` と入力して Enter を押します。先手の７七の歩が７六に進み、後手のAIが一手返せば成功です。同じ手を `76歩` や `7g7f` と入力しても指せます。

### 対局中にできること

| 入力 | 動作 |
|---|---|
| `moves` | 今指せる手の一覧を見る |
| `hint` | AIに候補を聞く |
| `undo` | 手を戻す |
| `level 2` | 中級に変更する。強さは1〜4 |
| `save game1` | 起動したフォルダに game1.kif を保存する。別の対局には別名を使う |
| `help` / `q` | 操作一覧を表示する / 終了する |

起動コマンドの末尾の `--level 1` を変えると、遊び方を選べます。

| 末尾に指定するもの | 遊び方 |
|---|---|
| `--side gote --level 1` | 後手で始める |
| `--pvp` | 1台のPCで人間同士が交互に指す |
| `--watch --time 1` | AI同士の対局を観戦する。思考時間は1手あたり約1秒 |

### 起動できないとき

- **python が見つからない**　Windows では `py -3.12 --version` が通れば、最初の行を `py -3.12 -m venv .venv` に変更できます。
- **play.py が見つからない**　`ls` でファイル一覧を確認し、play.py が見えるフォルダで実行してください。
- **No module named numpy**　上の2行目をもう一度実行し、3行目でも同じ .venv の Python を使ってください。
- **色や記号が乱れる**　起動コマンドの最後に ` --no-color` を追加し、日本語を表示できる等幅フォントを選んでください。

## ロボットやAIを試す

初めてロボットを扱う場合は、まず Gazebo で画面上の動きを確認してください。PC版の play.py は実機に指令を送りません。ROS 2 の対局ノードは接続中のアームに指し手を送ります。

| 目的 | 読む場所 |
|---|---|
| ROS 2 の準備、C++版のビルド、将棋AIの学習 | [ROS 2 と将棋エンジン](ros2/README.md) |
| 仮想のアームを動かす | [Gazebo シミュレーション](ros2/ctrlz_sim/README.md) |
| カメラで盤面を読む | [盤面認識](ros2/shogi_board_recognizer_ros/README.md) |
| 実物のアームと磁石を使う | [実機の準備と起動](ros2/syogi_con_pk/README.md)・[磁石リフト](ros2/magnet_lift/README.md) |
| 駒の認識を別の方式で試す | [YOLO の学習例](tools/vision/README.md) |

## 改造するときの案内

| 場所 | 役割 |
|---|---|
| [play.py](play.py) | PC版の起動。対局画面や難易度は [cli.py](ros2/shogi_engine/shogi_engine/cli.py) にあります |
| [ros2/](ros2/) | 本体。ルールと探索は [core](ros2/shogi_engine/shogi_engine/core/)、ROS 2 の思考設定は [engine.yaml](ros2/shogi_engine/config/engine.yaml) |
| [cad/](cad/) | 盤・駒・アーム先端の設計データ。シミュレーション用の形状は [meshes](ros2/ctrlz_sim/meshes/) にあります |
| [tools/](tools/) | STLの寸法確認、アーム診断、画像学習の補助ツール。arm 内は実機用です |
| [legacy/](legacy/) | 以前のデモ。通常の起動・ビルドには不要です |

例えば初級の思考時間を変えるには、cli.py の `LEVELS` で `1` の `limit`（秒）を編集し、初級で起動し直します。対局中の `level 1` でも同じ設定が使われます。`--time` を指定した場合はそちらが優先されます。

### 変更後のテスト

Ctrl-Z 直下で実行します。Windows は次の例、macOS / Linux は `.\.venv\Scripts\python.exe` を `./.venv/bin/python` に置き換えます。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q -rs
```

将棋エンジン、仮想盤の配置、疑似サーボでの磁石リフト制御を確認します。C++版をビルドしていない場合、該当テストは skipped と表示されます。カメラや実機の動作は各手順で別に確認してください。

### 旧版から移る方へ

旧 `syogi_ros2/` は `ros2/`、その中の `shogi_play.py` は直下の `play.py` に移動しました。ROS 2 のパッケージ名は従来どおりです。`shogi_interfaces` はAIへの問い合わせ、`syogi_interfaces` は盤面とアームの通信に使います。以前のビルド結果には古いパスが残るため、新しいワークスペースでビルドしてください。

旧 model と model/3dmodel は cad に統合しました。arm_test.py は tools/arm/move_arm.py、arm_nodes の寸法確認は tools/stl_size.py、画像学習は tools/vision、plumbing/demo_shogi_ai は legacy に移動しました。KRS-3300 のサーボCADは配布元の条件により同梱していません。
