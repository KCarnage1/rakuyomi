"""Run: python3 -m unittest tools/discord-presence/test_relay.py (Linux/macOS)."""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import HTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import relay  # noqa: E402


class FakeDiscord:
    """Accepts one IPC client, answers the handshake and records frames."""

    def __init__(self, path):
        self.frames = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(1)
        threading.Thread(target=self._serve, daemon=True).start()

    def _read(self, conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError
            buf += chunk
        return buf

    def _serve(self):
        conn, _ = self.server.accept()
        while True:
            try:
                op, length = struct.unpack("<II", self._read(conn, 8))
                payload = json.loads(self._read(conn, length))
            except ConnectionError:
                return
            self.frames.append((op, payload))
            conn.sendall(relay.encode_frame(1, {"evt": "READY" if op == 0 else None, "data": {}}))


class RelayTest(unittest.TestCase):
    def test_build_activity(self):
        activity = relay.build_activity(
            {"manga": "Frieren", "chapter": "Ch. 42", "source": "MangaDex",
             "cover_url": "https://example.com/c.jpg"}, 100)
        self.assertEqual(activity["details"], "Reading Frieren")
        self.assertEqual(activity["state"], "Ch. 42")
        self.assertEqual(activity["assets"]["large_image"], "https://example.com/c.jpg")
        self.assertIsNone(relay.build_activity({"manga": None}, 0))
        self.assertEqual(activity["assets"]["small_image"], relay.LOGO_ASSET)
        self.assertEqual(relay.build_activity({"manga": "X", "cover_url": "http://insecure"}, 0)["assets"],
                         {"large_image": relay.LOGO_ASSET, "large_text": "Rakuyomi"})
        self.assertLessEqual(len(relay.build_activity({"manga": "x" * 500}, 0)["details"]), 128)

    def test_http_to_discord_ipc(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["XDG_RUNTIME_DIR"] = tmp
            discord = FakeDiscord(os.path.join(tmp, "discord-ipc-0"))
            server = HTTPServer(("127.0.0.1", 0), relay.make_handler(
                relay.Relay(relay.DiscordIpc("123"), 900)))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}/presence"

            def post(body):
                req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
                return urllib.request.urlopen(req).status

            self.assertEqual(post({"manga": "Frieren", "chapter": "Ch. 42"}), 204)
            self.assertEqual(post({"manga": None}), 204)
            server.shutdown()

            self.assertEqual(discord.frames[0], (0, {"v": 1, "client_id": "123"}))
            first = discord.frames[1][1]
            self.assertEqual(first["cmd"], "SET_ACTIVITY")
            self.assertEqual(first["args"]["activity"]["details"], "Reading Frieren")
            self.assertIsNone(discord.frames[2][1]["args"]["activity"])


if __name__ == "__main__":
    unittest.main()
