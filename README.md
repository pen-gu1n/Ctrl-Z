# **Ctrl-Z**
## 概要
ロボット設計製作論実習3  
画像処理と将棋対戦可能な二種の自作LLMモデルとCRANE-X7、そして自作の将棋盤、駒、なるための装置、駒を持ち上げる機構を用いて、現実世界で将棋の対戦相手となるロボットを作る​
### 動作説明
![システム構成図](model/system_image.png)

## ディレクトリ構成
  - image_recognition/ -> 画像認識、画像処理のコード置き場
  - model/ -> 認識用のモデルやエンドエフェクタデータの保存先
  - plumbing/ -> 各ノードをつなぐコード置き場
    - demo_shogi_ai/ -> shogiAI ->-> crane_x7用のAIコード（残しているだけでいらないもの）
<<<<<<< HEAD
  - syogi_ros2/ -> ROS 2 パッケージ置き場（使い方は `syogi_ros2/README.md`）
    - syogi_interfaces/ -> チーム共通のメッセージ（`ToArm`, `BoardObservation`）
    - syogi_publisher/ -> AIの指し手を `ToArm` で送るノード
    - shogi_engine/, shogi_cengine/, shogi_interfaces/ -> 将棋AI（NNUE, C++の探索）と対局ノード `play`
    - ctrlz_sim/ -> CRANE-X7 + エンドエフェクタの Gazebo シミュレーション
    - training/ -> 将棋AIの学習スクリプト

## 使用方法
使用する際のコマンド
```bash
# 実機で対局するのに必要なノードを全部まとめて起動する。
  ros2 launch syogi_con_pk ctrlz_game.launch.py                 # 人間が先手・ロボットが後手（既定）
  ros2 launch syogi_con_pk ctrlz_game.launch.py robot:=sente    # ロボットが先手（盤の 99 がアームの手前）
  ros2 launch syogi_con_pk ctrlz_game.launch.py arm_port:=/dev/ttyUSB0 lift_port:=/dev/ttyUSB1
```

起動するもの:
  - CRANE-X7 の実機制御（crane_x7_control）
  - MoveIt（/compute_ik を使う）
  - 磁石リフト（magnet_lift）
  - カメラ + 盤面認識（d435.launch.py。robot:=gote なら rotate_180:=true）
  - 将棋 AI（shogi_engine）
  - 対局用アーム（ctrlz_arm --robot <robot>）。アームと MoveIt が立ち上がるのを待ってから起動する


対局画面はキーボード入力があるので、別のターミナルで起動する（人間が先手なら）:
  ros2 run shogi_engine play --vision --side sente

ポートを指定しなければ USB の ID から自動で探す（U2D2 = 0403:6014、近藤アダプター = 165c:0008）。
近藤アダプターは挿すたびに（sudo）次が必要:
  sudo modprobe ftdi_sio && echo 165c 0008 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id
電源を入れた直後はアームが「no status packet」で起動に失敗することがある。その時は起動し直す。

## リポジトリのクローン
```bash
mkdir -p ~/ctrlz_ws/src && cd ~/ctrlz_ws/src
git clone https://github.com/pen-gu1n/Ctrl-Z.git
# アームのシミュレーションを使うなら CRANE-X7 のパッケージも（このリポジトリには入れていない）
git clone -b jazzy https://github.com/rt-net/crane_x7_ros.git
git clone -b jazzy https://github.com/rt-net/crane_x7_description.git
```

ビルド方法は `syogi_ros2/README.md` を見てください。

※ サーボ（KRS-3300）の CAD データは配布元の条件で再配布できないため、リポジトリには入れていません。

## ライセンス
- このソフトウェアパッケージは、3条項BSDライセンスの下、再頒布および使用が許可されます
