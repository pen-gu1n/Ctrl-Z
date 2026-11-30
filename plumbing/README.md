## plumbing
各種データの配管工事

# 使い方
-
-

# shogi_ でできること
[shogi_cli.py ]  
   │  ※人間（▲）の手は除外し、AI（△）の返答だけを1回抽出  
   ▼  
[shogi_ai_bridge.py] ──▶ 9×9盤面データから「移動元・移動先・駒取り有無」を自動特定  
   │  ROS 2 トピック (/shogi_move) へ JSON データを送信  
   ▼  
[crane_x7_mover.py]  ──▶ 盤面のマス目を実際の 3D座標 (X, Y, Z) と安全な昇降軌道に変換  
