"""Local control of a Chunghop K-390EW Wi-Fi air conditioner remote.

The remote keeps one TCP connection open to its maker's service and takes
commands over it. This module plays the service's part on your own network,
so the remote can be used without the cloud.

Standard library only. See PROTOCOL.md for what is known and what is not.
"""

from __future__ import annotations

import os
import socket
import threading
import time

DEFAULT_PORT = 3003

# Sent by the service as soon as the remote connects, before the remote has
# said anything. Recorded once and replayed as it is.
REGISTER = bytes.fromhex("ffff001158db4011683f0058db413b58db")

# Sent by the service about once a minute. The remote echoes each one.
KEEPALIVES = tuple(
    bytes.fromhex(x)
    for x in (
        "ffff000b9a5142be4fe6ff",
        "ffff000b97beac020004ff",
        "ffff000b36129f9def47ff",
        "ffff000b87f7d59dd411ff",
        "ffff000b3d7d11e5a265ff",
    )
)

KEY_STEP = 0x06  # move the louvre one notch
KEY_SWING = 0x07
KEY_MODE = 0x09
KEY_TEMP_DOWN = 0x0A
KEY_FAN = 0x0B
KEY_TEMP_UP = 0x0C
KEY_POWER = 0x0D

MODES = {"auto": 0, "cool": 1, "dry": 2, "fan": 3, "heat": 4}
FANS = {"auto": 0, "1": 1, "2": 2, "3": 3}
_MODE_NAMES = {v: k for k, v in MODES.items()}
_FAN_NAMES = {v: k for k, v in FANS.items()}

TYPE_COMMAND = 0x09
TYPE_ACK = 0x0A
TYPE_STATUS = 0x0B


class RemoteError(Exception):
    pass


def encode_settings(power, mode, temp, fan="auto", swing=False, vane=0):
    """Return the (state, fan) byte pair for these settings."""
    if mode not in MODES:
        raise ValueError("unknown mode: %r" % (mode,))
    if str(fan) not in FANS:
        raise ValueError("unknown fan speed: %r" % (fan,))
    if not 16 <= int(temp) <= 30:
        raise ValueError("temperature must be 16 to 30")
    state = ((int(temp) - 16) << 4) | (0x08 if power else 0) | MODES[mode]
    fan_byte = FANS[str(fan)] | (0x04 if swing else 0) | ((int(vane) & 0x03) << 3)
    return state, fan_byte


def decode_settings(state, fan_byte):
    """Turn a (state, fan) byte pair back into settings."""
    return {
        "power": bool(state & 0x08),
        "mode": _MODE_NAMES.get(state & 0x07),
        "temp": 16 + (state >> 4),
        "fan": _FAN_NAMES[fan_byte & 0x03],
        "swing": bool(fan_byte & 0x04),
        "vane": (fan_byte >> 3) & 0x03,
    }


def check_digits(r0, r1, key, state, fan_byte):
    """The four check bytes of a command, by the rule that fits most of the
    service's own commands. It does not fit all of them: see PROTOCOL.md."""
    return bytes(
        (
            (r0 + r1 + fan_byte + 133) & 0xFF,
            (r0 + 3 * r1 + fan_byte + 149) & 0xFF,
            (r0 + 4 * r1 + key + fan_byte + 80) & 0xFF,
            (r0 + 5 * r1 + key + state + fan_byte + 164) & 0xFF,
        )
    )


def build_command(address, code, key, state, fan_byte, nonce=None):
    """Build one 25-byte command.

    address: the remote's 6-byte address, as it sends it in its own messages.
    code: 4 bytes naming the appliance and code set (see code_from_status).
    nonce: 2 bytes, random when left out. The remote repeats them in its answer.
    """
    if len(address) != 6 or len(code) != 4:
        raise ValueError("address must be 6 bytes and code 4 bytes")
    r0, r1 = nonce if nonce is not None else os.urandom(2)
    return (
        bytes((0xFF, 0xFF, 0x00, 0x19, r0, r1))
        + check_digits(r0, r1, key, state, fan_byte)
        + bytes((TYPE_COMMAND, 0x00))
        + bytes(address)
        + bytes(code)
        + bytes((key, state, fan_byte))
    )


def code_from_status(frame):
    """The 4 code bytes a command needs, taken from one of the remote's own
    26-byte messages. The last two bytes change places."""
    return bytes((frame[19], frame[20], frame[22], frame[21]))


def split_frames(buffer):
    """Cut whole messages off the front of a byte buffer.

    Returns (frames, rest). Every message starts FF FF and then carries its
    whole length in two bytes.
    """
    frames = []
    buf = bytes(buffer)
    while len(buf) >= 4:
        if buf[0] != 0xFF or buf[1] != 0xFF:
            buf = buf[1:]
            continue
        n = (buf[2] << 8) | buf[3]
        if n < 6 or n > 512:
            buf = buf[2:]
            continue
        if len(buf) < n:
            break
        frames.append(buf[:n])
        buf = buf[n:]
    return frames, buf


def parse_status(frame):
    """Read one of the remote's 26-byte messages. None if it is another kind."""
    if len(frame) != 0x1A or frame[18] != 0x01:
        return None
    if frame[10] not in (TYPE_ACK, TYPE_STATUS, 0x02):
        return None
    out = decode_settings(frame[23], frame[24])
    out.update(
        type=frame[10],
        nonce=bytes(frame[4:6]),
        address=bytes(frame[12:18]),
        code=code_from_status(frame),
        state=frame[23],
        fan_byte=frame[24],
    )
    return out


