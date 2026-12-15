"""Change the admin login.   Run:  python change_password.py

It asks for a username and a new password, then saves a hashed copy in gather.db.
"""
import getpass

import database as db

db.init_db()
username = input("Username [admin]: ").strip() or "admin"
password = getpass.getpass("New password: ")
if password != getpass.getpass("Type it again: "):
    raise SystemExit("The two passwords did not match. Nothing was changed.")
conn = db.connect()
try:
    db.set_password(conn, username, password)
    conn.commit()
except db.AppError as error:
    raise SystemExit(error.message)
finally:
    conn.close()
print("Saved. Restart nothing - the new password works right away.")
