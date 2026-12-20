# magnet_lift

磁石リフト（ガイドレール `slider` に沿って `mag_jig` をラック＆ピニオンで上下させる機構）を、
近藤科学 KRS-3304R2 ICS + Dual USB アダプターHS（ICS モード、LED 赤）で動かす。

- 0 mm = 一番下（磁石が駒にくっつく）、10 mm = 上（離れる）。機構に当たり止めは無いので、0〜`stroke_max_mm` はソフトで守る
- 設定は `config/lift_config.json`（`pos_down` = 0 mm のポジション値、`counts_per_mm`、`stroke_max_mm`、`lift_mm`、`speed`、`current_limit`）

## 準備（Ubuntu）

アダプター（VID 165C / PID 0008）は標準の ftdi_sio に登録されていないので、挿すたびに（または再起動のたびに）:

```bash
sudo modprobe ftdi_sio
echo 165c 0008 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id     # /dev/ttyUSB0 ができる
```

ユーザーが `dialout` グループに入っていること。**USB を先に挿す → 最後にサーボ電源（6.0〜7.4V）を入れる**。
スピード・電流制限の書き込みはサーボの電源を切ると消えるので、動かす前に毎回 `lift_config.json` の値を書き込む。

## コマンド

```bash
cd ros2/magnet_lift
python3 magnet_lift/ics_lift.py info        # 今の位置（動かない）
python3 magnet_lift/ics_lift.py up          # 上げる（lift_mm）
python3 magnet_lift/ics_lift.py down        # 下げる（0 mm）
python3 magnet_lift/ics_lift.py lift 5      # 高さ [mm]
python3 magnet_lift/ics_lift.py angle -30   # 中央 7500 からの角度 [度]（リフトの範囲内だけ）
python3 magnet_lift/ics_lift.py free        # 脱力
python3 magnet_lift/ics_lift.py calib       # 下端・上端を手で合わせて記録
```

ビルド後は `ros2 run magnet_lift ics_lift up` でも動く（このときはインストール先の `lift_config.json` を使う。
`calib` はソースの `config/lift_config.json` に書くように、ソースから実行するか `-c` で指定する）。
ポートは省略すると近藤のアダプターを自動で探す（`-p /dev/ttyUSB0` で指定もできる）。

## ROS 2 ノード

```bash
ros2 launch magnet_lift magnet_lift.launch.py
```

| 種類 | 名前 | 型 | 内容 |
|---|---|---|---|
| Subscribe | `mag` | `std_msgs/Bool` | True = くっつける（0 mm へ下げる）、False = 離す（`lift_mm` へ上げる）。`syogi_con_node` が配信する |
| Subscribe | `magnet_lift/target_mm` | `std_msgs/Float64` | 目標の高さ [mm] |
| Publish | `magnet_lift/position_mm` | `std_msgs/Float64` | 今の高さ（`publish_rate`、既定 5 Hz） |
| Publish | `magnet_lift/busy` | `std_msgs/Bool` | 動かしている間 True |
| Service | `magnet_lift/lift` / `magnet_lift/lower` / `magnet_lift/free` | `std_srvs/Trigger` | 上げる / 下げる / 脱力 |

パラメータ: `port`（空なら自動）、`baud`、`config_path`（空ならインストール先）、`lift_mm`（負なら設定ファイル）、`publish_rate`、`mag_topic`。

- 範囲外の指令は拒否してログを出す。通信エラーではノードを落とさず、次の指令でポートを開き直す
- 動いている途中に来た指令は、今の動きが終わってから最新のものだけ実行する
- ノードとコマンド（ics_lift）は同じポートを使うので、同時には使わない

## テスト

[トップの README](../../README.md) のテスト環境で、Ctrl-Z 直下から `python -m pytest ros2/magnet_lift/test` を実行します。疑似サーボを使うので ROS や USB 接続は不要です。
