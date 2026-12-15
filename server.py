"""server.py - run this file to start GATHER:   python server.py

It does two jobs: serve the web pages in /static, and answer the
/api/... requests that the pages send (using database.py).
Only Python's standard library is used - nothing to install.
"""
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import database as db

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

# ---- login sessions (kept in memory: restarting the server logs everyone out)
COOKIE_NAME = "gather_session"
SESSION_SECONDS = 8 * 60 * 60
MAX_FAILS, LOCK_SECONDS = 5, 30          # 5 wrong passwords -> wait 30 seconds
SESSIONS = {}                            # token -> expiry time
FAILS = {}                               # client address -> (wrong attempts, locked until)
SESSION_LOCK = threading.Lock()


def new_session():
    token = secrets.token_urlsafe(32)
    with SESSION_LOCK:
        SESSIONS[token] = time.time() + SESSION_SECONDS
    return token


def session_valid(token):
    with SESSION_LOCK:
        expiry = SESSIONS.get(token)
        if expiry and expiry < time.time():
            del SESSIONS[token]
            expiry = None
        return expiry is not None


def end_session(token):
    with SESSION_LOCK:
        SESSIONS.pop(token, None)


def handle_api(conn, method, path, query, body):
    """Match the request to a database action. Returns data to send as JSON."""
    event_id = int(query["event_id"][0]) if query.get("event_id", [""])[0] else None

    if path == "/events" and method == "GET":
        return db.event_summaries(conn)
    if path == "/events" and method == "POST":
        new_id, _ = db.save_event(conn, body)
        return {"id": new_id}

    m = re.fullmatch(r"/events/(\d+)", path)
    if m and method == "PUT":
        _, promoted = db.save_event(conn, body, int(m.group(1)))
        return {"promoted": promoted}
    if m and method == "DELETE":
        db.delete_event(conn, int(m.group(1)))
        return {"ok": True}

    m = re.fullmatch(r"/events/(\d+)/participants", path)
    if m and method == "GET":
        eid = int(m.group(1))
        db.get_event(conn, eid)
        return {"event": db.event_summaries(conn, eid)[0],
                "participants": db.list_participants(conn, eid)}
    if m and method == "POST":
        _, status = db.register(conn, int(m.group(1)), body)
        return {"status": status}

    m = re.fullmatch(r"/participants/(\d+)", path)
    if m and method == "DELETE":
        return {"promoted": db.remove_participant(conn, int(m.group(1)))}
    m = re.fullmatch(r"/participants/(\d+)/(check-in|undo-check-in)", path)
    if m and method == "POST":
        action = db.check_in if m.group(2) == "check-in" else db.undo_check_in
        action(conn, int(m.group(1)))
        return {"ok": True}

    if path == "/summary" and method == "GET":
        return db.summary(conn, event_id)
    if path == "/export.csv" and method == "GET":
        return ("csv", db.export_csv(conn, event_id))
    if path == "/sample-data" and method == "POST":
        db.load_sample(conn)
        return {"ok": True}
    if path == "/sample-data" and method == "DELETE":
        db.remove_sample(conn)
        return {"ok": True}

    raise db.AppError("Unknown request.", 404)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"  {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

    def send_bytes(self, data, content_type, status=200, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200, extra_headers=None):
        self.send_bytes(json.dumps(data).encode(), "application/json", status, extra_headers)

    def session_token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else ""

    def signup(self, conn, body):
        """Create a new account, then log that person in."""
        db.create_account(conn, body.get("username", ""), body.get("password", ""))
        conn.commit()
        cookie = (f"{COOKIE_NAME}={new_session()}; Path=/; HttpOnly; SameSite=Strict; "
                  f"Max-Age={SESSION_SECONDS}")
        self.send_json({"ok": True}, 200, {"Set-Cookie": cookie})

    def login(self, conn, body):
        """Check the password. On success start a session and send it as a cookie."""
        who = self.client_address[0]
        count, locked_until = FAILS.get(who, (0, 0))
        if locked_until > time.time():
            raise db.AppError(f"Too many wrong attempts. Wait {int(locked_until - time.time()) + 1} seconds.", 429)
        if not db.check_login(conn, body.get("username", ""), body.get("password", "")):
            count += 1
            FAILS[who] = (0, time.time() + LOCK_SECONDS) if count >= MAX_FAILS else (count, 0)
            raise db.AppError("Wrong username or password.", 401)
        FAILS.pop(who, None)
        cookie = (f"{COOKIE_NAME}={new_session()}; Path=/; HttpOnly; SameSite=Strict; "
                  f"Max-Age={SESSION_SECONDS}")
        self.send_json({"ok": True}, 200, {"Set-Cookie": cookie})

    def handle_any(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            return self.serve_static(parsed.path)
        conn = db.connect()
        try:
            body = {}
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                try:
                    body = json.loads(self.rfile.read(length))
                except ValueError:
                    raise db.AppError("The request was not valid JSON.")
            api_path = parsed.path[4:]
            if api_path == "/login" and self.command == "POST":
                return self.login(conn, body)
            if api_path == "/signup" and self.command == "POST":
                return self.signup(conn, body)
            if api_path == "/logout" and self.command == "POST":
                end_session(self.session_token())
                return self.send_json({"ok": True}, 200,
                                      {"Set-Cookie": f"{COOKIE_NAME}=; Path=/; HttpOnly; Max-Age=0"})
            if not session_valid(self.session_token()):      # everything below needs a login
                raise db.AppError("Please log in first.", 401)
            if api_path == "/me" and self.command == "GET":
                return self.send_json({"ok": True})
            result = handle_api(conn, self.command, api_path,
                                parse_qs(parsed.query), body)
            conn.commit()
            if isinstance(result, tuple):       # CSV download
                self.send_bytes(result[1].encode("utf-8-sig"), "text/csv; charset=utf-8", 200,
                                {"Content-Disposition": 'attachment; filename="gather-participants.csv"'})
            else:
                self.send_json(result)
        except db.AppError as error:
            conn.rollback()
            self.send_json({"error": error.message}, error.status)
        except Exception:
            conn.rollback()
            traceback.print_exc()
            self.send_json({"error": "Unexpected server error. See the terminal."}, 500)
        finally:
            conn.close()

    def serve_static(self, path):
        name = "index.html" if path == "/" else path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, name))
        if not full.startswith(STATIC_DIR + os.sep) or not os.path.isfile(full):
            return self.send_bytes(b"Not found", "text/plain", 404)
        with open(full, "rb") as f:
            self.send_bytes(f.read(), mimetypes.guess_type(full)[0] or "application/octet-stream")

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    db.init_db()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        sys.exit(f"Port {port} is busy. Try:  python server.py {port + 1}")
    url = f"http://127.0.0.1:{port}"
    print(f"GATHER is running at {url}  (press Ctrl+C to stop)")
    print("Log in with the admin account (see README.md).")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
