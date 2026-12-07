#!/usr/bin/python3
"""Chrome Native Messaging host for Bookmark Claude.

Launched automatically by Chrome when the Bookmark Claude extension starts.
Runs a localhost-only HTTP bridge (127.0.0.1:<port>) so macOS shortcuts/scripts
can push bookmark title updates to Chrome in real time.
"""
import datetime
import http.server
import json
import os
import pathlib
import secrets
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid

BASE_DIR = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
TOKEN_PATH = BASE_DIR / ".bridge_token"
LOG_PATH = BASE_DIR / "bridge.log"

stdout_lock = threading.Lock()
pending_lock = threading.Lock()
pending_requests = {}


def log(msg: str) -> None:
    try:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] [pid={os.getpid()}] {msg}\n")
    except Exception:
        pass


def load_port() -> int:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return int(json.load(f).get("port", 47821))
    except Exception:
        return 47821


def ensure_token() -> str:
    if TOKEN_PATH.exists():
        tok = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_urlsafe(24)
    fd = os.open(str(TOKEN_PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok)
    return tok


def send_native_message(payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = struct.pack("<I", len(raw))
    with stdout_lock:
        sys.stdout.buffer.write(header)
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()


def read_native_message():
    raw_len = sys.stdin.buffer.read(4)
    if not raw_len or len(raw_len) < 4:
        return None
    msg_len = struct.unpack("<I", raw_len)[0]
    if msg_len == 0:
        return {}
    raw_msg = sys.stdin.buffer.read(msg_len)
    if not raw_msg or len(raw_msg) < msg_len:
        return None
    return json.loads(raw_msg.decode("utf-8"))


class ReusableThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_handler(bridge_token: str):
    class BridgeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # Silence default stderr logging
            pass

        def _send_json(self, status: int, body: dict):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/health":
                self._send_json(200, {"ok": True, "pid": os.getpid()})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            if self.path != "/update":
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            if self.headers.get("X-Bridge-Token", "") != bridge_token:
                self._send_json(403, {"ok": False, "error": "invalid token"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                data = json.loads(raw.decode("utf-8"))
            except Exception as e:
                self._send_json(400, {"ok": False, "error": f"bad json: {e}"})
                return

            titles = data.get("titles")
            if not isinstance(titles, list):
                self._send_json(400, {"ok": False, "error": "'titles' must be a list"})
                return

            titles = [str(t) for t in titles]
            partial = bool(data.get("partial", False))
            req_id = uuid.uuid4().hex

            evt = threading.Event()
            entry = {"event": evt, "result": None}
            with pending_lock:
                pending_requests[req_id] = entry

            try:
                send_native_message({
                    "type": "update_bookmarks",
                    "reqId": req_id,
                    "titles": titles,
                    "partial": partial,
                })
            except Exception as e:
                with pending_lock:
                    pending_requests.pop(req_id, None)
                log(f"send_native_message failed: {e}")
                self._send_json(500, {"ok": False, "error": str(e)})
                return

            got_ack = evt.wait(timeout=3.0)
            with pending_lock:
                pending_requests.pop(req_id, None)

            if got_ack and entry["result"] is not None:
                self._send_json(200, entry["result"])
            else:
                self._send_json(200, {"ok": True, "queued": True, "titles": titles})

    return BridgeHandler


def start_http_server(port: int, token: str):
    handler = make_handler(token)
    last_err = None
    for _ in range(12):
        try:
            server = ReusableThreadingHTTPServer(("127.0.0.1", port), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            log(f"HTTP bridge listening on 127.0.0.1:{port}")
            return server
        except OSError as e:
            last_err = e
            time.sleep(0.25)
    log(f"Failed to bind 127.0.0.1:{port}: {last_err}")
    return None


def main():
    port = load_port()
    token = ensure_token()
    server = start_http_server(port, token)

    try:
        send_native_message({
            "type": "ready",
            "port": port,
            "httpRunning": server is not None,
        })
    except Exception as e:
        log(f"Initial ready message failed: {e}")
        return

    try:
        while True:
            msg = read_native_message()
            if msg is None:
                log("Chrome closed native messaging pipe; exiting.")
                break

            mtype = msg.get("type")
            if mtype == "ping":
                send_native_message({
                    "type": "pong",
                    "port": port,
                    "httpRunning": server is not None,
                })
            elif mtype == "run_ask":
                text = str(msg.get("text") or "").strip()
                use_clipboard = bool(msg.get("useClipboard", False)) or not text

                def spawn_ask(payload_text=text, clip=use_clipboard):
                    try:
                        cmd = ["/usr/bin/python3", str(BASE_DIR / "ask_bookmark.py")]
                        if clip:
                            cmd.append("--clipboard")
                            subprocess.run(cmd, check=False)
                        else:
                            subprocess.run(cmd, input=payload_text, text=True, check=False)
                    except Exception as e:
                        log(f"spawn_ask failed: {e}")

                threading.Thread(target=spawn_ask, daemon=True).start()
            elif mtype == "ack":
                req_id = msg.get("reqId")
                with pending_lock:
                    entry = pending_requests.get(req_id)
                if entry is not None:
                    entry["result"] = msg
                    entry["event"].set()
    except Exception:
        log("Unhandled error:\n" + traceback.format_exc())
    finally:
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        os._exit(0)


if __name__ == "__main__":
    main()
