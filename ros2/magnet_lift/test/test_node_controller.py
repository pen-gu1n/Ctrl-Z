"""LiftController（ROS に依存しない部分）を疑似サーボでテストする"""
import pytest
import magnet_lift.ics_lift as L
from magnet_lift.controller import LiftController


class FakeServo:
    """疑似シリアルポート。テスト対象の ICS コマンドだけに応答する。"""
    timeout = 0.01

    def __init__(self, pos):
        self.pos = pos
        self.sid = 0
        self.free = False
        self.params = {}
        self.log = []
        self.buffer = b""

    def reset_input_buffer(self):
        self.buffer = b""

    def write(self, tx):
        self.log.append(tx)
        self.buffer = tx
        if tx[0] & 31 != self.sid:
            return
        cmd = tx[0] & 0xE0
        if cmd == 0x80:
            target = (tx[1] << 7) | tx[2]
            self.free = target == 0
            if target:
                self.pos = target
            response = [self.pos >> 7, self.pos & 127]
        elif cmd == 0xA0 and tx[1] == L.SC_POS:
            response = [tx[1], self.pos >> 7, self.pos & 127]
        elif cmd == 0xC0:
            self.params[tx[1]] = tx[2]
            response = tx[1:]
        else:
            raise AssertionError(tx)
        self.buffer += bytes([tx[0] & 127, *response])

    def read(self, size):
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def flush(self):
        pass

    def close(self):
        pass


@pytest.fixture
def ctl(monkeypatch):
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    f = FakeServo(pos=5521)
    f.params[2] = 127
    cfg = L.LiftConfig(servo_id=0, pos_down=5521, counts_per_mm=200.0, stroke_max_mm=11.0)
    return LiftController(cfg, lambda: L.ICS(ser=f)), f


def test_move_and_read(ctl):
    c, f = ctl
    assert abs(c.move_mm(10.0) - 10.0) < 0.01 and f.pos == 7521
    assert f.params[2] == 60 and f.params[3] == 10      # 動かす前にスピード・電流制限を設定
    assert abs(c.read_mm() - 10.0) < 0.01
    c.move_mm(0.0)
    assert f.pos == 5521


def test_out_of_range_does_not_move(ctl):
    c, f = ctl
    with pytest.raises(ValueError):
        c.move_mm(12.0)
    with pytest.raises(ValueError):
        c.move_mm(-1.0)
    assert f.pos == 5521 and not f.log                 # 何も送っていない


def test_comm_error_reopens(ctl):
    c, f = ctl
    c.move_mm(5.0)
    f.sid = 9                                           # 応答しなくなった
    with pytest.raises(L.ICSError):
        c.read_mm()
    assert c.ics is None                                # 次の指令で開き直す
    f.sid = 0
    assert abs(c.move_mm(2.0) - 2.0) < 0.01


def test_free_then_prepare_again(ctl):
    c, f = ctl
    c.move_mm(3.0)
    c.free()
    assert f.free and not c.prepared
    f.params[2] = 127
    c.move_mm(1.0)
    assert f.params[2] == 60 and not f.free
