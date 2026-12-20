# MODIFICATIONS

このディレクトリ（`third_party/crane_x7_ros/`）は、RT Corporation の
[`crane_x7_ros`](https://github.com/rt-net/crane_x7_ros) を、
ROS 2 Lyrical（Ubuntu 26.04）で動かすために、一部を改変したものです。

## 1. 元のソース

| 項目 | 内容 |
|---|---|
| リポジトリ | https://github.com/rt-net/crane_x7_ros |
| 使用ブランチ | `jazzy`（実際に使ったブランチに合わせて書き換える） |
| 取得時のコミットID | `<コミットID>`（`git log -1` で確認） |
| 取得日 | `<YYYY-MM-DD>` |
| ライセンス | Apache License 2.0（各ファイルに明記がある場合は、そのファイルのライセンスに従う） |

元の `LICENSE` と、各ファイル先頭の著作権表示（`Copyright 2022 RT Corporation`）は、
そのまま残しています。

## 2. 改変したファイル

| ファイル | 改変内容 |
|---|---|
| `crane_x7_control/launch/crane_x7_control.launch.py` | spawner 3つ（`joint_state_controller`、`crane_x7_arm_controller`、`crane_x7_gripper_controller`）の `arguments` に、`'--param-file', crane_x7_controllers` を追加 |
| `crane_x7_gazebo/launch/crane_x7_with_table.launch.py` | 関数の先頭で `crane_x7_controllers`（`crane_x7_control/config/crane_x7_controllers.yaml` のパス）を定義し、spawner 3つに、同じ `--param-file` を追加 |

上記以外のファイルは、改変していません（`<確認した方法。例: git diff で確認>`）。

### 改変の理由

ROS 2 Lyrical 上で、元のlaunchファイルのまま起動すると、
腕とグリッパのコントローラが、次のエラーで読み込めませんでした。

- `Length of parameter 'joints' is '0' but must be greater than '0'`
- `parameter 'joint' is not initialized`

yaml のパラメータが、spawner 経由でコントローラに渡っていないことが、症状の原因でした。
spawner に `--param-file` を渡すと、起動できることを確認しています。

## 3. 改変していないが、必要なもの

### crane_x7_description（このリポジトリには含めていません）

| 項目 | 内容 |
|---|---|
| リポジトリ | https://github.com/rt-net/crane_x7_description |
| 使用ブランチ | `jazzy` |
| 取得時のコミットID | `<コミットID>` |
| ライセンス | 株式会社アールティの非商用ライセンス（`crane_x7_description/LICENSE` を参照） |
| 改変の有無 | なし（`<改変した場合は、ここに内容を書き、ライセンスの条件を確認すること>`） |

このリポジトリには、`crane_x7_description` を**同梱していません**。
ロボットのモデル（xacro）として、実機・Gazebo・MoveIt のすべてで必要なので、
次のように、別途取得してください。

​```bash
cd ~/<ワークスペース>/src
git clone -b jazzy https://github.com/rt-net/crane_x7_description.git
​```

## 4. 動作確認環境

| 項目 | 内容 |
|---|---|
| OS | Ubuntu 26.04 |
| ROS 2 | Lyrical Luth |
| 実機 | CRANE-X7（`crane_x7_control` の起動、`/joint_states` の取得、腕の動作を確認） |
| シミュレーション | Gazebo（`crane_x7_with_table.launch.py` で起動し、腕の動作を確認） |

## 5. 既知の問題・注意点

- **実機でのUSB通信**: USBを接続した直後は、`crane_x7_control` の起動が
  `There is no status packet!` で失敗することがありました。
  起動前に、次のコマンドでポートを設定すると、起動できます。
  ​```bash
  stty -F /dev/ttyUSB0 3000000 raw -echo
  ​```

- **制御周期の警告**: `Overrun detected!` が出ることがあります。
  ログ上は、読み取り時間（USB通信）が長いことが原因でした。
- **グリッパ**: Lyrical では、`ParallelGripperCommand` 型のアクションになっているようです
  （`move_group` のログで確認）。元のREADMEのサンプルと、型が異なる可能性があります。
- **Gazebo**: グリッパの mimic 拘束が未対応という警告が出ます。
- **公式の対応環境**: 元の `crane_x7_ros` が公式に対応しているのは、Ubuntu 24.04 + Jazzy（および Humble）です。このリポジトリの改変は、Lyrical 上で、**非公式に動かした**ものです。

## 6. ライセンス

| 対象 | ライセンス |
|---|---|
| `third_party/crane_x7_ros/` | Apache License 2.0（元のとおり。`third_party/crane_x7_ros/LICENSE` を参照） |
| 本リポジトリの独自コード（`syogi_con_pk`、`syogi_interfaces` など） | `<自分で選んだライセンス>` |
| `crane_x7_description`（同梱していない） | アールティの非商用ライセンス |