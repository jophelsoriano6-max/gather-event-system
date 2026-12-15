"""database.py - everything that talks to the SQLite database.

All the rules of GATHER live here (duplicate check, waitlist, check-in),
so server.py only has to pass requests in and send answers back.
"""
import csv
import hashlib
import hmac
import io
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gather.db")
DATE_FORMAT = "%Y-%m-%dT%H:%M"          # how event dates are stored

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL,
    date      TEXT NOT NULL,
    venue     TEXT NOT NULL,
    capacity  INTEGER NOT NULL CHECK (capacity >= 1),
    is_sample INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS participants (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL,
    phone         TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('confirmed', 'waitlisted')),
    registered_at TEXT NOT NULL,
    checked_in_at TEXT,
    UNIQUE (event_id, email)            -- blocks duplicate registrations
);
CREATE TABLE IF NOT EXISTS admins (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL         -- salted hash, never the real password
);
"""
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "gather123"          # used only the first time; change it with change_password.py


class AppError(Exception):
    """A problem the user can fix (bad input, duplicate, event full...)."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0] == 0:
        set_password(conn, os.environ.get("GATHER_USER", DEFAULT_USERNAME),
                     os.environ.get("GATHER_PASSWORD", DEFAULT_PASSWORD))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- login
HASH_ROUNDS = 200_000


