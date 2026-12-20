# YOLO で駒を検出する学習例

桂・香・金の3種類を検出する独立した実験です。[実機の盤面認識](../../ros2/shogi_board_recognizer_ros/README.md)は各マスを29クラスに分類する ResNet18 を使います。この学習結果は実機の model.pt と互換性がありません。

1. このフォルダの下に dataset を作ります。学習用画像を dataset/images/train、検証用画像を dataset/images/val に分けます。画像と同じ名前の YOLO 形式のラベル（.txt）は dataset/labels/train と dataset/labels/val に置きます。データセットは同梱していません。
2. [data.yaml](data.yaml) のクラス番号とラベルを合わせます。初期値は 0 が桂、1 が香、2 が金です。各ラベルの1行は「クラス番号 中心X 中心Y 幅 高さ」で、座標と寸法は画像サイズで割った値です。
3. 学習専用の仮想環境を有効にして Ctrl-Z 直下で実行します。初回は重みのダウンロードが必要になる場合があります。

```bash
python -m pip install ultralytics
python tools/vision/train.py --epochs 32 --imgsz 640
```

別のデータ定義には `--data`、初期重みには `--model` でファイルを指定します。出力先は学習ログで確認してください。
