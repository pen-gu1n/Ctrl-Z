## plumbing
各種データの配管工事

# CRANE-X7 × 将棋AI 連携システム（ROS 2 / MoveIt 2）

無改造の将棋AI（`shogi_cli.py`）の指し手出力をリアルタイムに解読し、ROS 2 トピック経由でマニピュレーター（CRANE-X7）の3D座標・安全な昇降軌道へ変換して自動対局を行うシステムです。

---

## 1. 全体構成（4ファイル役割分担）

```text
[ shogi_cli.py (無改造) ]
          ▲▼  疑似端末 (pty) で入出力を仲介
[ 3. shogi_ai_bridge.py ] ◀── 2. shogi_parser.py (盤面追跡・棋譜解読)
          │
          │  ROS 2 トピック: /shogi_move  (構造化JSONデータ)
          ▼  ROS 2 トピック: /shogi_arm_status (動作状態通知)
[ 4. crane_x7_mover.py ]  ◀── 1. shogi_config.py (盤面設定・3D座標変換)
          │
          │  MoveIt 2 (/move_action, /compute_cartesian_path)
          ▼
   [ CRANE-X7 実機 / RViz 2 シミュレータ ]
```

| ファイル名 | 役割 | 編集・実行するタイミング |
| :--- | :--- | :--- |
| **`shogi_config.py`** | 将棋盤の座標・マス幅・グリッパー開閉角・速度制限などの設定と、マス目 $(筋, 段) \rightarrow (X, Y, Z)$ の変換計算 | 実機の盤面位置合わせ（キャリブレーション）や速度微調整を行うとき |
| **`shogi_parser.py`** | 9×9盤面の状態追跡、日本語棋譜・USI・4桁数字の解読、駒取り有無の判定、JSONデータ化 | 基本的に編集不要（単体実行でパースの動作テストが可能） |
| **`shogi_ai_bridge.py`** | **送信側（Publisher）**。無改造の `shogi_cli.py` を起動し、AIの指し手だけを抽出して `/shogi_move` へ送信 | 将棋AIを起動して対局・データ送信を始めるとき |
| **`crane_x7_mover.py`** | **受信側（Subscriber）**。`/shogi_move` を受信し、MoveIt 2 で CRANE-X7 を垂直昇降・移動制御する | ロボット側（実機またはドライラン）を待機させるとき |

---

## 2. 各プログラムの説明とオプション使い方

### ① `crane_x7_mover.py`（ロボット受信・制御ノード）
`/shogi_move` トピックから届いた指し手を受信し、駒の上空へのアプローチ・垂直降下による把持・駒台への退避（駒取り時）を実行します。

* **主なオプション**
  * `--dry-run`：MoveIt 2 や実機に接続せず、受信した指し手と計算された $(X, Y, Z)$ 座標をログ表示のみで検証します。
  * `--side {sente,gote}`：CRANE-X7 が座る手番側を指定します（`shogi_cli.py` の AI は後手のためデフォルトは `gote`）。

### ② `shogi_ai_bridge.py`（将棋AI連携・送信ノード）
裏側で `shogi_cli.py` を起動し、人間（`▲`）の入力では内部盤面の同期だけを行い、AI（`△`）の返答だけを 1回ずつ抽出して JSON 形式で送信します。

* **主なオプション**
  * `--mode {cli,stdin}`：`cli` は `shogi_cli.py` 直結モード（デフォルト）、`stdin` はターミナルからの手入力テストモードです。
  * `--cli-script <パス>`：起動する `shogi_cli.py` のファイルパスを指定します。

### ③ `shogi_config.py` / `shogi_parser.py`（単体確認用）
ROS 2 を立ち上げずに、設定座標や棋譜解析ロジックだけを単体チェックできます。

---

## 3. 実行コマンド

###　実機・MoveIt 2 なしで通信と座標だけテストする（ドライラン）
ターミナルを **2つ** 開いて実行します。

**【ターミナル1】ロボット受信側（ドライラン待機）**
```bash
cd ~/Ctrl-Z/plumbing/demo_shogi_ai
python3 crane_x7_mover.py --dry-run
```

**【ターミナル2】将棋AI送信側（`shogi_cli.py` 直結起動）**
```bash
cd ~/Ctrl-Z/plumbing/demo_shogi_ai
python3 shogi_ai_bridge.py --cli-script <shogi_cli.pyのパス>
```
> **操作方法**：ターミナル2で普段通り `76歩` と入力すると、AIが返した手だけがターミナル1へ送信され、目標座標が表示されます。

---

* **終了方法**
  * 起動している各ターミナルで `Ctrl + C` を押して安全に停止します。
  * python3 shogi_ai_bridge.py --cli-script ~/Ctrl-Z/plumbing/demo_shogi_ai/shogi_cli.pyを行った場合は `Ctrl + D` を入力で終了。 
