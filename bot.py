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
