import socket
import threading
import time
import unittest

import k390ew

ADDRESS = bytes.fromhex("001122334455")  # made up
CODE = bytes.fromhex("065602cd")

# Commands recorded from the maker's service: nonce, check bytes, key, state, fan.
FITS = [
    ("d61a", "7bbf9dd4", 0x09, 0xC9, 0x06),
    ("a920", "53a387c5", 0x09, 0xCA, 0x05),
    ("a467", "95739e24", 0x09, 0xCB, 0x05),
    ("1983", "273d8427", 0x09, 0xCC, 0x06),
    ("d7d1", "31e37967", 0x0A, 0xC9, 0x04),
    ("9576", "9692ce63", 0x0B, 0xCB, 0x06),
    ("b5e7", "2503b1b5", 0x0C, 0xC9, 0x04),
    ("7193", "8dc31ddd", 0x0C, 0xD9, 0x04),
    ("bc89", "cef041cf", 0x0D, 0xB1, 0x04),
    ("ec03", "788e5969", 0x0D, 0xB9, 0x04),
    ("16e5", "845e0bfd", 0x0D, 0xB9, 0x04),
    ("3f96", "609cfaa5", 0x0D, 0xC1, 0x06),
]
# Recorded the same way, but the rule in check_digits() does NOT give these.
DOES_NOT_FIT = [
    ("16a9", "48af5561", 0x06, 0xA9, 0x00),
    ("68e8", "f1d6bb06", 0x06, 0xA9, 0x18),
    ("01c9", "630ad1fd", 0x07, 0xA9, 0x10),
    ("f779", "0d148b67", 0x07, 0xA9, 0x14),
]


def status(nonce, kind, state, fan_byte, address=ADDRESS):
    """A 26-byte message as the remote sends it (check bytes left at zero)."""
    return (
        bytes((0xFF, 0xFF, 0x00, 0x1A)) + nonce + bytes(4) + bytes((kind, 0x00)) + address
        + bytes((0x01, 0x06, 0x56, 0xCD, 0x02, state, fan_byte, 0x00))
    )


class TestBytes(unittest.TestCase):
    def test_check_digits_fit_the_recorded_commands(self):
        for nonce, want, key, state, fan in FITS:
            n = bytes.fromhex(nonce)
            self.assertEqual(k390ew.check_digits(n[0], n[1], key, state, fan).hex(), want)

    def test_known_gap_in_the_rule(self):
        # Kept so nobody mistakes the rule for the whole answer.
        for nonce, want, key, state, fan in DOES_NOT_FIT:
            n = bytes.fromhex(nonce)
            self.assertNotEqual(k390ew.check_digits(n[0], n[1], key, state, fan).hex(), want)

    def test_build_command_layout(self):
        f = k390ew.build_command(ADDRESS, CODE, 0x0D, 0xB9, 0x04, nonce=bytes.fromhex("ec03"))
        self.assertEqual(f.hex(), "ffff0019ec03788e59690900" + ADDRESS.hex() + "065602cd0db904")
        self.assertEqual(len(f), 25)

    def test_settings_round_trip(self):
        for power in (True, False):
            for mode in k390ew.MODES:
                for temp in range(16, 31):
                    for fan in k390ew.FANS:
                        for swing in (True, False):
                            s, fb = k390ew.encode_settings(power, mode, temp, fan, swing, vane=2)
                            got = k390ew.decode_settings(s, fb)
                            self.assertEqual(
                                (got["power"], got["mode"], got["temp"], got["fan"], got["swing"], got["vane"]),
                                (power, mode, temp, fan, swing, 2),
                            )

    def test_recorded_state_bytes(self):
        self.assertEqual(k390ew.decode_settings(0xA9, 0x00)["temp"], 26)
        got = k390ew.decode_settings(0xB9, 0x04)
        self.assertEqual((got["power"], got["mode"], got["temp"], got["swing"]), (True, "cool", 27, True))
        self.assertFalse(k390ew.decode_settings(0xB1, 0x04)["power"])

    def test_bad_settings_refused(self):
        for bad in (dict(temp=15), dict(temp=31), dict(mode="warm"), dict(fan="9")):
            args = dict(power=True, mode="cool", temp=24, fan="auto")
            args.update(bad)
            with self.assertRaises(ValueError):
                k390ew.encode_settings(**args)

    def test_split_frames(self):
        a = status(b"\x01\x02", 0x0B, 0xB9, 0x04)
        b = k390ew.KEEPALIVES[0]
        frames, rest = k390ew.split_frames(b"\x00junk" + a + b + a[:10])
        self.assertEqual(frames, [a, b])
        self.assertEqual(rest, a[:10])

    def test_parse_status(self):
        st = k390ew.parse_status(status(b"\x01\x02", 0x0A, 0xC9, 0x06))
        self.assertEqual(st["address"], ADDRESS)
        self.assertEqual(st["code"], CODE)
        self.assertEqual((st["temp"], st["fan"], st["swing"]), (28, "2", True))
        self.assertIsNone(k390ew.parse_status(k390ew.KEEPALIVES[0]))


class TestLine(unittest.TestCase):
    def test_register_learn_send_and_ack(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.close()
        remote = k390ew.Remote(port=port, host="127.0.0.1")
        remote.start()
        time.sleep(0.3)
        fake = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.assertEqual(fake.recv(64), k390ew.REGISTER)
        fake.sendall(status(b"\x58\xdb", 0x02, 0xB1, 0x04))
        time.sleep(0.2)
        self.assertEqual(remote.address, ADDRESS)
        self.assertFalse(remote.settings["power"])
        got = {}

        def answer():
            f = fake.recv(64)
            got["frame"] = f
            fake.sendall(status(f[4:6], 0x0A, f[23], f[24]))

        threading.Thread(target=answer, daemon=True).start()
        self.assertTrue(remote.set(power=True, temp=24))
        f = got["frame"]
        self.assertEqual((f[10], f[12:18], f[18:22], f[22]), (0x09, ADDRESS, CODE, k390ew.KEY_POWER))
        self.assertEqual(k390ew.decode_settings(f[23], f[24])["temp"], 24)
        self.assertEqual(f[6:10], k390ew.check_digits(f[4], f[5], f[22], f[23], f[24]))
        self.assertTrue(remote.settings["power"])
        fake.close()
        time.sleep(0.2)
        with self.assertRaises(k390ew.RemoteError):
            remote.set(power=False)


if __name__ == "__main__":
    unittest.main()
