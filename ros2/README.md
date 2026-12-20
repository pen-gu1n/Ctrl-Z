# 将棋AI と アームのシミュレーション（ros2）

将棋AIを ROS 2 のアクションサーバとして使えるようにしたパッケージ群です。
探索は C++ 版（USIエンジン）、評価関数は NNUE で、GPUなしのCPUだけで動きます。
C++版が見つからないときは、Python版の探索で動きます（標準ライブラリ + numpy）。

```
 [play ノード] ──Goal: 局面──▶ [engine_node] ──USI──▶ [shogi_cengine]  C++: α-β探索 + NNUE
  ターミナルで対局  ◀─Feedback: 読みの途中経過─     （なければ Python版の探索 + NNUE(numpy)）
                   ◀─Result: 最善手───────  ──▶ shogi/bestmove
```

| パッケージ | 種類 | 中身 |
|---|---|---|
| `shogi_interfaces` | ament_cmake | アクション `Think.action`（局面を送ると最善手を返す） |
| `shogi_cengine` | ament_cmake (C++17) | C++版エンジン（USI）。ROSなしでも cmake だけでビルドできる |
| `shogi_engine` | ament_python | ROSノード、Python版エンジン（`shogi_engine/core`, ROS非依存）、C++版の呼び出し（`cengine.py`） |
| `syogi_interfaces` | ament_cmake | チーム共通のメッセージ `ToArm`（アームへの指し手）, `BoardObservation`（盤面認識の結果） |
| `ctrlz_sim` | ament_python | CRANE-X7 + Ctrl-Z エンドエフェクタの Gazebo シミュレーション |
| `shogi_board_recognizer_ros` | ament_python | 盤面認識。カメラ画像（D435 など）から盤面を認識して `shogi/board_observation` に配信する（PyTorch が必要。`shogi_board_recognizer_ros/README.md`） |
| [syogi_con_pk](syogi_con_pk/README.md) | ament_python | 実機の起動・アーム制御・校正 |
| [magnet_lift](magnet_lift/README.md) | ament_python | 磁石リフト制御 |
| `syogi_publisher` | ament_python | 外部 CLI との橋渡し（通常の対局では不要） |
| `training/` | スクリプト | 教師データ生成・学習・強さ比較（ROSパッケージではない） |

## 強さ（元プロジェクトの測定記録）

同じCPUで、先後を入れ替えて対局させた結果です（`training/match.py`、序盤4〜10手はランダム）。

| 対局 | 条件 | 結果 | レート差 |
|---|---|---|---|
| Python版（改良後） vs Python版（改良前） | 1手0.3秒, 100局 | 62勝32敗6分 | +108 |
| C++版 vs Python版（改良後） | 1手0.3秒, 60局 | 59勝0敗1分 | +830 |
| C++版 NNUE（第1世代） vs C++版 手書き評価 | 1手0.2秒, 200局 | 97勝100敗3分 | −5 |
| C++版 NNUE（第1世代） vs C++版 手書き評価 | 1手3万局面, 200局 | 107勝91敗2分 | +28 |
| C++版 NNUE（第2世代） vs C++版 手書き評価 | 1手0.2秒, 200局 | 125勝74敗1分 | +91 |
| C++版 NNUE（第2世代） vs C++版 NNUE（第1世代） | 1手0.2秒, 200局 | 129勝66敗5分 | +113 |
| C++版 NNUE（第3世代） vs C++版 手書き評価 | 1手0.2秒, 200局 | 134勝64敗2分 | +127 |
| C++版 NNUE（第3世代） vs C++版 NNUE（第2世代） | 1手0.2秒, 200局 | 116勝80敗4分 | +63 |
| **C++版 NNUE（第8世代, 同梱）** vs C++版 手書き評価 | 1手0.2秒, 400局 | 345勝55敗0分 | **+319** |
| C++版 NNUE（第8世代） vs C++版 NNUE（第3世代） | 1手0.2秒, 400局 | 283勝113敗4分 | +158 |
| C++版 NNUE（第8世代） vs C++版 NNUE（第5世代） | 1手0.2秒, 400局 | 255勝142敗3分 | +101 |

第4〜8世代の、1つ前の世代との対局（1手0.2秒, 200局）: +65, +33, +12, +16, +3。
1世代ごとの差は小さくなっていますが、離れた世代同士で比べると積み上げで強くなっています。

