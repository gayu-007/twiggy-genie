import os, sqlite3, json
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
 diet TEXT NOT NULL DEFAULT 'none' CHECK(diet IN('none','eggetarian','vegetarian','vegan','jain')),
 allergens TEXT NOT NULL DEFAULT '[]', budget REAL CHECK(budget>0), city TEXT, lat REAL, lng REAL, address TEXT);
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id), data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS dishes_rest ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS cart(user_id INTEGER NOT NULL REFERENCES users(id), dish_id TEXT NOT NULL REFERENCES dishes(id),
 qty INTEGER NOT NULL CHECK(qty BETWEEN 1 AND 20), PRIMARY KEY(user_id,dish_id));
CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 snapshot TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0, approved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 confirmation_id TEXT UNIQUE NOT NULL, snapshot TEXT NOT NULL, placed REAL NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0);
"""

def path():
    return os.getenv("DB_PATH", "twiggy.db")

@contextmanager
def connect():
    """One transaction per block: commits on success, rolls back on error."""
    c = sqlite3.connect(path(), timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()

def init():
    c = sqlite3.connect(path())
    c.executescript(SCHEMA)
    have = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    for column in {"lat", "lng"} - have:  # upgrade databases made by the first version
        c.execute(f"ALTER TABLE users ADD COLUMN {column} REAL")
    if "address" not in have:
        c.execute("ALTER TABLE users ADD COLUMN address TEXT")
    if "approved" not in {r[1] for r in c.execute("PRAGMA table_info(confirmations)")}:
        c.execute("ALTER TABLE confirmations ADD COLUMN approved INTEGER NOT NULL DEFAULT 0")
    c.close()
