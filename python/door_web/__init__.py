"""The web backend of the access management system: saved users, and their PINs kept in the door.

- database.py   the users table (PostgreSQL through SQLAlchemy)
- users.py      the rules for adding, changing and removing users
- door_sync.py  keeps the door's PIN slots equal to the saved users
- app.py        the web API (FastAPI)

Run it with `docker compose up --build`, or without Docker: see README.md.
"""