- 第1世代: 手書き評価の C++版を教師にした約270万局面（取り合いの局面を除くと約210万）で学習
- 第2世代: 第1世代の NNUE を教師にした約290万局面を足して、合計約560万局面で学習
- 第3世代: 第2世代の NNUE を教師にした約295万局面を足して、合計約855万局面（取り合いを除くと約625万）で学習
- 第4〜8世代: `training/selfplay_loop.sh 4 8` で自動実行。各世代、一番強い評価関数を教師に約290万局面を作り、直近3世代分で学習
- 同梱の評価関数（`shogi_engine/weights/nnue.npz`）は第8世代です。起動するとこれを読み込みます。

C++版の探索: PVS + 置換表、アスピレーション、ヌルムーブ・Reverse Futility・Futility・LMP・SEE枝刈り、LMR、
キラー・カウンタームーブ・履歴による手の並べ替え、王手延長、千日手・連続王手の千日手の判定、Lazy SMP（複数スレッド）。
速さは1スレッドで約200万局面/秒（手書き評価）、約120万局面/秒（NNUE, AVX2）。

## ロボットアームのシミュレーション

AIの指し手を `to_arm`（`syogi_interfaces/msg/ToArm`）で配信し、CRANE-X7 が Gazebo の中で駒を動かす。
使い方は `ctrlz_sim/README.md`。

## インストールとビルド

ROS 2 Jazzy（Ubuntu 24.04）を使います。まだ入っていなければ、sudo できるユーザーで次を実行します。

```bash
bash scripts/install_ros2_jazzy.sh     # ros-jazzy-ros-base, colcon, rosdep などを apt で入れる
```

この配布版を使う場合は、ホームに `mkdir -p ~/ctrlz_ws/src` で作業場所を作り、展開した **Ctrl-Z フォルダごと** その中に置きます。前のインストールスクリプトの実行場所は `Ctrl-Z/ros2` です。

### AI だけを ROS 2 から使う

```bash
cd ~/ctrlz_ws
source /opt/ros/jazzy/setup.bash
rosdep update
rosdep install --from-paths src/Ctrl-Z/ros2/{shogi_interfaces,syogi_interfaces,shogi_cengine,shogi_engine} --ignore-src -y
colcon build --symlink-install --packages-up-to shogi_engine
source install/setup.bash
```

### シミュレーション・実機用の追加ソース

```bash
cd ~/ctrlz_ws/src
git clone -b jazzy https://github.com/rt-net/crane_x7_ros.git
git clone -b jazzy https://github.com/rt-net/crane_x7_description.git
```

ここからは [Gazebo](ctrlz_sim/README.md) または [実機](syogi_con_pk/README.md) の手順で依存関係を入れてビルドします。

C++版は `-march=native`（このCPU向けの最適化）でビルドされます。別のパソコンにコピーして使うなら
`--cmake-args -DSHOGI_NATIVE=OFF` を付けます。

以下のコマンドのパス（`shogi_cengine/...`, `training/...` など）は、このディレクトリ（`Ctrl-Z/ros2`）から見たものです。

### ROSなしで使う

```bash
cmake -S shogi_cengine -B shogi_cengine/build -DCMAKE_BUILD_TYPE=Release
cmake --build shogi_cengine/build -j
shogi_cengine/build/shogi_cengine          # USIエンジンとして起動
```

## ROS 2 で対局する

両方の端末で `cd ~/ctrlz_ws && source install/setup.bash` を実行し、それぞれの端末で以下の候補から **1 行だけ** 実行します。実機の制御ノードを起動している場合は指し手が送信されます。

```bash
# ターミナル1: エンジンを起動
ros2 launch shogi_engine engine.launch.py                    # C++版（なければPython版）
ros2 launch shogi_engine engine.launch.py backend:=python     # Python版を使う

# ターミナル2: 対局する（76歩 / 7776 / 7g7f などで入力。help でコマンド一覧）
ros2 run shogi_engine play
ros2 run shogi_engine play --side gote --time 5000
```

### ターミナルで対局する（ROSなしでも動く）

展開先の `Ctrl-Z/ros2` から実行します。Python 環境の準備は[トップの README](../README.md)を参照してください。

```bash
python3 ../play.py                      # 先手で対局（中級: 1手3秒）
python3 ../play.py --side gote --level 3
python3 ../play.py --time 8             # 1手あたりの思考時間（強さ設定より優先）
python3 ../play.py --watch --time 1     # AI同士の対局を観戦
python3 ../play.py --pvp                # 人間同士
python3 ../play.py --sfen "7nk/9/7G1/9/9/9/9/9/K8 b P 1"   # 好きな局面から
ros2 run shogi_engine shogi_play           # ROS 2 でインストールした場合
```

