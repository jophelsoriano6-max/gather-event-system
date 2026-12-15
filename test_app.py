"""Run with:  python test_app.py
Uses a temporary database, so your real gather.db is never touched."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import database as db
import server

db.DB_PATH = os.path.join(tempfile.mkdtemp(), "test.db")
db.init_db()


def person(n):
    return {"name": f"Person {n}", "email": f"p{n}@example.com", "phone": "0917 123 4567"}


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect()
        self.conn.execute("DELETE FROM events")
        self.event, _ = db.save_event(self.conn, {"name": "Test", "date": "2020-01-01T10:00",
                                                  "venue": "Hall", "capacity": 2})

    def tearDown(self):
        self.conn.commit()
        self.conn.close()

    def status(self, pid):
        return self.conn.execute("SELECT status FROM participants WHERE id=?", (pid,)).fetchone()[0]

    def test_duplicate_email_blocked_case_insensitive(self):
        db.register(self.conn, self.event, person(1))
        with self.assertRaises(db.AppError):
            db.register(self.conn, self.event, dict(person(1), email="P1@Example.com"))

    def test_validation(self):
        for bad in (dict(person(1), name=" "), dict(person(1), email="nope"), dict(person(1), phone="abc")):
            with self.assertRaises(db.AppError):
                db.register(self.conn, self.event, bad)

    def test_waitlist_and_auto_promotion(self):
        a, s1 = db.register(self.conn, self.event, person(1))
        b, _ = db.register(self.conn, self.event, person(2))
        c, s3 = db.register(self.conn, self.event, person(3))
        d, _ = db.register(self.conn, self.event, person(4))
        self.assertEqual((s1, s3), ("confirmed", "waitlisted"))
        self.assertEqual(db.remove_participant(self.conn, a), ["Person 3"])  # first in line
        self.assertEqual(self.status(c), "confirmed")
        self.assertEqual(self.status(d), "waitlisted")

    def test_capacity_increase_promotes_and_decrease_blocked(self):
        db.register(self.conn, self.event, person(1))
        db.register(self.conn, self.event, person(2))
        c, _ = db.register(self.conn, self.event, person(3))
        base = {"name": "Test", "date": "2020-01-01T10:00", "venue": "Hall"}
        with self.assertRaises(db.AppError):
            db.save_event(self.conn, dict(base, capacity=1), self.event)
        _, promoted = db.save_event(self.conn, dict(base, capacity=3), self.event)
        self.assertEqual(promoted, ["Person 3"])
        self.assertEqual(self.status(c), "confirmed")

    def test_check_in_and_undo(self):
        a, _ = db.register(self.conn, self.event, person(1))
        db.register(self.conn, self.event, person(2))
        c, _ = db.register(self.conn, self.event, person(3))
        db.check_in(self.conn, a)
        with self.assertRaises(db.AppError):
            db.check_in(self.conn, a)               # twice
        with self.assertRaises(db.AppError):
            db.check_in(self.conn, c)               # waitlisted
        self.assertEqual(db.summary(self.conn)["totals"]["attended"], 1)
        db.undo_check_in(self.conn, a)
        self.assertEqual(db.summary(self.conn)["totals"]["attended"], 0)

    def test_no_show_rate_uses_real_numbers(self):
        a, _ = db.register(self.conn, self.event, person(1))
        db.register(self.conn, self.event, person(2))
        db.check_in(self.conn, a)                   # event date is in the past
        t = db.summary(self.conn)["totals"]
        self.assertEqual((t["no_shows"], t["no_show_rate"], t["attendance_rate"]), (1, 50.0, 50.0))

    def test_future_event_has_no_no_show_rate(self):
        db.save_event(self.conn, {"name": "Future", "date": "2999-01-01T10:00", "venue": "X", "capacity": 5})
        future = [e for e in db.summary(self.conn)["events"] if e["name"] == "Future"][0]
        self.assertIsNone(future["no_shows"])

    def test_sample_data_load_and_remove(self):
        db.load_sample(self.conn)
        self.assertEqual(len(db.summary(self.conn)["events"]), 3)
        db.remove_sample(self.conn)
        self.assertEqual(len(db.summary(self.conn)["events"]), 1)

    def test_csv_export(self):
        db.register(self.conn, self.event, person(1))
        lines = db.export_csv(self.conn).strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("p1@example.com", lines[1])


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    cookie = ""

    def raw_call(self, method, path, body=None, cookie=""):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def login(self, username=db.DEFAULT_USERNAME, password=db.DEFAULT_PASSWORD):
        status, headers, raw = self.raw_call("POST", "/api/login",
                                             {"username": username, "password": password})
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        return status, cookie

    def call(self, method, path, body=None):
        """Same as raw_call, but logged in as the admin."""
        if not HttpTest.cookie:
            HttpTest.cookie = self.login()[1]
        return self.raw_call(method, path, body, HttpTest.cookie)

    def test_full_flow_over_http(self):
        status, _, raw = self.call("POST", "/api/events",
                                   {"name": "HTTP", "date": "2999-05-05T09:00", "venue": "V", "capacity": 1})
        self.assertEqual(status, 200)
        eid = json.loads(raw)["id"]
        self.assertEqual(self.call("POST", f"/api/events/{eid}/participants", person(1))[0], 200)
        self.assertEqual(self.call("POST", f"/api/events/{eid}/participants", person(1))[0], 409)
        self.assertEqual(json.loads(self.call("POST", f"/api/events/{eid}/participants", person(2))[2])["status"],
                         "waitlisted")
        people = json.loads(self.call("GET", f"/api/events/{eid}/participants")[2])["participants"]
        self.assertEqual(self.call("POST", f"/api/participants/{people[0]['id']}/check-in")[0], 200)
        self.assertEqual(self.call("DELETE", f"/api/participants/{people[0]['id']}")[0], 200)
        people = json.loads(self.call("GET", f"/api/events/{eid}/participants")[2])["participants"]
        self.assertEqual(people[0]["status"], "confirmed")          # promoted
        status, headers, raw = self.call("GET", f"/api/export.csv?event_id={eid}")
        self.assertEqual((status, headers["Content-Type"].split(";")[0]), (200, "text/csv"))
        self.assertIn(b"p2@example.com", raw)
        self.assertEqual(self.call("DELETE", f"/api/events/{eid}")[0], 200)

    def test_api_is_locked_without_login(self):
        for method, path in (("GET", "/api/events"), ("GET", "/api/summary"),
                             ("GET", "/api/export.csv"), ("POST", "/api/sample-data"),
                             ("DELETE", "/api/events/1"), ("GET", "/api/me")):
            self.assertEqual(self.raw_call(method, path)[0], 401, path)
        self.assertEqual(self.raw_call("GET", "/api/events", cookie="gather_session=fake")[0], 401)

    def test_login_logout(self):
        server.FAILS.clear()
        self.assertEqual(self.login(password="wrong")[0], 401)
        self.assertEqual(self.login(username="nobody")[0], 401)
        status, cookie = self.login()
        self.assertEqual(status, 200)
        self.assertEqual(self.raw_call("GET", "/api/me", cookie=cookie)[0], 200)
        self.assertEqual(self.raw_call("POST", "/api/logout", cookie=cookie)[0], 200)
        self.assertEqual(self.raw_call("GET", "/api/me", cookie=cookie)[0], 401)   # session is gone

    def test_too_many_wrong_passwords_locks_for_a_while(self):
        server.FAILS.clear()
        for _ in range(server.MAX_FAILS):
            self.assertEqual(self.login(password="wrong")[0], 401)
        self.assertEqual(self.login()[0], 429)          # even the right password must wait
        server.FAILS.clear()
        self.assertEqual(self.login()[0], 200)

    def test_signup_creates_account_and_logs_in(self):
        server.FAILS.clear()
        status, headers, _ = self.raw_call("POST", "/api/signup", {"username": "newuser", "password": "secret1"})
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.raw_call("GET", "/api/me", cookie=cookie)[0], 200)      # signed in right away
        self.assertEqual(self.login("newuser", "secret1")[0], 200)                    # can log in later
        self.assertEqual(self.login("NEWUSER", "secret1")[0], 200)                    # username not case-sensitive

    def test_signup_rules(self):
        def signup(u, p):
            return self.raw_call("POST", "/api/signup", {"username": u, "password": p})[0]
        self.assertEqual(signup("ab", "secret1"), 400)                # username too short
        self.assertEqual(signup("bad name!", "secret1"), 400)         # illegal characters
        self.assertEqual(signup("goodname", "123"), 400)              # password too short
        self.assertEqual(signup("rulesuser", "secret1"), 200)
        self.assertEqual(signup("RulesUser", "other-pass"), 409)      # taken (any capitals)
        self.assertEqual(signup("admin", "hacked-it"), 409)           # cannot take over admin
        server.FAILS.clear()
        self.assertEqual(self.login(password="hacked-it")[0], 401)
        self.assertEqual(self.login()[0], 200)                        # real admin password still works

    def test_password_is_stored_hashed(self):
        conn = db.connect()
        stored = conn.execute("SELECT password_hash FROM admins").fetchone()[0]
        conn.close()
        self.assertNotIn(db.DEFAULT_PASSWORD, stored)
        self.assertTrue(db.check_login(db.connect(), db.DEFAULT_USERNAME, db.DEFAULT_PASSWORD))
        self.assertFalse(db.check_login(db.connect(), db.DEFAULT_USERNAME, "nope"))

    def test_static_files_and_errors(self):
        for path in ("/", "/app.js", "/style.css"):
            self.assertEqual(self.call("GET", path)[0], 200)
        self.assertEqual(self.call("GET", "/../database.py")[0], 404)
        self.assertEqual(self.call("GET", "/api/nothing")[0], 404)


if __name__ == "__main__":
    unittest.main(verbosity=1)
