# shogi_board_recognizer_ros

将棋盤（白い3Dプリント盤 syougiban.stl）を撮ったカメラ画像から盤面を認識し、
`shogi/board_observation`（`syogi_interfaces/msg/BoardObservation`）に配信する ROS 2 ノード。
認識の中身は Windows 版 `shogi_board_recognizer` と同じ（盤検出 → 射影変換 → ResNet18 で 29 クラス分類、180° TTA）。

## ノード

```
ros2 run shogi_board_recognizer_ros board_recognizer
ros2 run shogi_board_recognizer_ros board_recognizer --ros-args -p rotate_180:=true -p publish_debug:=true
ros2 launch shogi_board_recognizer_ros board_recognizer.launch.py rotate_180:=true device:=cpu
```

| 種類 | 名前 | 型・既定値 | 内容 |
| --- | --- | --- | --- |
| 入力 | `image_topic` の値（既定 `/image_raw`） | `sensor_msgs/Image` | bgr8 / rgb8 / bgra8 / rgba8 / mono8 / yuv422_yuy2 に対応。QoS は best effort・深さ1（reliable のカメラとも接続できる） |
| 出力 | `shogi/board_observation` | `syogi_interfaces/BoardObservation` | 1枚処理するごとに1回 |
| 出力 | `shogi/board_debug` | `sensor_msgs/Image`（bgr8） | 確認用画像（左: カメラ画像と盤の枠、右: 真上視点と認識結果）。`publish_debug` が true のときだけ |
| パラメータ | `image_topic` | string, `/image_raw` | 購読する画像トピック |
| パラメータ | `rotate_180` | bool, false | true なら画像を 180° 回してから認識（カメラが後手側のとき） |
| パラメータ | `max_rate` | double, 2.0 | 1秒あたりの最大処理回数。間に届いた画像は捨て、最新の1枚だけ処理 |
| パラメータ | `model_path` | string, 空 | 空なら同梱の `models/model.pt` |
| パラメータ | `device` | string, `cuda` | `cuda` / `cpu`。cuda が使えないときは警告を出して自動で cpu |
| パラメータ | `publish_debug` | bool, false | 確認用画像を出すか |
| パラメータ | `image_file` | string, 空 | 空でなければ、この写真を1回認識して配信し終了（テスト用）。受信側が見つかるまで最大3秒待ってから配信し、盤面図をログに出す |
| パラメータ | `frame_id` | string, 空 | 空でなければ header.frame_id をこの値に置き換える |
| パラメータ | `print_board` | bool, false | 認識するたびに盤面図をログに出す |

### BoardObservation の中身

- `header`: 元の画像の header をそのまま（stamp も frame_id も）
- `valid`: 認識できたら true
- `board_sfen`: 盤面部分だけの SFEN（先手大文字・後手小文字・成駒は `+`、王将/玉将はどちらも K）。valid=false なら空文字
- `confidence[81]`: マス番号 i の筋・段は「段 = i ÷ 9 の商 + 1、筋 = 9 − 余り」。駒のあるマスは選ばれたクラスの確率、空きマスは「駒なし」クラスの確率（どちらも 180° TTA の平均）。valid=false なら全部 0
  - 学習時に label smoothing（0.05）を使っているため、確信度は最大でも **約 0.95**。しきい値はこれを前提に決めること
- `message`: valid=false の理由
- `play --vision`（shogi_engine）の `BoardWatcher` は、81マスのどれかの確信度が 0.5 未満の結果を使わない。
  samples 86枚では、81マスの確信度の最小値は 0.89（中央値 0.95）だった

### valid=false になるとき（message の例）

| 状況 | message |
| --- | --- |
| 画像が空・壊れている・未対応の形式 | `画像が読めません` |
| 盤が見つからない（白い四角形がない・小さすぎる・形がおかしい） | `盤が見つかりません` |
| 盤の一部が画像の外 | `盤が画像の右にはみ出しています`（上・下・左・右、複数なら「上・右」）。向きはカメラ画像（回転前）での向き |
| 盤の縁に手などが乗って輪郭が四角形にならない | `盤の縁に手やアームなどがかぶっています（盤の輪郭が四角形になりません）` |
| 盤の外から指・手が入り込んでいる | `盤の上に手やアームなどがかぶっています（盤の外から入り込んだ塊）` |
| 盤の上に盤でも駒でもない物（暗い物・色の違う物） | `盤の上に手やアームなどがかぶっています（盤・駒以外の物）` |
| 駒より大きな駒色の塊（手のひら） | `盤の上に手やアームなどがかぶっています（駒より大きな塊）` |