- AIは C++版エンジン + 同梱のNNUE（なければ Python版の探索 + 同じNNUE。`--backend python` で選べる）
- 指し手の入力: `76歩` `７六歩` `同歩` `55角打` `22角成` `23銀不成` / `7776` `8822+` `2324=` / `7g7f` `8h2b+` `P*5e`
- コマンド: `help` `moves` `hint` `undo`（待った） `kifu` `board` `sfen` `save 名前`（KIF保存） `level N` `resign` `quit`
- 指せない手には理由を表示します（二歩・打ち歩詰め・行き所のない駒・王手放置・同じマスへ動ける駒が複数 など）
- その他のオプション: `--clear`（毎手描き直す） `--no-color` `--threads N` `--weights 評価関数.npz` `--max-moves N`（既定512手で持将棋）

ROSの `play` ノード（`ros2 run shogi_engine play`）は、同じ操作を `shogi/think` アクション経由で行います。

アクションを直接呼ぶこともできます。

```bash
ros2 action send_goal --feedback /shogi/think shogi_interfaces/action/Think \
  "{position: startpos, moves: ['7g7f', '3c3d'], time_ms: 3000}"
```

WSL2 で `ros2 action send_goal` や `ros2 action list` が止まったままになるときは、次を試してください。

```bash
ros2 daemon stop; ros2 daemon start
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST   # 同じパソコンの中だけで探す
```

### インターフェース

| 名前 | 型 | 内容 |
|---|---|---|
| `shogi/think` | Action `shogi_interfaces/action/Think` | Goal: `position`（`startpos` かSFEN）, `moves`（USI）, `time_ms`, `max_depth`<br>Feedback: 深さ・評価値・局面数・読み筋<br>Result: `bestmove`（USI, 指せる手がなければ `resign`）, `score_cp`, `pv` |
| `shogi/bestmove` | Topic `std_msgs/String` | エンジンが決めた指し手（USI） |
| `shogi/position` | Topic `std_msgs/String` | `play` ノードが配信する現在の局面（SFEN） |
| `to_arm` | Topic `syogi_interfaces/msg/ToArm` | `play` ノードが配信する、AIの指し手（ロボットアーム用）。x=筋, y=段（1〜9）<br>`naruka`（成るなら1）, `utigoma`（打ち駒 0:なし 1:歩 2:香 3:桂 4:銀 5:金 6:角 7:飛）, `take`（取る駒 0:なし 1〜7 は utigoma と同じ番号。成駒は成る前の種類）, `pick_x`/`pick_y`（移動前。打ち駒なら0）, `place_x`/`place_y`（移動後）<br>型はチーム共通の `syogi_interfaces` |
| `shogi/board_observation` | Topic `syogi_interfaces/msg/BoardObservation` | 盤面認識の結果（`valid`, `board_sfen`＝盤の部分だけのSFEN, マスごとの `confidence`, `message`）。`play --vision` が受け取って人間の指し手を決める。実機では `shogi_board_recognizer_ros`、シミュレーションでは `ctrlz_piece_sim` が配信する |
| `/ctrlz/arm_busy` | Topic `std_msgs/Bool`（TRANSIENT_LOCAL） | アームが動いている間 true。`play --vision` はこの間の認識結果を使わない |

### パラメータ（`config/engine.yaml`）

| 名前 | 既定値 | 内容 |
|---|---|---|
| `backend` | `auto` | `auto`（C++版があれば使う）/ `cpp` / `python` |
| `cengine_path` | `""` | C++版の実行ファイル（空なら自動で探す。環境変数 `SHOGI_CENGINE` でも指定可） |
| `weights_path` | `""` | 評価関数（.npz）。空なら `share/shogi_engine/weights/nnue.npz`、それもなければ手書きの評価関数 |
| `hash_mb` | 256 | 置換表の大きさ（C++版） |
| `threads` | 1 | 探索スレッド数（C++版, Lazy SMP） |
| `default_time_ms` | 3000 | Goal の `time_ms` が0のときの思考時間 |
| `max_depth` | 0 | 探索深さの上限（0なら制限なし） |
| `noise` | 0 | 評価値に加える乱数の幅（手を散らしたいとき） |

### 将棋GUIで使う（USIエンジン）

