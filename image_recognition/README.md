# image_recognition
将棋駒をYOLOのモデルをさらに学習させたモデルを用いて画像認識するために用いるコードです。

# 環境構築のやり方
※ この環境構築の設定はvscodeでpythonの仮想環境（uv）を構築できる状況であることを前提にしています。
- mkdirで新しい新しい作業用フォルダを作る
- pythonの仮想環境をONにする
- `uv pip install ultralytics`というコマンドを実行する
- `yolo version`のコマンドを実行してバージョンが表示されればYOLOのインストールは完了

## ＜YOLO_train_syogi.py＞
YOLOの既存のモデルに新たに認識できる物体を学習させ、新たなモデルを作成するために使用するコードです
### ＜使用方法＞
- modelに元にするのYOLOのモデルを記入する（例：yolo26n.pt)
- epochsにepoch数を記入する
- pythonの仮想環境をONにして実行すると学習が始まる

## ＜data.yaml＞
YOLO_train_syogi.pyを実行する際に基にするデータセットのある場所やクラスの名前と番号などを記述するファイル
### ＜使用方法＞
- pathにデータセットがある場所を記入する
- trainに画像ファイルのtrainの場所を記入する
- valに画像ファイルのvalの場所を記入する
- ncにクラスの総数を記入する
- namesにクラス番号とクラスの名前を例のように記入する（例：0: king）

## 使用したAI
ChatGPT（無料プラン）：コード作成時に利用
