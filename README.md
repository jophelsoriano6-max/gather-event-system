# GATHER – Event Registration and Attendance Management System

A desktop-style web app for a school project. Data is saved permanently in a SQLite file (`gather.db`).

## How to run

1. Install Python 3.8 or newer (https://python.org). **Nothing else to install.**
2. Open a terminal in this folder and run:

       python server.py

3. Your browser opens at http://127.0.0.1:8000. Press `Ctrl+C` in the terminal to stop.
   (If port 8000 is busy: `python server.py 8001`.)

4. **Log in** on the first page. Default admin account: username **`admin`**, password **`gather123`**.
   Anyone can also tap **Create an account** on the login page (username 3-30 characters, password 6+).
   Change a password any time with `python change_password.py`. Passwords are stored as salted hashes, and
   5 wrong attempts lock the login for 30 seconds. Use **Log out** (menu) when you are done.

`gather.db` is created automatically the first time. To start fresh, stop the server and delete that file.

## How to use it

1. **Events** – create an event (name, date and time, venue, maximum capacity). Use *Edit* to change it.
2. **Participants** – pick an event (top right), then register people with name, email and contact number.
   - **Search** registrants by name, email or contact number, and **filter** by status (Confirmed / Waitlisted).
   - The same email cannot register twice for the same event.
   - When all seats are taken, new people join the **waitlist** automatically.
3. **Attendance** – *Check in* or *Undo check-in*. Check-in times are saved. Search by name or email and
   **filter** by All / Checked in / Not checked in.
4. **Waitlist** – shows the queue. Removing a confirmed registration (or raising the capacity) moves the
   first waitlisted person into a confirmed seat automatically.
5. **Reports** – totals and per-event statistics, and **Export participants to CSV**.
6. **Dashboard** – registered, attendees, waitlisted, no-show rate for all events or the selected one.

**No-show rate** = confirmed participants who never checked in ÷ all confirmed participants, counted only
for events whose start time has already passed. It shows "—" until an event has started.

**Sample data:** *Events → Load sample data* adds two demo events labelled **SAMPLE DATA**.
*Remove sample data* deletes only those. Nothing is added unless you click it; all numbers come from the database.

## Files (where to change things)

| File | What it does |
|------|--------------|
| `change_password.py` | Changes the admin username and password. |
| `server.py` | Starts the app and maps web requests (`/api/...`) to database actions |
| `database.py` | **All the rules**: tables, duplicate check, waitlist, check-in, statistics, CSV |
| `static/index.html` | Page structure: sidebar, header, event dialog |
| `static/style.css` | Green and white theme. Colours are variables at the top |
| `static/app.js` | Every page and button. Each page is a `render...()` function |
| `test_app.py` | Automated tests. Run `python test_app.py` (uses a temporary database) |

## Database

- `events` – id, name, date, venue, capacity, is_sample
- `participants` – id, event_id, name, email, phone, status (`confirmed` / `waitlisted`),
  registered_at, checked_in_at. A `UNIQUE (event_id, email)` rule prevents duplicates.
