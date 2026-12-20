# /// script
# requires-python = ">=3.9"
# dependencies = ["pyserial>=3.5"]
# ///
"""KRS-3304 (ICS3.6) を Dual USB アダプターHS (ICSモード) 経由で動かす磁石リフト用ツール.

使い方 (Windows / Ubuntu 共通。uv が入っていれば依存は自動で入る):
    uv run ics_lift.py ports                     # COMポート一覧
    uv run ics_lift.py -p COM3 scan              # ID読み出し (サーボ1台だけ繋いで実行)
    uv run ics_lift.py -p COM3 info              # 現在角度・ストレッチ・スピード・電流・温度
    uv run ics_lift.py -p COM3 set-current 10    # 電流制限 (約0.1A単位, 10≈1.0A)  ※EEPROMにも保存される
    uv run ics_lift.py -p COM3 set-speed 60      # 最高速度 (1〜127)
    uv run ics_lift.py -p COM3 calib             # 下端/上端を手で合わせて記録 (lift_config.json)
    uv run ics_lift.py -p COM3 lift 10           # 下端から10mm持ち上げる
    uv run ics_lift.py -p COM3 lift 0            # 下端へ戻す
    uv run ics_lift.py -p COM3 demo --cycles 3   # 0mm⇔10mmを往復
    uv run ics_lift.py -p COM3 up                # 上げる (lift_mm、既定 10mm)
    uv run ics_lift.py -p COM3 down              # 下げる (0mm)
    uv run ics_lift.py -p COM3 angle -45         # 角度で動かす (中央 7500 からの度。0〜stroke_max_mm の範囲だけ)
    uv run ics_lift.py -p COM3 move 7500         # 生のポジション値で動かす (3500〜11500。範囲チェックなし)
    uv run ics_lift.py -p COM3 free              # 脱力

プロトコル: 近藤科学 ICS3.5/3.6 コマンドリファレンス
  115200bps(初期値) / 8bit / EVEN / stop 1。送信は信号線のエコーとして自分にも返ってくる。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import serial
from serial.tools import list_ports

# ---------------------------------------------------------------- ICS protocol
POS_MIN, POS_MAX, POS_CENTER = 3500, 11500, 7500
SC_EEPROM, SC_STRETCH, SC_SPEED, SC_CURRENT, SC_TEMP, SC_POS = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05


class ICSError(RuntimeError):
    pass


class ICS:
    """Minimal ICS3.5/3.6 master over a USB-serial port (handles the loop-back echo)."""

    def __init__(self, port: str | None = None, baud: int = 115200, timeout: float = 0.1, ser=None):
        self.ser = ser or serial.Serial(port, baud, bytesize=8, parity=serial.PARITY_EVEN,
                                        stopbits=1, timeout=timeout)

    def close(self):
        self.ser.close()

    def _xfer(self, tx: bytes, n_reply: int) -> bytes:
        self.ser.reset_input_buffer()
        self.ser.write(tx)
        self.ser.flush()
        want = len(tx) + n_reply
        buf = bytearray()
        t_end = time.monotonic() + max(0.05, self.ser.timeout or 0.1) * 3
        while len(buf) < want and time.monotonic() < t_end:
            chunk = self.ser.read(want - len(buf))
            if chunk:
                buf += chunk
        if buf[:len(tx)] == tx:                       # normal case: echo + reply
            reply = bytes(buf[len(tx):])
        elif len(buf) == n_reply:                     # interface without echo
            reply = bytes(buf)
        else:
            reply = bytes(buf[len(tx):]) if len(buf) > len(tx) else b""
        if len(reply) < n_reply:
            raise ICSError(f"応答なし/不足: 送信 {tx.hex(' ')} → 受信 {bytes(buf).hex(' ') or '(なし)'}"
                           "  (配線・電源・ID・ボーレート・ICSモード(LED赤)を確認)")
        return reply[:n_reply]

    # --- commands
    def set_pos(self, sid: int, pos: int) -> int:
        """Move to pos (3500..11500). pos=0 -> free. Returns the current position reported by the servo."""
        if pos != 0 and not POS_MIN <= pos <= POS_MAX:
            raise ValueError(f"position {pos} out of range {POS_MIN}..{POS_MAX}")
        r = self._xfer(bytes([0x80 | (sid & 0x1F), (pos >> 7) & 0x7F, pos & 0x7F]), 3)
        return (r[1] << 7) | r[2]

    def free(self, sid: int) -> int:
        return self.set_pos(sid, 0)

    def read_param(self, sid: int, sc: int) -> int:
        n = 4 if sc == SC_POS else 3                  # SC 0x05 (ICS3.6): position, 2 data bytes
        r = self._xfer(bytes([0xA0 | (sid & 0x1F), sc]), n)
        if r[1] != sc:
            raise ICSError(f"unexpected sub-command in reply: {r.hex(' ')}")
        return ((r[2] << 7) | r[3]) if sc == SC_POS else r[2]

    def write_param(self, sid: int, sc: int, value: int) -> int:
        limits = {SC_STRETCH: (1, 127), SC_SPEED: (1, 127), SC_CURRENT: (1, 63), SC_TEMP: (1, 127)}
        lo, hi = limits[sc]
        if not lo <= value <= hi:
            raise ValueError(f"value {value} out of range {lo}..{hi}")
        r = self._xfer(bytes([0xC0 | (sid & 0x1F), sc, value]), 3)
        return r[2]

    def read_id(self) -> int:
        """1対1接続でのみ使用."""
        r = self._xfer(bytes([0xFF, 0x00, 0x00, 0x00]), 1)
        return r[0] & 0x1F

    def read_pos(self, sid: int) -> int:
        return self.read_param(sid, SC_POS)


# ---------------------------------------------------------------- lift geometry / calibration
PINION_R_MM = 9.0                                  # m1 z18 pinion (pitch radius)
COUNTS_PER_DEG = (POS_MAX - POS_MIN) / 270.0       # 8000 counts / 270 deg
COUNTS_PER_MM = COUNTS_PER_DEG * math.degrees(1.0) / PINION_R_MM   # ≈ 188.6
STROKE_MAX_MM = 11.0                               # mechanical design limit (no hard stop!)


@dataclass
class LiftConfig:
    servo_id: int = 0
    pos_down: int = POS_CENTER     # position value at 0 mm (down)
    counts_per_mm: float = COUNTS_PER_MM   # signed: + if position value increases when lifting
    stroke_max_mm: float = STROKE_MAX_MM
    lift_mm: float = 10.0          # up で上げる高さ
    speed: int = 60                # 動かす前に毎回書き込む (電源を切ると出荷時の 127 に戻るため)
    current_limit: int = 10        # 同上 (約 0.1A 単位、10≈1.0A、歯欠け防止)

    @classmethod
    def load(cls, path: Path) -> "LiftConfig":
        if not path.exists():
            raise SystemExit(f"{path} がありません。先に `calib` を実行してください。")
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path):
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")

    def mm_to_pos(self, mm: float) -> int:
        if not 0.0 <= mm <= self.stroke_max_mm:
            raise ValueError(f"{mm} mm は範囲外です (0〜{self.stroke_max_mm} mm)")
        pos = round(self.pos_down + self.counts_per_mm * mm)
        if not POS_MIN <= pos <= POS_MAX:
            raise ValueError(f"ポジション {pos} がサーボの範囲外 ({POS_MIN}〜{POS_MAX})。ホーンの取付角を見直してください")
        return pos

    def pos_to_mm(self, pos: int) -> float:
        return (pos - self.pos_down) / self.counts_per_mm

    def angle_to_pos(self, deg: float) -> int:
        """中央 (7500) からの角度 [度] をポジション値に。リフトの範囲 (0〜stroke_max_mm) の外なら拒否"""
        pos = round(POS_CENTER + deg * COUNTS_PER_DEG)
        mm = self.pos_to_mm(pos)
        if not -0.05 <= mm <= self.stroke_max_mm + 0.05:
            lo, hi = sorted(((self.mm_to_pos(0) - POS_CENTER) / COUNTS_PER_DEG,
                             (self.mm_to_pos(self.stroke_max_mm) - POS_CENTER) / COUNTS_PER_DEG))
            raise ValueError(f"{deg}° はリフトの範囲外です ({mm:.2f} mm)。使える角度は {lo:.1f}〜{hi:.1f}°")
        return pos


def default_config_path() -> Path:
    """ソースから直接実行したときは magnet_lift/config/lift_config.json、
    ros2 run のときはインストール先 (share/magnet_lift/config) のもの"""
    src = Path(__file__).resolve().parents[1] / "config" / "lift_config.json"
    if src.exists():
        return src
    try:
        from ament_index_python.packages import get_package_share_directory
        return Path(get_package_share_directory("magnet_lift")) / "config" / "lift_config.json"
    except Exception:
        return src


def prepare(ics: ICS, cfg: LiftConfig):
    """動かす前に、スピードと電流制限を設定し直す"""
    ics.write_param(cfg.servo_id, SC_SPEED, cfg.speed)
    ics.write_param(cfg.servo_id, SC_CURRENT, cfg.current_limit)


def move_smooth(ics: ICS, sid: int, target: int, step: int = 40, dt: float = 0.02) -> int:
    """Ramp from the current position to target in small steps (gentle start/stop)."""
    cur = ics.read_pos(sid)
    n = max(1, math.ceil(abs(target - cur) / step))
    for i in range(1, n + 1):
        p = round(cur + (target - cur) * (1 - math.cos(math.pi * i / n)) / 2)   # cosine ramp
        now = ics.set_pos(sid, p)
        time.sleep(dt)
    return now


# ---------------------------------------------------------------- CLI
def cmd_calib(ics: ICS, cfg_path: Path, sid: int):
    print("=== キャリブレーション ===")
    print("コマンド:  +N / -N で N カウント動かす (1mm ≈ %.0f カウント)、 'down' 現在位置を下端として記録、"
          "'up' 上端として記録、 'free' 脱力、 'q' 終了" % COUNTS_PER_MM)
    print("※ 最初は ±20 程度の小さい刻みで。歯車が当たって動かない時はすぐ 'free'。")
    pos = ics.read_pos(sid)
    pos = ics.set_pos(sid, pos)            # hold the current position (servo turns ON here)
    target = pos
    rec = {}
    while True:
        try:
            line = input(f"[pos {target}] > ").strip().lower()
        except EOFError:
            line = "q"
        if line in ("q", "quit", "exit"):
            break
        if line == "free":
            ics.free(sid); print("脱力しました"); continue
        if line in ("down", "up"):
            rec[line] = target; print(f"{line} = {target}"); continue
        try:
            d = int(line)
        except ValueError:
            print("?"); continue
        if abs(d) > 400:
            print("一度に動かすのは ±400 まで"); continue
        target = max(POS_MIN, min(POS_MAX, target + d))
        ics.set_pos(sid, target)
    if "down" not in rec:
        print("down が未記録なので保存しません"); return
    cfg = LiftConfig(servo_id=sid, pos_down=rec["down"])
    if "up" in rec:
        mm = float(input("上端は下端から何mm上げた位置ですか？ [10] > ") or 10)
        cfg.counts_per_mm = (rec["up"] - rec["down"]) / mm
        ratio = abs(cfg.counts_per_mm) / COUNTS_PER_MM
        print(f"実測 {cfg.counts_per_mm:+.1f} カウント/mm (設計値 ±{COUNTS_PER_MM:.1f}, 比 {ratio:.2f})")
        if not 0.8 < ratio < 1.2:
            print("※ 設計値と20%以上ずれています。測り方か上端位置を確認してください。")
    else:
        sign = input("持ち上げる方向でポジション値は増えましたか？ [y/n] > ").strip().lower()
        cfg.counts_per_mm = COUNTS_PER_MM if sign.startswith("y") else -COUNTS_PER_MM
    cfg.save(cfg_path)
    print(f"保存しました: {cfg_path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="KRS-3304 magnet lift (ICS via Dual USB Adapter HS)")
    ap.add_argument("-p", "--port", help="COMポート (例: COM3, /dev/ttyUSB0)。省略時は近藤のアダプター(VID 165C)を自動で探す")
    ap.add_argument("-b", "--baud", type=int, default=115200)
    ap.add_argument("-i", "--id", type=int, default=None, help="サーボID (省略時は設定ファイル→0)")
    ap.add_argument("-c", "--config", default=None,
                    help="設定ファイル (省略時は default_config_path(): ソースの config/lift_config.json、無ければインストール先)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ports")
    sub.add_parser("scan")
    sub.add_parser("info")
    sub.add_parser("free")
    sub.add_parser("calib")
    p = sub.add_parser("move"); p.add_argument("pos", type=int)
    p = sub.add_parser("lift"); p.add_argument("mm", type=float)
    sub.add_parser("up")
    sub.add_parser("down")
    p = sub.add_parser("angle"); p.add_argument("deg", type=float)
    p = sub.add_parser("demo"); p.add_argument("--cycles", type=int, default=3); p.add_argument("--mm", type=float, default=10.0)
    p = sub.add_parser("set-current"); p.add_argument("value", type=int)
    p = sub.add_parser("set-speed"); p.add_argument("value", type=int)
    a = ap.parse_args(argv)

    if a.cmd == "ports":
        for pi in list_ports.comports():
            if pi.vid is None and pi.description == "n/a":   # Linux の中身のない /dev/ttyS* は出さない
                continue
            vidpid = f"{pi.vid:04X}:{pi.pid:04X}" if pi.vid is not None else "----:----"
            mark = "  <- Kondo?" if pi.vid == 0x165C else ""
            print(f"{pi.device:15s} {vidpid}  {pi.description}{mark}")
        return
    if not a.port:
        found = [pi.device for pi in list_ports.comports() if pi.vid == 0x165C]
        if len(found) != 1:
            ap.error("近藤のアダプターが%sので、-p/--port を指定してください (ports でポート名を確認)"
                     % ("見つからない" if not found else "複数ある"))
        a.port = found[0]

    cfg_path = Path(a.config) if a.config else default_config_path()
    cfg = LiftConfig.load(cfg_path) if a.cmd in ("lift", "demo", "up", "down", "angle") else None
    sid = a.id if a.id is not None else (cfg.servo_id if cfg else 0)
    try:
        ics = ICS(a.port, a.baud)
    except serial.SerialException as e:
        sys.exit(f"ポート {a.port} を開けません: {e}\n  `ports` で名前を確認し、ICS Manager など他のソフトを閉じてください")
    try:
        if a.cmd == "scan":
            print(f"ID = {ics.read_id()}")
        elif a.cmd == "info":
            pos = ics.read_pos(sid)
            print(f"ID {sid}: 現在角度 {pos} ({(pos - POS_CENTER) / COUNTS_PER_DEG:+.1f}°)")
            print(f"  ストレッチ {ics.read_param(sid, SC_STRETCH)}  スピード {ics.read_param(sid, SC_SPEED)}  "
                  f"電流 {ics.read_param(sid, SC_CURRENT)}  温度値 {ics.read_param(sid, SC_TEMP)} (小さいほど高温)")
            if cfg_path.exists():
                c = LiftConfig.load(cfg_path)
                print(f"  リフト位置 ≈ {c.pos_to_mm(pos):.2f} mm")
        elif a.cmd == "free":
            ics.free(sid); print("脱力しました")
        elif a.cmd == "move":
            print(f"現在 {ics.set_pos(sid, a.pos)} → 指令 {a.pos}")
        elif a.cmd == "set-current":
            print(f"電流制限 = {ics.write_param(sid, SC_CURRENT, a.value)} (≈{a.value / 10:.1f}A。電源を切ると元に戻る)")
        elif a.cmd == "set-speed":
            print(f"スピード = {ics.write_param(sid, SC_SPEED, a.value)} (電源を切ると元に戻る)")
        elif a.cmd == "calib":
            cmd_calib(ics, cfg_path, sid)
        elif a.cmd in ("lift", "up", "down", "angle"):
            if a.cmd == "angle":
                tgt = cfg.angle_to_pos(a.deg)
            else:
                mm = {"lift": getattr(a, "mm", None), "up": cfg.lift_mm, "down": 0.0}[a.cmd]
                tgt = cfg.mm_to_pos(mm)
            cfg.servo_id = sid
            prepare(ics, cfg)
            move_smooth(ics, sid, tgt)
            time.sleep(0.3)
            pos = ics.read_pos(sid)
            print(f"pos {tgt} ({(tgt - POS_CENTER) / COUNTS_PER_DEG:+.1f}°, {cfg.pos_to_mm(tgt):.2f} mm) へ移動。"
                  f"現在 ≈ {cfg.pos_to_mm(pos):.2f} mm")
        elif a.cmd == "demo":
            up, down = cfg.mm_to_pos(a.mm), cfg.mm_to_pos(0.0)
            cfg.servo_id = sid
            prepare(ics, cfg)
            for k in range(a.cycles):
                move_smooth(ics, sid, up); time.sleep(0.8)
                move_smooth(ics, sid, down); time.sleep(0.8)
                print(f"cycle {k + 1}/{a.cycles}")
    except ICSError as e:
        sys.exit(f"通信エラー: {e}")
    except ValueError as e:
        sys.exit(f"エラー: {e}")
    finally:
        ics.close()


if __name__ == "__main__":
    main()
