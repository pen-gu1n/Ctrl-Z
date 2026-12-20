import threading
import time

from . import ics_lift as L


class LiftController:
    """ROS に依存しない部分（テストしやすいように分けている）"""

    def __init__(self, cfg, open_ics):
        self.cfg = cfg
        self._open_ics = open_ics      # () -> ICS
        self.ics = None
        self.lock = threading.Lock()   # シリアルポートは1つなので、読み書きはこのロックの中で
        self.prepared = False

    def _ensure(self):
        if self.ics is None:
            self.ics = self._open_ics()
            self.prepared = False
        if not self.prepared:
            L.prepare(self.ics, self.cfg)   # 電源を入れ直すとスピード・電流制限が戻るので毎回設定
            self.prepared = True

    def _drop(self):
        try:
            if self.ics is not None:
                self.ics.close()
        except Exception:
            pass
        self.ics = None

    def move_mm(self, mm):
        tgt = self.cfg.mm_to_pos(mm)            # 範囲外なら ValueError
        with self.lock:
            try:
                self._ensure()
                L.move_smooth(self.ics, self.cfg.servo_id, tgt)
                time.sleep(0.2)
                return self.cfg.pos_to_mm(self.ics.read_pos(self.cfg.servo_id))
            except Exception:
                self._drop()
                raise

    def read_mm(self):
        with self.lock:
            try:
                if self.ics is None:
                    self.ics = self._open_ics()
                return self.cfg.pos_to_mm(self.ics.read_pos(self.cfg.servo_id))
            except Exception:
                self._drop()
                raise

    def free(self):
        with self.lock:
            try:
                if self.ics is None:
                    self.ics = self._open_ics()
                self.ics.free(self.cfg.servo_id)
                self.prepared = False
            except Exception:
                self._drop()
                raise

    def close(self):
        with self.lock:
            self._drop()