class Remote:
    """Waits for one remote to connect, keeps the line open and sends commands.

    What `settings` holds is what the remote last said it sent. The remote only
    sends infrared: nothing tells it what the air conditioner is really doing.
    """

    def __init__(self, port=DEFAULT_PORT, host="0.0.0.0", allow=None, log=None):
        self.port, self.host, self.allow = port, host, allow
        self.log = log or (lambda msg: None)
        self.settings = None
        self.address = None
        self.code = None
        self._conn = None
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._acks = {}
        self._last_rx = 0.0

    @property
    def connected(self):
        return self._conn is not None

    def start(self):
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def send(self, key, state, fan_byte, timeout=9.0):
        """Send one key press with the settings that should follow it.
        Returns True when the remote acknowledged it."""
        with self._lock:
            conn, address, code = self._conn, self.address, self.code
        if conn is None:
            raise RemoteError("the remote is not connected")
        if address is None:
            raise RemoteError("the remote has not sent its first message yet")
        frame = build_command(address, code, key, state, fan_byte)
        done = threading.Event()
        with self._lock:
            self._acks[frame[4:6]] = done
        try:
            with self._send_lock:
                conn.sendall(frame)
            return done.wait(timeout)
        except OSError:
            raise RemoteError("lost the connection to the remote") from None
        finally:
            with self._lock:
                self._acks.pop(frame[4:6], None)

    def set(self, **changes):
        """Change some settings, for example set(power=True, temp=24).

        The key sent is the one a person would press for the first setting
        that differs; the whole new state goes with it.
        """
        with self._lock:
            if self.settings is None:
                raise RemoteError("the remote has not reported its settings yet")
            cur = {k: self.settings[k] for k in ("power", "mode", "temp", "fan", "swing", "vane")}
        new = dict(cur, **changes)
        new["fan"] = str(new["fan"])
        state, fan_byte = encode_settings(**new)
        if new["power"] != cur["power"]:
            key = KEY_POWER
        elif new["mode"] != cur["mode"]:
            key = KEY_MODE
        elif new["fan"] != cur["fan"]:
            key = KEY_FAN
        elif new["swing"] != cur["swing"]:
            key = KEY_SWING
        elif new["vane"] != cur["vane"]:
            key = KEY_STEP
        elif new["temp"] < cur["temp"]:
            key = KEY_TEMP_DOWN
        else:
            key = KEY_TEMP_UP if new["temp"] > cur["temp"] else KEY_POWER
        return self.send(key, state, fan_byte)

    # ---- the connection

    def _accept_loop(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(2)
        self.log("waiting for the remote on port %d" % self.port)
        while True:
            try:
                conn, peer = srv.accept()
            except OSError:
                time.sleep(1)
                continue
            if self.allow and peer[0] not in self.allow:
                conn.close()
                continue
            with self._lock:
                old, self._conn, self._last_rx = self._conn, conn, time.time()
            if old is not None:
                try:
                    old.close()
                except OSError:
                    pass
            self.log("remote connected")
            threading.Thread(target=self._reader, args=(conn,), daemon=True).start()
            time.sleep(2)
            try:
                with self._send_lock:
                    conn.sendall(REGISTER)
            except OSError:
                continue
            threading.Thread(target=self._keepalive, args=(conn,), daemon=True).start()

    def _reader(self, conn):
        buf = b""
        try:
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                with self._lock:
                    self._last_rx = time.time()
                frames, buf = split_frames(buf + data)
                for frame in frames:
                    self._on_frame(frame)
        except OSError:
            pass
        with self._lock:
            if self._conn is conn:
                self._conn = None
        try:
            conn.close()
        except OSError:
            pass
        self.log("remote disconnected")

    def _on_frame(self, frame):
        st = parse_status(frame)
        if st is None:
            return
        with self._lock:
            self.address, self.code = st["address"], st["code"]
            self.settings = st
            done = self._acks.get(st["nonce"])
        if done is not None and st["type"] == TYPE_ACK:
            done.set()

    def _keepalive(self, conn):
        i = 0
        while True:
            time.sleep(60)
            with self._lock:
                if self._conn is not conn:
                    return
                quiet = time.time() - self._last_rx > 200
            try:
                if quiet:  # nothing heard for over 3 minutes: drop it, the remote reconnects
                    conn.shutdown(socket.SHUT_RDWR)
                    return
                with self._send_lock:
                    conn.sendall(KEEPALIVES[i % len(KEEPALIVES)])
                i += 1
            except OSError:
                return


def _main():
    import argparse

    ap = argparse.ArgumentParser(description="Wait for a K-390EW remote and show what it reports.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--allow", action="append", help="only take a connection from this IP (may repeat)")
    args = ap.parse_args()
    remote = Remote(port=args.port, allow=args.allow, log=print)
    remote.start()
    last = None
    while True:
        time.sleep(1)
        s = remote.settings
        if s is None:
            continue
        now = {k: s[k] for k in ("power", "mode", "temp", "fan", "swing", "vane")}
        if now != last:
            print(now)
            last = now


if __name__ == "__main__":
    _main()
