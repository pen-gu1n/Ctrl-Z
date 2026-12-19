# 盤面xが縦 yが縦横 アームから下見て左下が0:0
# 成るか 1 or 0
uint8 naruka

# 打ち駒 0:なし 1~7各コマ種に対応 
uint8 utigoma

# 取る 0:なし 1~7各コマ種に対応
uint8 take

# 持ち上げる位置 それぞれ1~9
uint8 pick_x
uint8 pick_y

# おろす位置 それぞれ1~9
uint8 place_x
uint8 place_y