※ 盤の外枠だけが画像の端にかかっていても、9×9 の罫線が予定どおりの位置に見えていれば（ずれがマス幅の 10% 未満）認識を続ける。

### 座標・向き

- 画像の上が一段目、右が１筋。画像上で上を向いている駒が先手。
- `rotate_180:=true` では盤の検出より前に画像を 180° 回すので、カメラが後手側（ロボット側）でも同じ筋・段・先後で出る。

## RealSense D435 で使う

D435（realsense2_camera）のカラー画像は `/camera/camera/color/image_raw`（rgb8）。

```bash
# カメラ（例: 1920x1080, 15fps。盤の認識にはカラー画像だけあればよい）
ros2 launch realsense2_camera rs_launch.py rgb_camera.color_profile:=1920x1080x15 enable_depth:=false
# 認識ノード
ros2 launch shogi_board_recognizer_ros board_recognizer.launch.py image_topic:=/camera/camera/color/image_raw rotate_180:=true
```

- 画像の大きさ: samples を横 1920 / 1280 / 960 px に縮小して試し、どれも 86/86 盤面一致・733/733 駒だった。
  横 960 px で盤の高さは画像の 7〜8 割（約 600 px）。盤がこれくらい以上の大きさで写っていれば足りる見込み。
- 写る範囲: D435 のカラーの画角は横 69°・縦 42° 程度なので、盤（約 33×36 cm）を縦向きに全部入れるには、
  盤の真上なら盤からおよそ 50 cm 以上離す必要がある（姿勢によって変わる。`publish_debug:=true` で確認するとよい）。
- アームに付けたカメラで撮るときの注意:
  - 盤を撮るときのアームの姿勢（撮影姿勢）を決めておく。認識結果を使うのはアームが止まっているときだけ（`/ctrlz/arm_busy` で判定、対局側の担当）。
  - 画像の上下が、盤の「ロボット側 ↔ 人間側」の向きに合うようにする。画像の上がロボット側（後手側）なら `rotate_180:=false`、
    画像の上が人間側なら `rotate_180:=true`。盤が画像の中で 90° 回って写る姿勢（手首の向き）は非対応。
  - 斜めから撮ると、駒の厚みで隣のマスにはみ出して写る。できるだけ真上に近い角度で撮る。
  - 実際の D435 の画像ではまだ試していない（照明・ピント・自動露出の影響は未確認）。最初は `publish_debug:=true` で確認用画像を見ながら調整する。

## インストール（WSL2 Ubuntu 24.04 + ROS 2 Jazzy）

ワークスペースの作り方は `ros2/README.md`（`~/ctrlz_ws/src/Ctrl-Z`）と同じ。追加で PyTorch がいる。

```bash
# 1. 依存パッケージ（rosdep install でも入る）
sudo apt install python3-venv python3-opencv python3-pil python3-numpy

# 2. PyTorch を仮想環境に入れ、ROS の python から見えるようにする
python3 -m venv --system-site-packages ~/venvs/shogi
~/venvs/shogi/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128   # GPU（RTX 50 系）
#   GPU を使わないなら: --index-url https://download.pytorch.org/whl/cpu
~/venvs/shogi/bin/pip install "numpy<2"     # Ubuntu の cv2 が numpy 1.x 向けのため
~/venvs/shogi/bin/python -m pip install pyrealsense2
# 使う端末ごとに実行（Jazzy / Python 3.12）
export PYTHONPATH=~/venvs/shogi/lib/python3.12/site-packages:$PYTHONPATH

# 3. ビルド（いつもの手順）
cd ~/ctrlz_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-select syogi_interfaces shogi_board_recognizer_ros
source install/setup.bash

# 4. 確認
python3 -c "import torch; print(torch.cuda.is_available())"    # WSL2 で GPU が使えれば True
ros2 interface show syogi_interfaces/msg/BoardObservation
```

## 受け入れテスト

