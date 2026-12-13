"""クラス定義"""
# 駒種
TYPES = ['FU', 'KY', 'KE', 'GI', 'KI', 'KA', 'HI', 'OU', 'TO', 'NY', 'NK', 'NG', 'UM', 'RY']
JP = {'FU': '歩', 'KY': '香', 'KE': '桂', 'GI': '銀', 'KI': '金', 'KA': '角', 'HI': '飛', 'OU': '玉',
      'TO': 'と', 'NY': '杏', 'NK': '圭', 'NG': '全', 'UM': '馬', 'RY': '竜'}
SFEN = {'FU': 'P', 'KY': 'L', 'KE': 'N', 'GI': 'S', 'KI': 'G', 'KA': 'B', 'HI': 'R', 'OU': 'K',
        'TO': '+P', 'NY': '+L', 'NK': '+N', 'NG': '+S', 'UM': '+B', 'RY': '+R'}
NUM_CLASSES = 1 + 2 * len(TYPES)   # 0: 駒なし(X)


def to_index(typ, d):
    if typ == 'X':
        return 0
    return 1 + 2 * TYPES.index(typ) + (0 if d > 0 else 1)


def from_index(i):
    """-> (type or None, dir)  dir: +1 先手(上向き) / -1 後手(下向き)"""
    if i == 0:
        return None, 0
    i -= 1
    return TYPES[i // 2], (1 if i % 2 == 0 else -1)


def flip_index(i):
    """180度回転したときのクラス"""
    if i == 0:
        return 0
    return i + 1 if (i - 1) % 2 == 0 else i - 1