`shogi_cengine`（`install/shogi_cengine/lib/shogi_cengine/shogi_cengine`）はそのままUSIエンジンなので、
ShogiGUIや将棋所に登録できます。USIオプション: `EvalFile`（= `WeightsPath`）, `USI_Hash`, `Threads`,
`NetworkDelay`, `Noise`, `Mate1`。Python版は `ros2 run shogi_engine shogi_usi` です。
デバッグ用に `perft N`, `d`（局面のSFEN）, `eval`, `bench [深さ]` のコマンドもあります。

## 評価関数の学習（CPUだけでできる）

`training/` のスクリプトはROSなしで動きます（Python 3.10以降, `pip install -r training/requirements.txt`）。
CPU版の PyTorch で十分です（200万局面で1エポック10〜20秒）。

### 1. 教師データを作る

教師エンジンに自己対局させ、局面・探索した評価値・勝敗・最善手を記録します。
C++版を教師にすると、20コアで1時間に200万〜300万局面ほど作れます。

```bash
python3 training/gen_data.py --out data/gen1/g.tsv --games 40000 --workers 19 \
  --engine shogi_cengine/build/shogi_cengine --nodes 30000
```

- `--workers` の数だけ教師を並列に動かします（コア数 − 1 くらい）。
- `--nodes` は1手あたりの探索局面数です（`--depth` で深さを指定することもできます）。
- やねうら王など別のUSIエンジンも教師にできます（`--usi-option NAME=VALUE` でオプションを渡す。定跡は切る）。

### 2. 学習する

```bash
python3 training/train.py "data/gen1/*.tsv" --out nets/gen1.npz --cache data/gen1/cache.npz --epochs 25 --device cpu
```

- 目標値は `λ × sigmoid(教師の評価値 / 600) + (1 − λ) × 勝敗`（`--lam`, 既定0.8）です。
- 最善手が駒を取る手の局面（取り合いの途中で、評価値が当てにならない）は使いません（`--keep-captures` で使う）。
- `val` の損失が `下限` に近づくほど、教師の判断をよく再現できています。
- 最後に、PyTorchの出力とエンジン側（numpy）の推論が一致するかを確かめて表示します。

### 3. 強さを比べる

```bash
E=$PWD/shogi_cengine/build/shogi_cengine
python3 training/match.py --a "usi:$E" --a-opt WeightsPath=$PWD/nets/gen1.npz --b "usi:$E" --games 200 --time 0.2
python3 training/match.py ... --nodes 30000      # 探索局面数を揃えて、評価関数だけの差を見る
```

### 4. 繰り返す（自己対局ループ）

強くなった評価関数を教師にして、次の世代のデータを作ります。

```bash
python3 training/gen_data.py --out data/gen2/g.tsv --games 30000 --workers 19 \
  --engine shogi_cengine/build/shogi_cengine --usi-option WeightsPath=$PWD/nets/gen1.npz --nodes 30000
python3 training/train.py "data/gen*/*.tsv" --out nets/gen2.npz --epochs 25 --device cpu
```

自動で何世代も繰り返すときは `training/selfplay_loop.sh 開始世代 終了世代`（1世代あたり約2時間10分。
直近3世代分で学習し、それまでで一番強い評価関数に勝ち越したら教師を入れ替える。経過は `nets/loop.log`）。

### 5. 使う

```bash
ros2 launch shogi_engine engine.launch.py weights_path:=$HOME/nnue.npz   # 起動時に指定
# または shogi_engine/weights/nnue.npz に置いて colcon build（以後は自動で読み込む）
```

## 評価関数の仕組み

- 入力: 手番側・相手側それぞれから見た「駒の種類×位置」と「持ち駒の枚数」（2344次元、常に40個だけが1）
- ネット: 2344 → 256（両視点で共有）→ [手番側 | 相手側] 512 → 32 → 32 → 1（ClippedReLU）
- パラメータ数: 約62万（ファイル約2.4MB）。Python版とC++版は同じ .npz を読み、同じ値を返します。
- 第1層の出力（アキュムレータ）は、指し手で変わった特徴の重みだけを足し引きして更新します。
- 出力は勝率のロジットで、評価値（点）= 出力 × 600 です。

## テスト

ROS を使わないテストは[トップの README](../README.md)を参照してください。ROS 2 でビルドした後は次のように確認します。

```bash
cd ~/ctrlz_ws
source install/setup.bash
colcon test --packages-select shogi_engine
colcon test-result --verbose
```

パッケージごとのライセンス表記は各 `package.xml` を確認してください。
