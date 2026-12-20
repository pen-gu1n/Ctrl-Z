# CRANE-X7 での対局

**統合起動すると、対局入力の前にアームが撮影姿勢へ移動します。** PCだけで遊ぶ場合は [play.py の手順](../../README.md) を使ってください。実機とシミュレーションは同じ通信名を使うため、同じ ROS ドメインで同時に起動しないでください。

## 準備

1. [ROS 2 の準備と追加ソース](../README.md) に沿って作業場所を作り、CRANE-X7 の2つのリポジトリを用意します。ここでは付属のCIと同じ Ubuntu 24.04 / ROS 2 Jazzy を例にします。元の実機コードには Lyrical 向けの記述もあり、この組み合わせでの実機動作は未確認です。
2. [カメラの環境](../shogi_board_recognizer_ros/README.md) を準備します。既定の D435 ドライバーは pyrealsense2 を使います。下のコマンドは Bash 用です。
3. [磁石リフト](../magnet_lift/README.md) のUSB設定と校正を確認します。アーム用の U2D2 とリフト用の近藤アダプターは別のポートです。

```bash
cd ~/ctrlz_ws
source /opt/ros/jazzy/setup.bash
~/venvs/shogi/bin/python -m pip install pyrealsense2
rosdep install --from-paths src --ignore-src -y
colcon build --symlink-install --packages-up-to syogi_con_pk
source install/setup.bash
```

## 起動前の確認

- [盤の校正値](config/board_calib.yaml) と [リフトの設定](../magnet_lift/config/lift_config.json) は元の装置に合わせた値です。自分の装置で盤の位置、駒の高さ、リフトの可動範囲を確認してください。校正に使う [calib_jog](syogi_con_pk/calib_jog.py) は実機を動かし、記録したマスを上書きします。事前に設定のコピーを取ってください。
- カメラ単体で初期配置と向きを確認し、単体起動したノードを終了してください。認識に失敗する場合は統合起動に進まず、[盤面認識の確認方法](../shogi_board_recognizer_ros/README.md) を参照してください。
- 実機の停止方法を確認し、可動範囲から人や障害物を離してください。ポートや校正値が未確認の場合は起動しないでください。

## 起動する

各端末で `cd ~/ctrlz_ws && source install/setup.bash` を実行します。以下は人間が先手の場合です。

端末1で実機制御、カメラ、磁石、AIを起動します。USBポートは自動検出されます。手動で指定する場合は、実際の接続先に合わせて `arm_port:=...` と `lift_port:=...` を追加してください。

```bash
ros2 launch syogi_con_pk ctrlz_game.launch.py robot:=gote
```

アームが撮影姿勢で静止し、各ノードにエラーがないことを確認してから、端末2で対局を始めます。

```bash
ros2 run shogi_engine play --vision --side sente
```

ロボットを先手にする場合は端末1を `robot:=sente`、端末2を `--side gote` に変更します。起動オプションは [ctrlz_game.launch.py](launch/ctrlz_game.launch.py) にあります。対局画面の終了後も端末1は動いています。通常終了時は動作停止を確認して端末1も Ctrl+C で終了してください。
