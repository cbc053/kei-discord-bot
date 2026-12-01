"""SQLite usage counters compatible with the exported Kei database."""
import sqlite3
import time
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS emoji_stats (
    guild_id TEXT NOT NULL,
    emoji_id TEXT NOT NULL,
    emoji_name TEXT,
    is_animated INTEGER DEFAULT 0,
    count INTEGER DEFAULT 0,
    last_used INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, emoji_id)
);
CREATE TABLE IF NOT EXISTS sticker_stats (
    guild_id TEXT NOT NULL,
    sticker_id TEXT NOT NULL,
    sticker_name TEXT,
    count INTEGER DEFAULT 0,
    last_used INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, sticker_id)
);
CREATE TABLE IF NOT EXISTS guild_meta (
    guild_id TEXT PRIMARY KEY,
    stats_since INTEGER NOT NULL
);
"""


class Statistics:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA)

    def record(self, guild_id, emojis, stickers):
        if not emojis and not stickers:
            return
        now = int(time.time())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO guild_meta (guild_id, stats_since) VALUES (?, ?)", (str(guild_id), now))
            db.executemany("""
                INSERT INTO emoji_stats (guild_id, emoji_id, emoji_name, is_animated, count, last_used)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(guild_id, emoji_id) DO UPDATE SET count=count+1,
                    emoji_name=excluded.emoji_name, is_animated=excluded.is_animated, last_used=excluded.last_used
            """, [(str(guild_id), str(e.id), e.name, int(e.animated), now) for e in emojis])
            db.executemany("""
                INSERT INTO sticker_stats (guild_id, sticker_id, sticker_name, count, last_used)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(guild_id, sticker_id) DO UPDATE SET count=count+1,
                    sticker_name=excluded.sticker_name, last_used=excluded.last_used
            """, [(str(guild_id), str(s.id), s.name, now) for s in stickers])

    def report(self, guild_id):
        gid = (str(guild_id),)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN")
            since = db.execute("SELECT stats_since FROM guild_meta WHERE guild_id=?", gid).fetchone()
            emojis = dict(db.execute("SELECT emoji_id, count FROM emoji_stats WHERE guild_id=?", gid))
            stickers = dict(db.execute("SELECT sticker_id, count FROM sticker_stats WHERE guild_id=?", gid))
        return (since[0] if since else None), emojis, stickers

    def reset(self, guild_id):
        gid = str(guild_id)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM emoji_stats WHERE guild_id=?", (gid,))
            db.execute("DELETE FROM sticker_stats WHERE guild_id=?", (gid,))
            db.execute("INSERT OR REPLACE INTO guild_meta (guild_id, stats_since) VALUES (?, ?)", (gid, int(time.time())))
