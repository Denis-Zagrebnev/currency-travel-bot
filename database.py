from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator


class Database:
    def __init__(self, path: str):
        self.path = path
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    telegram_id INTEGER PRIMARY KEY,
                    active_trip_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS trips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    home_currency TEXT NOT NULL,
                    destination_currency TEXT NOT NULL,
                    rate REAL NOT NULL CHECK(rate > 0),
                    rate_source TEXT NOT NULL,
                    home_balance REAL NOT NULL,
                    destination_balance REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                    description TEXT NOT NULL DEFAULT 'Без описания',
                    destination_amount REAL NOT NULL,
                    home_amount REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(expenses)")}
            if "description" not in columns:
                db.execute(
                    "ALTER TABLE expenses ADD COLUMN description TEXT NOT NULL DEFAULT 'Без описания'"
                )

    def ensure_user(self, user_id: int) -> None:
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO users(telegram_id) VALUES (?)", (user_id,))

    def create_trip(self, user_id: int, name: str, home: str, destination: str, rate: float, source: str, amount: float) -> int:
        self.ensure_user(user_id)
        with self.connect() as db:
            cursor = db.execute(
                """INSERT INTO trips(user_id,name,home_currency,destination_currency,rate,rate_source,
                   home_balance,destination_balance,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (user_id, name, home, destination, rate, source, amount, amount * rate, datetime.now(timezone.utc).isoformat()),
            )
            trip_id = int(cursor.lastrowid)
            db.execute("UPDATE users SET active_trip_id=? WHERE telegram_id=?", (trip_id, user_id))
            return trip_id

    def active_trip(self, user_id: int):
        with self.connect() as db:
            return db.execute("""SELECT t.* FROM trips t JOIN users u ON u.active_trip_id=t.id
                WHERE u.telegram_id=? AND t.user_id=?""", (user_id, user_id)).fetchone()

    def trips(self, user_id: int):
        with self.connect() as db:
            return db.execute("SELECT * FROM trips WHERE user_id=? ORDER BY id DESC", (user_id,)).fetchall()

    def switch_trip(self, user_id: int, trip_id: int) -> bool:
        self.ensure_user(user_id)
        with self.connect() as db:
            exists = db.execute("SELECT 1 FROM trips WHERE id=? AND user_id=?", (trip_id, user_id)).fetchone()
            if not exists:
                return False
            db.execute("UPDATE users SET active_trip_id=? WHERE telegram_id=?", (trip_id, user_id))
            return True

    def delete_trip(self, user_id: int, trip_id: int) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM trips WHERE id=? AND user_id=?", (trip_id, user_id)
            )
            if cursor.rowcount != 1:
                return False
            replacement = db.execute(
                "SELECT id FROM trips WHERE user_id=? ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            db.execute(
                "UPDATE users SET active_trip_id=? WHERE telegram_id=?",
                (replacement["id"] if replacement else None, user_id),
            )
            return True

    def add_expense(
        self,
        user_id: int,
        trip_id: int,
        destination_amount: float,
        description: str = "Без описания",
    ) -> bool:
        with self.connect() as db:
            trip = db.execute("SELECT * FROM trips WHERE id=? AND user_id=?", (trip_id, user_id)).fetchone()
            if not trip or destination_amount <= 0 or destination_amount > trip["destination_balance"]:
                return False
            home_amount = destination_amount / trip["rate"]
            db.execute("UPDATE trips SET destination_balance=destination_balance-?, home_balance=home_balance-? WHERE id=?", (destination_amount, home_amount, trip_id))
            db.execute(
                """INSERT INTO expenses(
                    trip_id,description,destination_amount,home_amount,created_at
                ) VALUES(?,?,?,?,?)""",
                (
                    trip_id,
                    description.strip() or "Без описания",
                    destination_amount,
                    home_amount,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            return True

    def expenses(self, user_id: int, trip_id: int):
        with self.connect() as db:
            return db.execute("""SELECT e.* FROM expenses e JOIN trips t ON t.id=e.trip_id
                WHERE e.trip_id=? AND t.user_id=? ORDER BY e.id DESC LIMIT 20""", (trip_id, user_id)).fetchall()

    def update_rate(self, user_id: int, trip_id: int, rate: float) -> bool:
        if rate <= 0:
            return False
        with self.connect() as db:
            cursor = db.execute("UPDATE trips SET rate=?, rate_source='manual', home_balance=destination_balance/? WHERE id=? AND user_id=?", (rate, rate, trip_id, user_id))
            return cursor.rowcount == 1
