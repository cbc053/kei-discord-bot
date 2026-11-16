import os
import re
import io
import json
import random
import time
import sqlite3
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Iterable, Optional

log = logging.getLogger("kei")

import discord
from discord import app_commands
from discord.ext import commands


PREFIX = "!"
HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "emoji_stats.db")
TOP_N = 10
LOW_USE_MAX = 2
AUTO_ENLARGE_MAX = 4
KST = timezone(timedelta(hours=9))
DEFAULT_PROVIDER = "openrouter"
DEFAULT_MODEL = os.getenv("OPENROUTER_MODEL", "google/gemini-2.5-flash")
DEFAULT_OPENAI_URL = "https://api.openai.com/v1"
AI_COOLDOWN = {}  # user_id -> last ts
AI_COOLDOWN_SEC = 8
CHAT_MEMORY_MAX = 12
CHAT_SUMMARY_EVERY = 4
NOTE_STORE_MAX = 1500
NOTE_PROMPT_MAX = 800
TURN_STORE_MAX = 500
KEI_IMAGE_SIZE = 160  # 단독 축소용
KEI_CARD_H = 220
KEI_CARD_W = 720
KEI_FACE_H = 210
HOST_DIR = os.path.join(HERE, "hosted")
PROMPT_PATH = os.path.join(HERE, "prompt.txt")
MEMORY_PROMPT_PATH = os.path.join(HERE, "memory_prompt.txt")


def load_chat_prompt() -> str:
    if not os.path.isfile(PROMPT_PATH):
        return ""
    with open(PROMPT_PATH, encoding="utf-8") as f:
        return f.read().strip()


def load_memory_prompt() -> dict[str, str]:
    raw = ""
    if os.path.isfile(MEMORY_PROMPT_PATH):
        with open(MEMORY_PROMPT_PATH, encoding="utf-8") as f:
            raw = f.read()
    parts = {"use": "", "summarize": ""}
    cur = "use"
    buf: list[str] = []
    for line in raw.splitlines():
        key = line.strip().lower().strip("[]")
        if key in ("use", "summarize"):
            parts[cur] = "\n".join(buf).strip()
            cur = key
            buf = []
            continue
        buf.append(line)
    parts[cur] = "\n".join(buf).strip()
    return parts


def chat_system() -> str:
    return load_chat_prompt()

intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True
intents.emojis_and_stickers = True

bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)

EMOJI_RE = re.compile(r"<(a)?:([a-zA-Z0-9_]+):([0-9]+)>" )

KIND_MAP = {
    "이모지": "emoji",
    "emoji": "emoji",
    "스티커": "sticker",
    "sticker": "sticker",
    "전체": "all",
    "all": "all",
}

db_lock = asyncio.Lock()
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row
cursor = conn.cursor()


def _columns(table: str) -> set[str]:
    cursor.execute(f"PRAGMA table_info({table})")
    return {row[1] for row in cursor.fetchall()}


def _ensure_column(table: str, column: str, ddl: str) -> None:
    if column not in _columns(table):
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS emoji_stats (
            guild_id TEXT NOT NULL,
            emoji_id TEXT NOT NULL,
            emoji_name TEXT,
            is_animated INTEGER DEFAULT 0,
            count INTEGER DEFAULT 0,
            last_used INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, emoji_id)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS sticker_stats (
            guild_id TEXT NOT NULL,
            sticker_id TEXT NOT NULL,
            sticker_name TEXT,
            count INTEGER DEFAULT 0,
            last_used INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, sticker_id)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS guild_meta (
            guild_id TEXT PRIMARY KEY,
            stats_since INTEGER NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS hosted_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            tag TEXT NOT NULL,
            filename TEXT,
            path TEXT,
            url TEXT,
            added_by TEXT
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            ts INTEGER NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_notes (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (guild_id, user_id)
        )
        """
    )
    _ensure_column("emoji_stats", "is_animated", "INTEGER DEFAULT 0")
    # NOTE: This is a truncated version. Full source is available locally.
    # The complete bot.py is 1595 lines. Contact the author for the full file.
