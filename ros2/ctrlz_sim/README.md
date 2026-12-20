# ctrlz_sim

Gazebo + MoveIt 2 で、CRANE-X7（Ctrl-Z のエンドエフェクタ付き）が将棋AIの指し手（`to_arm`）どおりに駒を動かすシミュレーション。

```
[engine_node] ◀─ shogi/think ─▶ [play] ── to_arm (syogi_interfaces/ToArm) ──▶ [ctrlz_arm]  ── MoveIt 2 ──▶ CRANE-X7（Gazebo）
                                  │                                              │ 磁石の上下（ctrlz_magnet_controller）
                                  └── shogi/position (SFEN) ──▶ [ctrlz_piece_sim] ◀┘ 磁石の位置・上下を見て駒を動かす
```

## 動かし方

初回だけ、必要なパッケージを入れる（sudo できるユーザーで。ワークスペースの作り方は `../README.md` の「インストールとビルド」）:

```bash
source /opt/ros/jazzy/setup.bash
sudo bash ~/ctrlz_ws/src/Ctrl-Z/ros2/scripts/install_sim_deps.sh
cd ~/ctrlz_ws && colcon build --symlink-install --packages-skip crane_x7 crane_x7_examples crane_x7_examples_py
```

ターミナルを3つ使う（どれも最初に `cd ~/ctrlz_ws && source install/setup.bash`）:

```bash
ros2 launch ctrlz_sim sim.launch.py            # 1. シミュレーション（Gazebo の画面が開く）。「準備ができました」まで待つ
ros2 launch shogi_engine engine.launch.py      # 2. 将棋AI
ros2 run shogi_engine play --side sente        # 3. 対局（あなたが先手、ロボットが後手）
```

- あなたの手は、Gazebo の中で駒が瞬間移動して反映される（人間の手の代わり）。AIの手はアームが動かす。

### 盤面認識で人間の手を読み取る（`play --vision`）

現実と同じ流れ（人間が駒を動かす → カメラで読み取る）を試すとき。3 のターミナルを次のようにする:

```bash
ros2 run shogi_engine play --side sente --vision     # 3. 対局（盤面認識から指し手を読み取る）
ros2 run ctrlz_sim human_move 7g7f                   # 4. 人間の代わりに駒を動かす（76歩 でもよい）
```

- シミュレーションでは、`ctrlz_piece_sim` が盤の上の駒を見て `shogi/board_observation` に配信する（カメラと認識の代わり）。
  実機では、盤面認識ノード（`shogi_board_recognizer_ros`）が同じトピックに配信する
- `play --vision` は、同じ盤面が `--hold` 秒（既定 1 秒）続いたら確定とみなし、指した後の盤がその盤面になる合法手を探す
- AIが指してからアームが動き終わるまでは認識結果を使わない。動き終わったら「ロボットの手どおりの盤になりました」か、
  違うマスを表示する
- キーボードからの入力もそのまま使える
- アームが動いている間も次の手を入力できるが、アームが終わるまで待つと見やすい。
- WSL2 で通信が止まるときは `export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` を全部のターミナルで。
- `su - ユーザー名` でユーザーを切り替えたターミナルでは画面の設定が消えるので、`export DISPLAY=:0` をしてから起動する。
- 将棋AI（engine.launch.py）は1つだけ起動する。複数動いていると play で「more than one action server」の警告が大量に出る。

### 起動オプション

| 引数 | 既定値 | 内容 |
|---|---|---|
| `robot_side` | `gote` | ロボットの座る側。`sente` にしたら `play --side gote` と組み合わせる |
| `board_x` / `board_y` | `0.235` / `0.0` | 盤の中心の位置 [m]（ロボットの台座の中心から） |
| `reach_sweep` | `false` | `true` で、盤の位置ごとに届かないマスの数を表示する |
| `headless` | `false` | Gazebo の画面を出さない |
| `camera` | なし | 確認用カメラ `"x y z roll pitch yaw"`。画像は `/ctrlz/camera` |
| `servo_mesh` | `false` | サーボを CAD の形で表示する（`meshes/ee/servo.stl` を自分で作ったとき。既定は箱） |

起動時に、全マスと駒台にぶつからずに届くかを調べて表示する（`届くか（○/×…）`）。
`board_x` は 0.235 m（盤の手前の端がロボットの台座にぎりぎり当たらない位置）で、全部に届く。
0.29 m より遠いと奥の隅（９九・１九など）に届かなくなる。

## エンドエフェクタ

