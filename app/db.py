import os
import sqlite3
from contextlib import contextmanager

from .entities import ENTITIES, TASK_SEED

DATA_DIR = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "wedding.db")
PHOTO_DIR = os.path.join(DATA_DIR, "photos")
TMP_DIR = os.path.join(DATA_DIR, ".tmp")
RECEIPT_DIR = os.path.join(DATA_DIR, "receipts")
DOC_DIR = os.path.join(DATA_DIR, "docs")

_SQL_TYPE = {"int": "INTEGER", "money": "INTEGER", "bool": "INTEGER", "ref": "INTEGER"}

_CORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'editor',
    must_change_pw INTEGER NOT NULL DEFAULT 0,
    totp_secret TEXT,
    totp_last_step INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    totp_pending TEXT,
    created_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS gift_reservations (
    id INTEGER PRIMARY KEY,
    gift_id INTEGER NOT NULL,
    guest_id INTEGER NOT NULL,
    qty INTEGER NOT NULL DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS gift_res_gift ON gift_reservations(gift_id);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY,
    file TEXT NOT NULL UNIQUE,
    width INTEGER, height INTEGER, bytes INTEGER NOT NULL,
    uploader TEXT,
    guest_id INTEGER,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    scopes TEXT NOT NULL,
    created_by TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    last_used_at TEXT
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    design TEXT NOT NULL DEFAULT 'klassisk',
    color TEXT NOT NULL DEFAULT 'skog',
    size TEXT NOT NULL DEFAULT 'a6',
    audience TEXT NOT NULL DEFAULT 'none',
    show_qr INTEGER NOT NULL DEFAULT 0,
    eyebrow TEXT, heading TEXT, body TEXT, footer TEXT,
    sort_no INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS greetings (
    id INTEGER PRIMARY KEY,
    name TEXT,
    text TEXT NOT NULL,
    guest_id INTEGER,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS capsule (
    id INTEGER PRIMARY KEY,
    guest_id INTEGER,
    name TEXT,
    text TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS push_subs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    app TEXT NOT NULL,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT (datetime('now')),
    kind TEXT NOT NULL,
    guest_id INTEGER,
    vendor_id INTEGER,
    username TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS activity_guest ON activity(guest_id, kind, at);
CREATE TABLE IF NOT EXISTS passkeys (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cred_id TEXT NOT NULL UNIQUE,
    public_key TEXT NOT NULL,
    sign_count INTEGER NOT NULL DEFAULT 0,
    name TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    last_used_at TEXT
);
CREATE TABLE IF NOT EXISTS vendor_docs (
    id INTEGER PRIMARY KEY,
    vendor_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    file TEXT NOT NULL UNIQUE,
    bytes INTEGER NOT NULL,
    uploaded_by TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS quiz_entries (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    score INTEGER NOT NULL,
    total INTEGER NOT NULL,
    answers TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS mail_log (
    id INTEGER PRIMARY KEY,
    guest_id INTEGER,
    recipient TEXT,
    kind TEXT,
    ok INTEGER,
    error TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

_CORE_EXTRA = {"users": {"ics_token_hash": "TEXT"}, "photos": {"challenge_id": "INTEGER", "favorite": "INTEGER NOT NULL DEFAULT 0"}, "cards": {"paper": "TEXT NOT NULL DEFAULT 'vit'",
                                                             "qr_style": "TEXT NOT NULL DEFAULT 'prickar'",
                                                             "qr_center": "TEXT NOT NULL DEFAULT 'hjarta'",
                                                             "qr_color": "TEXT NOT NULL DEFAULT 'kort'"}}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_missing_columns(c, table: str, wanted: dict) -> None:
    existing = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
    for col, typ in wanted.items():
        if col not in existing:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def init_db() -> None:
    os.umask(0o077)  # databasen och bilderna blir bara läsbara för containerns användare
    if not os.access(DATA_DIR, os.W_OK):
        raise SystemExit(
            f"Kan inte skriva till {DATA_DIR}. På Unraid: chown -R 99:100 /mnt/user/appdata/wedding-planner"
        )
    os.makedirs(PHOTO_DIR, exist_ok=True)
    os.makedirs(TMP_DIR, exist_ok=True)
    os.makedirs(RECEIPT_DIR, exist_ok=True)
    os.makedirs(DOC_DIR, exist_ok=True)
    with db() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(_CORE_SCHEMA)
        for table, cols in _CORE_EXTRA.items():
            _add_missing_columns(c, table, cols)
        for table, spec in ENTITIES.items():
            c.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY, created_at TEXT DEFAULT (datetime('now')))"
            )
            wanted = {f["name"]: _SQL_TYPE.get(f["type"], "TEXT") for f in spec["fields"] if f["type"] != "section"}
            wanted.update(spec.get("extra_columns", {}))
            _add_missing_columns(c, table, wanted)
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS guests_token ON guests(rsvp_token)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS guests_code ON guests(rsvp_code)")
        from .security import new_code, new_token
        for g in c.execute("SELECT id, rsvp_token, rsvp_code FROM guests WHERE rsvp_code IS NULL OR rsvp_token IS NULL").fetchall():
            c.execute("UPDATE guests SET rsvp_code = COALESCE(rsvp_code, ?), rsvp_token = COALESCE(rsvp_token, ?) WHERE id = ?",
                      (new_code(), new_token(24), g["id"]))
        c.execute("CREATE INDEX IF NOT EXISTS guests_table ON guests(table_id)")
        for sp in c.execute("SELECT id FROM speeches WHERE token IS NULL").fetchall():  # talarens egen länk
            c.execute("UPDATE speeches SET token = ? WHERE id = ?", (new_token(24), sp["id"]))
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS speeches_token ON speeches(token)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS vendors_share ON vendors(share_token)")
        c.execute("""CREATE TABLE IF NOT EXISTS guest_people (
            id INTEGER PRIMARY KEY,
            guest_id INTEGER NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL,
            name TEXT,
            attending INTEGER NOT NULL DEFAULT 1,
            allergies TEXT,
            UNIQUE (guest_id, pos))""")

        # migrering: gamla fritextfältet "Bord" → riktiga bord
        for row in c.execute("SELECT DISTINCT table_no FROM guests WHERE COALESCE(table_no,'') <> '' AND table_id IS NULL").fetchall():
            name = row["table_no"]
            t = c.execute("SELECT id FROM tables WHERE name = ?", (name,)).fetchone()
            tid = t["id"] if t else c.execute("INSERT INTO tables (name, seats, shape, sort_no) VALUES (?, 8, 'Runt', 0)", (name,)).lastrowid
            c.execute("UPDATE guests SET table_id = ?, table_no = NULL WHERE table_no = ?", (tid, name))

        # "Kommer" utan antal betyder att hela hushållet kommer
        c.execute("UPDATE guests SET attending = COALESCE(invited_count, 1) "
                  "WHERE rsvp = 'yes' AND COALESCE(attending, 0) = 0")

        c.execute("""CREATE TABLE IF NOT EXISTS answers (
            guest_id INTEGER NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
            question_id INTEGER NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (guest_id, question_id))""")
        if not c.execute("SELECT 1 FROM settings WHERE key='questions_seeded'").fetchone():
            from .entities import QUESTION_SEED
            c.executemany("INSERT INTO questions (label, kind, options, enabled, sort_no) VALUES (?, ?, ?, 1, ?)",
                          [(lab, kind, opts, i) for i, (lab, kind, opts) in enumerate(QUESTION_SEED)])
            c.execute("INSERT INTO settings (key, value) VALUES ('questions_seeded', '1')")

        if not c.execute("SELECT 1 FROM settings WHERE key='challenges_seeded'").fetchone():
            from .entities import CHALLENGE_SEED
            c.executemany("INSERT INTO challenges (text, enabled, sort_no) VALUES (?, 1, ?)",
                          [(t, i) for i, t in enumerate(CHALLENGE_SEED)])
            c.execute("INSERT INTO settings (key, value) VALUES ('challenges_seeded', '1')")

        if not c.execute("SELECT 1 FROM settings WHERE key='packing_seeded'").fetchone():
            from .entities import PACK_SEED
            c.executemany("INSERT INTO packing (title, category, done) VALUES (?, ?, 0)", [(t, cat) for cat, t in PACK_SEED])
            c.execute("INSERT INTO settings (key, value) VALUES ('packing_seeded', '1')")

        from .cards import seed_cards
        seed_cards(c)

        if not c.execute("SELECT 1 FROM settings WHERE key='seeded'").fetchone():
            c.executemany(
                "INSERT INTO tasks (title, period, done) VALUES (?, ?, 0)",
                [(t, p) for p, t in TASK_SEED],
            )
            c.execute("INSERT INTO settings (key, value) VALUES ('seeded', '1')")