```bash
# (1) 写真で精度・180°回転・valid=false を確かめる（ROS の通信なし）
ros2 run shogi_board_recognizer_ros check_samples --samples <samples フォルダ> --gt src/Ctrl-Z/ros2/shogi_board_recognizer_ros/test/data/gt.json --rotate --invalid

# (2) image_file モード
ros2 topic echo /shogi/board_observation syogi_interfaces/msg/BoardObservation &
ros2 run shogi_board_recognizer_ros board_recognizer --ros-args -p image_file:=<samples>/3449.jpg

# (3) 画像を 10 枚/秒で送って、配信の速さ・最新の画像か・正解かを確かめる（別端末でノードを起動しておく）
ros2 run shogi_board_recognizer_ros pipeline_check --samples <samples> --gt <gt.json> --fps 10 --seconds 30 --max-rate 2.0
ros2 run shogi_board_recognizer_ros pipeline_check --samples <samples> --gt <gt.json> --fps 10 --seconds 15 --same   # 同じ結果が出続けるか

# (4) 単体テスト
cd src/shogi_board_recognizer_ros && python -m pytest test
```

正解データ gt.json は `test/data/gt.json` に入っている。写真（samples、86枚・約60MB）はサイズが大きいのでリポジトリには入れていない。
Windows 版 shogi_board_recognizer の `samples` フォルダを使う（WSL からは `/mnt/c/...` で見える）。

### 開発環境での結果（RoboStack の ROS 2 Jazzy、CPU 2コア、GPU なし）

| テスト | 結果 |
| --- | --- |
| colcon build（syogi_interfaces + 本パッケージ） | 成功 |
| `ros2 interface show` | 依頼書の定義と同じ |
| samples 86枚の認識 | 86/86 盤面一致、733/733 駒 |
| 180° 回した画像を rotate_180:=true で | 86/86 が回す前と同じ SFEN |
| 盤の上下左右を切った画像・盤のない画像・空の画像（回転あり/なし） | 13/13 が valid=false、理由つき |
| 手が写った写真 19 枚（盤の端が切れた写真） | 手が盤にかかっている 6 枚はかぶりとして検出（盤の端が切れているので、はみ出しとしても valid=false） |
| かぶり判定の誤検出（samples 86枚） | 0 |
| 10 枚/秒で送信、max_rate=2.0 | 21/21 が その stamp の画像の正解と一致。配信は 0.68 回/秒（CPU では処理に約 1.3 秒かかるため） |
| 10 枚/秒で送信、max_rate=0.5 | 平均 0.50 回/秒、最短間隔 約 2.0 秒、13/13 正解 |
| 同じ写真を送り続ける | 毎回同じ結果 |
| 単体テスト（マス番号・SFEN・画像変換・はみ出し方向） | 6/6 |

処理時間は CPU 2コアで 1枚 約 1.2 秒。GPU（RTX 5070 Ti）なら分類はほぼ一瞬なので、盤検出を含めて 0.5 秒以内に収まる見込み（未計測。WSL2 で `check_samples` を実行すると 1枚あたりの時間が表示される）。

## ファイル

```
shogi_board_recognizer_ros/
  node.py            ROS 2 ノード（画像の受け取り・最新1枚だけ処理・配信）
  check_samples.py   受け入れテスト（写真）
  pipeline_check.py  受け入れテスト（ROS 2 経由）
  core/
    recognizer.py    認識本体（ROS 非依存）: BoardRecognizer, かぶり判定, 確認用画像
    board.py         盤検出・射影変換・はみ出し方向・罫線の位置チェック
    pieces.py        駒色マスク・マスの切り出し
    classes.py       クラス定義
models/model.pt      分類モデル（Windows 版と同じもの）
config/board_recognizer.yaml, launch/board_recognizer.launch.py
test/                単体テスト
```

## 制限事項

- この盤と駒専用（白い盤・ピンク〜茶色の木目の駒面を色で見ている）。
- 写真はすべて同じ日・同じ場所で撮ったもの。実際のカメラ・照明・机での精度は未確認。
- かぶり判定は手（肌色）と、暗い物・色の付いた物を対象にしている。白っぽいアームや、盤の白に近い色の物は見落とす可能性がある。アームを使った写真では未確認。
- 盤が真横（90°回転）に写る置き方には対応していない（先手側・後手側・真上のどれか）。