def hash_password(password, salt=None):
    """Return 'salt$hash'. A random salt means the same password never looks the same twice."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), HASH_ROUNDS)
    return f"{salt}${digest.hex()}"


def set_password(conn, username, password):
    if not username.strip() or len(password) < 4:
        raise AppError("Username is required and the password needs at least 4 characters.")
    conn.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?) "
                 "ON CONFLICT(username) DO UPDATE SET password_hash = excluded.password_hash",
                 (username.strip(), hash_password(password)))


def check_login(conn, username, password):
    """True only if the username exists and the password matches its stored hash."""
    row = conn.execute("SELECT password_hash FROM admins WHERE lower(username) = lower(?)",
                       (str(username).strip(),)).fetchone()
    stored = row["password_hash"] if row else hash_password("x")     # same work either way
    expected = hash_password(str(password), stored.split("$")[0])
    return row is not None and hmac.compare_digest(expected, stored)


def create_account(conn, username, password):
    """Sign-up: make a NEW account. It never changes an existing one."""
    username, password = str(username).strip(), str(password)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
        raise AppError("Username must be 3-30 characters: letters, numbers, dot, dash or underscore.")
    if len(password) < 6:
        raise AppError("Password must be at least 6 characters.")
    if conn.execute("SELECT 1 FROM admins WHERE lower(username) = lower(?)", (username,)).fetchone():
        raise AppError("That username is already taken.", 409)
    conn.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?)",
                 (username, hash_password(password)))


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- events
def get_event(conn, event_id):
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise AppError("That event no longer exists.", 404)
    return row


def confirmed_count(conn, event_id):
    return conn.execute(
        "SELECT COUNT(*) FROM participants WHERE event_id = ? AND status = 'confirmed'",
        (event_id,)).fetchone()[0]


def clean_event(data):
    name = (data.get("name") or "").strip()
    venue = (data.get("venue") or "").strip()
    date = (data.get("date") or "").strip()
    if not name:
        raise AppError("Event name is required.")
    if not venue:
        raise AppError("Venue is required.")
    try:
        datetime.strptime(date, DATE_FORMAT)
    except ValueError:
        raise AppError("Enter a valid event date and time.")
    try:
        capacity = int(data.get("capacity"))
    except (TypeError, ValueError):
        raise AppError("Maximum capacity must be a whole number.")
    if capacity < 1:
        raise AppError("Maximum capacity must be at least 1.")
    return name, date, venue, capacity


def save_event(conn, data, event_id=None):
    """Create an event, or update it when event_id is given.
    Returns (event_id, names_of_people_promoted_from_waitlist)."""
    name, date, venue, capacity = clean_event(data)
    if event_id is None:
        cur = conn.execute(
            "INSERT INTO events (name, date, venue, capacity) VALUES (?, ?, ?, ?)",
            (name, date, venue, capacity))
        return cur.lastrowid, []
    get_event(conn, event_id)
    confirmed = confirmed_count(conn, event_id)
    if capacity < confirmed:
        raise AppError(f"{confirmed} seats are already confirmed, so capacity "
                       f"cannot go below {confirmed}.", 409)
    conn.execute("UPDATE events SET name=?, date=?, venue=?, capacity=? WHERE id=?",
                 (name, date, venue, capacity, event_id))
    return event_id, promote_waitlist(conn, event_id)   # more seats = promote


def delete_event(conn, event_id):
    get_event(conn, event_id)
    conn.execute("DELETE FROM events WHERE id = ?", (event_id,))


# ---------------------------------------------------------- participants
def clean_participant(data):
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    if not name:
        raise AppError("Full name is required.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise AppError("Enter a valid email address.")
    digits = re.sub(r"\D", "", phone)
    if not re.fullmatch(r"[0-9+\-()\s]+", phone) or not 7 <= len(digits) <= 15:
        raise AppError("Enter a valid contact number (7 to 15 digits).")
    return name, email, phone


def list_participants(conn, event_id):
    rows = conn.execute(
        "SELECT * FROM participants WHERE event_id = ? ORDER BY registered_at, id",
        (event_id,)).fetchall()
    result, position = [], 0
    for row in rows:
        item = dict(row)
        if item["status"] == "waitlisted":
            position += 1
            item["waitlist_position"] = position
        else:
            item["waitlist_position"] = None
        result.append(item)
    return result


def register(conn, event_id, data):
    """Register someone. Full event -> waitlist. Same email twice -> error."""
    event = get_event(conn, event_id)
    name, email, phone = clean_participant(data)
    duplicate = conn.execute(
        "SELECT 1 FROM participants WHERE event_id = ? AND email = ?",
        (event_id, email)).fetchone()
    if duplicate:
        raise AppError("This email address is already registered for this event.", 409)
    status = "confirmed" if confirmed_count(conn, event_id) < event["capacity"] else "waitlisted"
    cur = conn.execute(
        "INSERT INTO participants (event_id, name, email, phone, status, registered_at) "
        "VALUES (?, ?, ?, ?, ?, ?)", (event_id, name, email, phone, status, now_text()))
    return cur.lastrowid, status


def promote_waitlist(conn, event_id):
    """While seats are free, give them to the oldest waitlisted people."""
    capacity = get_event(conn, event_id)["capacity"]
    promoted = []
    while confirmed_count(conn, event_id) < capacity:
        nxt = conn.execute(
            "SELECT id, name FROM participants WHERE event_id = ? AND status = 'waitlisted' "
            "ORDER BY registered_at, id LIMIT 1", (event_id,)).fetchone()
        if nxt is None:
            break
        conn.execute("UPDATE participants SET status = 'confirmed' WHERE id = ?", (nxt["id"],))
        promoted.append(nxt["name"])
    return promoted


def get_participant(conn, participant_id):
    row = conn.execute("SELECT * FROM participants WHERE id = ?", (participant_id,)).fetchone()
    if row is None:
        raise AppError("That registration no longer exists.", 404)
    return row


def remove_participant(conn, participant_id):
    """Delete a registration. If it held a seat, the next waitlisted person gets it."""
    row = get_participant(conn, participant_id)
    conn.execute("DELETE FROM participants WHERE id = ?", (participant_id,))
    return promote_waitlist(conn, row["event_id"]) if row["status"] == "confirmed" else []


def check_in(conn, participant_id):
    row = get_participant(conn, participant_id)
    if row["status"] != "confirmed":
        raise AppError("Only confirmed participants can be checked in.", 409)
    if row["checked_in_at"]:
        raise AppError("This participant is already checked in.", 409)
    conn.execute("UPDATE participants SET checked_in_at = ? WHERE id = ?",
                 (now_text(), participant_id))


def undo_check_in(conn, participant_id):
    row = get_participant(conn, participant_id)
    if not row["checked_in_at"]:
        raise AppError("This participant is not checked in.", 409)
    conn.execute("UPDATE participants SET checked_in_at = NULL WHERE id = ?", (participant_id,))


# --------------------------------------------------- statistics / reports
def event_summaries(conn, event_id=None):
    """One row per event with real counts calculated from the database."""
    sql = """
        SELECT e.id, e.name, e.date, e.venue, e.capacity, e.is_sample,
               COALESCE(SUM(p.status = 'confirmed'), 0)  AS confirmed,
               COALESCE(SUM(p.status = 'waitlisted'), 0) AS waitlisted,
               COALESCE(SUM(p.status = 'confirmed' AND p.checked_in_at IS NOT NULL), 0) AS checked_in
        FROM events e LEFT JOIN participants p ON p.event_id = e.id"""
    args = []
    if event_id:
        sql += " WHERE e.id = ?"
        args.append(event_id)
    sql += " GROUP BY e.id ORDER BY e.date"
    now = datetime.now().strftime(DATE_FORMAT)
    result = []
    for row in conn.execute(sql, args):
        item = dict(row)
        item["started"] = item["date"] <= now
        # A no-show only exists once the event has started.
        item["no_shows"] = item["confirmed"] - item["checked_in"] if item["started"] else None
        result.append(item)
    return result


def summary(conn, event_id=None):
    events = event_summaries(conn, event_id)
    started = [e for e in events if e["started"]]
    basis = sum(e["confirmed"] for e in started)
    no_shows = sum(e["no_shows"] for e in started)
    attended_started = sum(e["checked_in"] for e in started)
    totals = {
        "registered": sum(e["confirmed"] for e in events),
        "attended": sum(e["checked_in"] for e in events),
        "waitlisted": sum(e["waitlisted"] for e in events),
        "no_shows": no_shows if basis else None,
        "no_show_rate": round(100 * no_shows / basis, 1) if basis else None,
        "attendance_rate": round(100 * attended_started / basis, 1) if basis else None,
    }
    return {"totals": totals, "events": events}


def export_csv(conn, event_id=None):
    sql = ("SELECT e.name AS event, p.name, p.email, p.phone, p.status, p.registered_at, "
           "p.checked_in_at FROM participants p JOIN events e ON e.id = p.event_id")
    args = []
    if event_id:
        sql += " WHERE e.id = ?"
        args.append(event_id)
    sql += " ORDER BY e.date, p.registered_at, p.id"
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Event", "Full name", "Email", "Contact number", "Status",
                     "Registered at", "Checked in at"])
    for r in conn.execute(sql, args):
        writer.writerow([r["event"], r["name"], r["email"], r["phone"], r["status"],
                         r["registered_at"], r["checked_in_at"] or ""])
    return out.getvalue()


# ----------------------------------------------------------- sample data
def load_sample(conn):
    """Two clearly labelled demo events. Remove them any time from the Events page."""
    if conn.execute("SELECT 1 FROM events WHERE is_sample = 1").fetchone():
        raise AppError("Sample data is already loaded.", 409)
    now = datetime.now()
    plans = [  # (name, days from now, venue, capacity, people, how many check in)
        ("SAMPLE - Orientation Day", -14, "Main Hall", 5, 7, 3),
        ("SAMPLE - Tech Talk Night", 10, "Auditorium", 4, 3, 0),
    ]
    for name, days, venue, capacity, people, attended in plans:
        date = (now + timedelta(days=days)).replace(hour=14, minute=0).strftime(DATE_FORMAT)
        event_id = conn.execute(
            "INSERT INTO events (name, date, venue, capacity, is_sample) VALUES (?,?,?,?,1)",
            (name, date, venue, capacity)).lastrowid
        for i in range(1, people + 1):
            pid, _ = register(conn, event_id, {"name": f"Sample Person {i}",
                              "email": f"sample{i}@example.com", "phone": f"0917000{i:04d}"})
            if i <= attended:
                check_in(conn, pid)


def remove_sample(conn):
    conn.execute("DELETE FROM events WHERE is_sample = 1")
