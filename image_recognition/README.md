# image_recognition
将棋駒をYOLOのモデルをさらに学習させたモデルを用いて画像認識するために用いるコードです。

# 環境構築のやり方
※ この環境構築の設定はvscodeでpythonの仮想環境（uv）を構築できる状況であることを前提にしています。
- mkdirで新しい新しい作業用フォルダを作る
- pythonの仮想環境をONにする
- `uv pip install ultralytics`というコマンドを実行する
- `yolo version`のコマンドを実行してバージョンが表示されればYOLOのインストールは完了！

## ＜YOLO_train_syogi.pyの使い方＞
- modelに元にするのYOLOのモデルを記入する
- epochsにepoch数を記入する
- pythonの仮想環境をONにして実行すると学習が始まる

## ＜data.yamlの使い方＞
- pathにデータセットがある場所を記入する
- trainに画像ファイルのtrainの場所を記入する
- valに画像ファイルのvalの場所を記入する
- ncにクラスの総数を記入する
- namesにクラス番号とクラスの名前を例のように記入する（例：0: king）
