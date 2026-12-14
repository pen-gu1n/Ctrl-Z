# **Ctrl-Z**
## 概要
ロボット設計製作論実習3  
画像処理と将棋対戦可能な二種の自作LLMモデルとCRANE-X7、そして自作の将棋盤、駒、なるための装置、駒を持ち上げる機構を用いて、現実世界で将棋の対戦相手となるロボットを作る​
### 動作説明
ここにシステム設計図の内容簡単にしてかけたらどう動いているかわかりやすいかも 

## チームメンバー用〜各所説明〜
### 各メインプログラムがおいてあるところの概要（ディレクトリ構成）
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

### .gitignore
不要なファイルを弾くファイル

## リポジトリのクローン
```bash
mkdir -p ~/ctrlz_ws/src && cd ~/ctrlz_ws/src
git clone https://github.com/pen-gu1n/Ctrl-Z.git
# アームのシミュレーションを使うなら CRANE-X7 のパッケージも（このリポジトリには入れていない）
git clone -b jazzy https://github.com/rt-net/crane_x7_ros.git
git clone -b jazzy https://github.com/rt-net/crane_x7_description.git
```

ビルドと使い方は `syogi_ros2/README.md` を見てください。

※ サーボ（KRS-3300）の CAD データは配布元の条件で再配布できないため、リポジトリには入れていません。

## 使用方法
使用する際に必要なコマンド集
