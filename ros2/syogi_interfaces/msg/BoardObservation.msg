# 盤面認識の結果（トピック shogi/board_observation）

# stamp は元の画像の時刻、frame_id はカメラの名前
std_msgs/Header header

# 盤全体が写っていて認識できたら true。false のときは board_sfen と confidence を使わない
bool valid

# 盤面の部分だけの SFEN（手番・持ち駒・手数は付けない）
# 例: lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL
string board_sfen

# マスごとの確信度 0.0〜1.0（空きマスは「駒なし」の確信度）
# 順番は SFEN と同じ: 一段目の９筋, ８筋, …, １筋, 二段目の９筋, … , 九段目の１筋
float32[81] confidence

# valid=false の理由など（日本語でよい）
string message
