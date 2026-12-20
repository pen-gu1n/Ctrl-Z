import numpy as np
from sensor_msgs.msg import Image
from shogi_board_recognizer_ros.node import imgmsg_to_bgr, bgr_to_imgmsg


def test_roundtrip_and_rgb():
    img = np.random.default_rng(0).integers(0, 255, (7, 5, 3), dtype=np.uint8)
    m = bgr_to_imgmsg(img, Image().header)
    assert (imgmsg_to_bgr(m) == img).all()
    m.encoding = 'rgb8'
    assert (imgmsg_to_bgr(m) == img[..., ::-1]).all()


def test_padded_step():
    img = np.random.default_rng(1).integers(0, 255, (4, 3, 3), dtype=np.uint8)
    m = Image(); m.height, m.width, m.encoding, m.step = 4, 3, 'bgr8', 12
    rows = np.zeros((4, 12), np.uint8); rows[:, :9] = img.reshape(4, 9)
    m.data = rows.tobytes()
    assert (imgmsg_to_bgr(m) == img).all()