- `assembly_down.step` の部品を、動く部分ごとに分けている
  - 本体（slider_v2）＋サーボ
  - 上下する部分（rack_frame + mag_jig + 磁石2個）: `ctrlz_magnet_lift_joint`、0 mm = 下（駒にくっつく）、10 mm = 上（離れる）
  - ピニオン: `ctrlz_pinion_joint`、角度 = 上下の量 / 9 mm
- グリッパーとの取り付け部品は `cad/end_effector_robot.f3z` の CAD そのもの
  - `mount.stl`: サーボの台（柱と板）＋ robot_hand 用のアタッチメント（底板と左右の壁）
  - `grip_block.stl`: グリッパーがはさむブロック（50 x 19.8 x 36 mm）。グリッパーは 9.6 度で閉じてはさむ
  - end_effector_robot.step の磁石昇降機構の部品が assembly_down.step と同じ位置か（0.2 mm 以内）を、メッシュを作るときに確かめる
- サーボは end_effector_robot.step にないので、slider の縦長の穴に入れて出力軸をピニオンに合わせた**推定**の位置
- サーボ（KRS-3300）の CAD は配布元の利用条件で**再配布できない**ので、リポジトリには入れず、既定では同じ大きさの箱で表示する。
  手元に `KRS3300_scale.stp` がある人は、下の `--servo` でメッシュを作って `servo_mesh:=true` で起動すると CAD の形になる
  （`meshes/ee/servo.stl` は `.gitignore` で除外している。コミットしないこと）
- 駒の磁石の間隔（20.0 mm）とエンドエフェクタの磁石の間隔（20 mm）は一致している

## 1手の動き（ctrlz_arm）

1. `take≠0` なら、おろす位置の相手の駒を持ち上げ、ロボットの駒台へ置く（`take` = 取る駒の種類、番号は `utigoma` と同じ 1:歩〜7:飛）
   （手首を180度回してつかみ、置くときに自分の駒の向きにそろえる）
2. 駒を持ち上げる（`utigoma≠0` なら駒台から）: 磁石を上げたまま真上から**まっすぐ**下りる → 磁石を下げる → まっすぐ上がる
3. おろす位置にまっすぐ下りて置く → 磁石を上げて離す
4. 待機位置へ

- 上げ下ろしは、今の姿勢に近い逆運動学の解をつないだ直線の軌道（関節が飛ばないこと・ぶつからないことを確かめる）
- 移動は Pilz PTP（だめなら OMPL）
- 駒台の何番目に置くかは `shogi/position` から求める（その種類の駒を何枚持っているか）

## 駒のシミュレーション（ctrlz_piece_sim）

- 駒は Gazebo の static モデル。`/world/ctrlz/set_pose` で動かす（物理演算でつかむのではない）
- 磁石が 4 mm より下がっていて、真下（8 mm 以内）に駒の上面があればくっつく。磁石が上がったら、その場の台に置く
- 成る手（`naruka=1`）は、おろす位置で離したときに裏（赤い文字）に替える。取った成駒は駒台で表に戻す
- 人間の手は局面（SFEN）どおりに瞬間移動。「待った」で戻したときも盤が戻る
- `/ctrlz/human_move`（`ros2 run ctrlz_sim human_move 7g7f`）で、play に知らせずに人間の駒を動かす
- 盤の上の駒を見て `shogi/board_observation` に配信する（`observation_rate` 回/秒、既定 4）

## CAD とメッシュ

[設計データ](../../cad/)と、実行時に読み込む [meshes](meshes/) は別です。CAD の編集は自動反映されません。通常は同梱メッシュを使います。再生成するときは変更前の meshes をバックアップし、専用の仮想環境で Ctrl-Z/ros2 から実行します。

```bash
python3 -m venv ~/.venvs/cad
~/.venvs/cad/bin/python -m pip install gmsh numpy pillow
~/.venvs/cad/bin/python ctrlz_sim/tools/make_meshes.py ../cad
```

取り付け部品と駒の再生成には、対応する Fusion ファイルを STEP に書き出して cad に置いてください。ファイル名は [生成スクリプト](tools/make_meshes.py) の end_effector_robot.step と SHAPES を参照してください。STEP がない部分は既存のメッシュを使います。駒の再生成には `--font` で日本語フォントを指定できます。サーボの CAD は同梱していません。

## テスト

```bash
cd ~/ctrlz_ws/src/Ctrl-Z/ros2 && PYTHONPATH=shogi_engine:ctrlz_sim python3 -m pytest ctrlz_sim/test -q
```
