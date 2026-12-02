#!/usr/bin/env python3
"""Show what you read in Rakuyomi as your Discord status.

E-readers cannot run Discord, so Rakuyomi sends "now reading" updates over
Wi-Fi to this script, which runs on a computer with the Discord desktop app
open and forwards them to Discord's local Rich Presence (IPC) interface.

Usage:
    python3 relay.py

Then in Rakuyomi: Settings > Discord status relay > http://THIS_PC_IP:6473
Only the Python standard library is needed.
"""

import argparse
import json
import os
import socket
import struct
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

OP_HANDSHAKE, OP_FRAME, OP_CLOSE = 0, 1, 2
MAX_BODY = 16 * 1024
MAX_TEXT = 128  # Discord rejects activity strings longer than this
# public ID of the "Rakuyomi" Discord application; its "logo" art asset is logo.png
DEFAULT_CLIENT_ID = "1577624881481383936"
LOGO_ASSET = "logo"


def ipc_paths():
    if sys.platform == "win32":
        return [rf"\\?\pipe\discord-ipc-{i}" for i in range(10)]
    bases = [os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")] + ["/tmp"]
    # regular, flatpak and snap installs of Discord put the socket in different places
    subdirs = ["", "app/com.discordapp.Discord", ".flatpak/com.discordapp.Discord/xdg-run", "snap.discord"]
    return [
        os.path.join(base, sub, f"discord-ipc-{i}")
        for base in dict.fromkeys(b for b in bases if b)
        for sub in subdirs
        for i in range(10)
    ]


def encode_frame(op, payload):
    data = json.dumps(payload).encode()
    return struct.pack("<II", op, len(data)) + data


def clip(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    return value if len(value) <= MAX_TEXT else value[: MAX_TEXT - 1] + "\u2026"


def build_activity(presence, started_at):
    """Turns a Rakuyomi presence update into a Discord activity, or None to clear."""
    manga = clip(presence.get("manga"))
    if manga is None:
        return None
    activity = {"details": clip("Reading " + manga), "timestamps": {"start": started_at}}
    chapter = clip(presence.get("chapter"))
    if chapter:
        activity["state"] = chapter
    source = clip(presence.get("source"))
    cover = presence.get("cover_url")
    if isinstance(cover, str) and cover.startswith("https://") and len(cover) <= 256:
        activity["assets"] = {"large_image": cover, "large_text": manga,
                              "small_image": LOGO_ASSET, "small_text": source or "Rakuyomi"}
    else:
        activity["assets"] = {"large_image": LOGO_ASSET, "large_text": source or "Rakuyomi"}
    return activity


class DiscordIpc:
    def __init__(self, client_id):
        self.client_id = client_id
        self.conn = None

    def _connect(self):
        for path in ipc_paths():
            try:
                if sys.platform == "win32":
                    conn = open(path, "r+b", buffering=0)
                else:
                    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    conn.connect(path)
            except OSError:
                continue
            self.conn = conn
            self._send(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
            op, reply = self._recv()
            if op == OP_CLOSE or reply.get("evt") == "ERROR":
                self.close()
                raise RuntimeError(f"Discord refused the connection: {reply}")
            return
        raise RuntimeError("Discord desktop app not found. Is it running on this computer?")

    def _send(self, op, payload):
        frame = encode_frame(op, payload)
        if sys.platform == "win32":
            self.conn.write(frame)
        else:
            self.conn.sendall(frame)

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.conn.read(n - len(buf)) if sys.platform == "win32" else self.conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("Discord closed the connection")
            buf += chunk
        return buf

    def _recv(self):
        op, length = struct.unpack("<II", self._read(8))
        return op, json.loads(self._read(length) or b"{}")

    def set_activity(self, activity):
        # one reconnect attempt covers Discord being restarted while we run
        for attempt in (1, 2):
            try:
                if self.conn is None:
                    self._connect()
                self._send(OP_FRAME, {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": os.getpid(), "activity": activity},
                    "nonce": str(uuid.uuid4()),
                })
                self._recv()
                return
            except (OSError, ConnectionError, struct.error, ValueError):
                self.close()
                if attempt == 2:
                    raise

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
        self.conn = None


class Relay:
    def __init__(self, ipc, idle_seconds):
        self.ipc = ipc
        self.idle_seconds = idle_seconds
        self.lock = threading.Lock()
        self.current_manga = None
        self.started_at = 0
        self.last_update = 0.0

    def update(self, presence):
        with self.lock:
            manga = presence.get("manga")
            if manga != self.current_manga:
                self.current_manga = manga
                self.started_at = int(time.time())
            self.last_update = time.monotonic()
            activity = build_activity(presence, self.started_at)
            self.ipc.set_activity(activity)
            print(f"status: {activity['details'] + ' / ' + activity.get('state', '') if activity else 'cleared'}")

    def clear_when_idle(self):
        # the e-reader may sleep or lose Wi-Fi without saying goodbye
        while True:
            time.sleep(30)
            with self.lock:
                idle = time.monotonic() - self.last_update > self.idle_seconds
                if self.current_manga is not None and idle:
                    try:
                        self.ipc.set_activity(None)
                        print("status: cleared (idle)")
                    except Exception as e:
                        print(f"could not clear status: {e}")
                    self.current_manga = None


def make_handler(relay):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/presence":
                return self._reply(404, "not found")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                return self._reply(413, "body too large or empty")
            try:
                presence = json.loads(self.rfile.read(length))
                if not isinstance(presence, dict):
                    raise ValueError("expected a JSON object")
            except ValueError as e:
                return self._reply(400, f"bad JSON: {e}")
            try:
                relay.update(presence)
            except Exception as e:
                print(f"error: {e}")
                return self._reply(502, str(e))
            self._reply(204, "")

        def do_GET(self):
            self._reply(200, "Rakuyomi Discord relay is running")

        def _reply(self, code, text):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client-id", default=os.environ.get("RAKUYOMI_DISCORD_CLIENT_ID", DEFAULT_CLIENT_ID),
                        help="Discord application ID (default: the official Rakuyomi app)")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all)")
    parser.add_argument("--port", type=int, default=6473)
    parser.add_argument("--idle-minutes", type=float, default=15,
                        help="clear the status after this long without updates")
    args = parser.parse_args()
    relay = Relay(DiscordIpc(args.client_id), args.idle_minutes * 60)
    threading.Thread(target=relay.clear_when_idle, daemon=True).start()
    # shortcut: no auth, anyone on your Wi-Fi can set your status text; add a token if you use shared networks
    server = HTTPServer((args.host, args.port), make_handler(relay))
    print(f"Relay running. In Rakuyomi set Discord status relay to: http://{lan_ip()}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            relay.ipc.set_activity(None)
        except Exception:
            pass


if __name__ == "__main__":
    main()
