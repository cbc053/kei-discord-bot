"""Long-term preferences. Only predefined values can reach storage or the prompt."""
import re
import sqlite3
from contextlib import closing

TOPICS = ("RPG", "퍼즐", "리듬 게임", "공포 게임", "로그라이크", "보컬로이드", "전자 음악", "그림", "코딩", "애니메이션")
PREFERENCE = re.compile(r"(?:나는 |난 |저는 |전 )?(" + "|".join(map(re.escape, TOPICS)) + r")(?:을|를)? (좋아해요|좋아해|좋아합니다|싫어해요|싫어해|싫어합니다)[.!]?", re.I)


class Preferences:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS preferences (guild INTEGER, user INTEGER, topic TEXT, likes INTEGER, PRIMARY KEY(guild,user,topic))")

    def read(self, guild, user):
        with closing(sqlite3.connect(self.path)) as db:
            rows = dict(db.execute("SELECT topic, likes FROM preferences WHERE guild=? AND user=?", (guild, user)))
        return [topic + (" 좋아함" if rows[topic] else " 싫어함") for topic in TOPICS if topic in rows]

    def observe(self, guild, user, text):
        match = PREFERENCE.fullmatch(text.strip())
        if match:
            topic = next(t for t in TOPICS if t.casefold() == match[1].casefold())
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("INSERT OR REPLACE INTO preferences VALUES (?,?,?,?)", (guild, user, topic, match[2].startswith("좋아")))

    def clear(self, guild, user):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM preferences WHERE guild=? AND user=?", (guild, user))
