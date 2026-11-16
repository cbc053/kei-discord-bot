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

EMOJI_RE = re.compile(r"<(a)?:([a-zA-Z0-9_]+):([0-9]+)>")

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
    _ensure_column("emoji_stats", "last_used", "INTEGER DEFAULT 0")
    _ensure_column("sticker_stats", "last_used", "INTEGER DEFAULT 0")
    conn.commit()


init_db()


async def bump_emoji(guild_id: int, emoji_id: str, name: str, animated: bool, n: int = 1) -> None:
    now = int(time.time())
    gid = str(guild_id)
    async with db_lock:
        cursor.execute(
            """
            INSERT INTO guild_meta (guild_id, stats_since)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO NOTHING
            """,
            (gid, now),
        )
        cursor.execute(
            """
            INSERT INTO emoji_stats (guild_id, emoji_id, emoji_name, is_animated, count, last_used)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, emoji_id) DO UPDATE SET
                count = count + excluded.count,
                emoji_name = excluded.emoji_name,
                is_animated = excluded.is_animated,
                last_used = excluded.last_used
            """,
            (gid, str(emoji_id), name, 1 if animated else 0, n, now),
        )
        conn.commit()


async def bump_sticker(guild_id: int, sticker_id: str, name: str, n: int = 1) -> None:
    now = int(time.time())
    gid = str(guild_id)
    async with db_lock:
        cursor.execute(
            """
            INSERT INTO guild_meta (guild_id, stats_since)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO NOTHING
            """,
            (gid, now),
        )
        cursor.execute(
            """
            INSERT INTO sticker_stats (guild_id, sticker_id, sticker_name, count, last_used)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, sticker_id) DO UPDATE SET
                count = count + excluded.count,
                sticker_name = excluded.sticker_name,
                last_used = excluded.last_used
            """,
            (gid, str(sticker_id), name, n, now),
        )
        conn.commit()


async def fetchall(sql: str, params: tuple) -> list[sqlite3.Row]:
    async with db_lock:
        cursor.execute(sql, params)
        return cursor.fetchall()


async def fetchone(sql: str, params: tuple) -> Optional[sqlite3.Row]:
    async with db_lock:
        cursor.execute(sql, params)
        return cursor.fetchone()


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def _is_image_file(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def _scan_image_dir(root: str, skip_numeric_dirs: bool = False) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    if not os.path.isdir(root):
        return found
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if name.startswith("."):
            continue
        if os.path.isdir(path):
            if skip_numeric_dirs and name.isdigit():
                continue
            tag = name.strip().lower()
            files = [
                os.path.join(path, f)
                for f in os.listdir(path)
                if _is_image_file(f) and not f.startswith(".")
            ]
            if files:
                found.setdefault(tag, []).extend(files)
        elif _is_image_file(name):
            tag = os.path.splitext(name)[0].strip().lower()
            found.setdefault(tag, []).append(path)
    return found


def hosted_library(guild_id: Optional[int] = None) -> dict[str, list[str]]:
    lib = _scan_image_dir(HOST_DIR, skip_numeric_dirs=True)
    if guild_id is not None:
        extra = _scan_image_dir(os.path.join(HOST_DIR, str(guild_id)))
        for tag, files in extra.items():
            lib.setdefault(tag, []).extend(files)
    return lib


def hosted_tags(guild_id: Optional[int] = None) -> list[str]:
    return sorted(hosted_library(guild_id).keys())


FALLBACK_TAG = "neutral"


def pick_image_by_tag(guild_id: Optional[int], tag: Optional[str]) -> Optional[str]:
    lib = hosted_library(guild_id)
    if not lib:
        return None
    if tag and lib.get(tag):
        return random.choice(lib[tag])
    if lib.get(FALLBACK_TAG):
        return random.choice(lib[FALLBACK_TAG])
    pool = [p for files in lib.values() for p in files]
    return random.choice(pool) if pool else None


async def reset_guild_stats(guild_id: int) -> int:
    now = int(time.time())
    gid = str(guild_id)
    async with db_lock:
        cursor.execute("SELECT COUNT(*) AS n FROM emoji_stats WHERE guild_id = ?", (gid,))
        e_n = int(cursor.fetchone()["n"])
        cursor.execute("SELECT COUNT(*) AS n FROM sticker_stats WHERE guild_id = ?", (gid,))
        s_n = int(cursor.fetchone()["n"])
        cursor.execute("DELETE FROM emoji_stats WHERE guild_id = ?", (gid,))
        cursor.execute("DELETE FROM sticker_stats WHERE guild_id = ?", (gid,))
        cursor.execute(
            """
            INSERT INTO guild_meta (guild_id, stats_since)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET stats_since = excluded.stats_since
            """,
            (gid, now),
        )
        conn.commit()
    return e_n + s_n


async def stats_since_ts(guild_id: int) -> Optional[int]:
    row = await fetchone(
        "SELECT stats_since FROM guild_meta WHERE guild_id = ?",
        (str(guild_id),),
    )
    return int(row["stats_since"]) if row else None


def period_text(ts: Optional[int]) -> str:
    if not ts:
        return "아직 집계 시작 전"
    started = datetime.fromtimestamp(ts, tz=KST)
    days = max(1, int((time.time() - ts) // 86400) + 1)
    return f"{started.strftime('%Y-%m-%d %H:%M')}부터 · {days}일"


def parse_kind(raw: Optional[str]) -> Optional[str]:
    if raw is None or raw.strip() == "":
        return "all"
    key = raw.strip().lower()
    return KIND_MAP.get(key) or KIND_MAP.get(raw.strip())


def medal(idx: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(idx, f"`{idx}.`")


def rank_line(idx: int, label: str, count: int) -> str:
    if idx <= 3:
        return f"{medal(idx)} **{label}  —  {count:,}회**"
    return f"{medal(idx)} {label}  —  {count:,}회"


def join_fit(items: Iterable[str], limit: int = 1000, sep: str = " ") -> tuple[str, int]:
    seq = list(items)
    used: list[str] = []
    size = 0
    for item in seq:
        extra = len(sep) if used else 0
        if size + extra + len(item) > limit:
            break
        used.append(item)
        size += extra + len(item)
    return sep.join(used), len(seq) - len(used)


async def load_guild_emojis(guild: discord.Guild) -> tuple:
    if guild.emojis:
        return guild.emojis
    try:
        return tuple(await guild.fetch_emojis())
    except discord.HTTPException:
        return guild.emojis


async def load_guild_stickers(guild: discord.Guild) -> tuple:
    if guild.stickers:
        return guild.stickers
    try:
        return tuple(await guild.fetch_stickers())
    except discord.HTTPException:
        return guild.stickers


def poster_embed(author: discord.abc.User, image_url: str) -> discord.Embed:
    embed = discord.Embed(color=0x2B2D31)
    embed.set_author(name=author.display_name, icon_url=author.display_avatar.url)
    embed.set_image(url=image_url)
    return embed


def is_emoji_only_message(content: str) -> list[re.Match]:
    text = content.strip()
    if not text:
        return []
    matches = list(EMOJI_RE.finditer(text))
    if not matches:
        return []
    leftover = EMOJI_RE.sub("", text).strip()
    return matches if leftover == "" else []


async def auto_enlarge(message: discord.Message) -> bool:
    matches = is_emoji_only_message(message.content)
    if len(matches) != 1:
        return False
    match = matches[0]
    animated = match.group(1) == "a"
    emoji_id = match.group(3)
    ext = "gif" if animated else "png"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=4096"
    embeds = [poster_embed(message.author, url)]
    await message.channel.send(embeds=embeds)
    try:
        await message.delete()
    except discord.Forbidden:
        log.warning("원본 삭제 실패: 메시지 관리 권한 필요")
    except discord.HTTPException:
        log.exception("원본 삭제 실패")
    return True


async def is_command_message(message: discord.Message) -> bool:
    prefixes = await bot.get_prefix(message)
    if isinstance(prefixes, str):
        prefixes = (prefixes,)
    return message.content.startswith(tuple(prefixes))


@bot.event
async def on_ready():
    print(f"로그인: {bot.user} | 서버 {len(bot.guilds)}개")
    if not getattr(bot, "_slash_synced", False):
        bot._slash_synced = True
        for guild in bot.guilds:
            try:
                bot.tree.copy_global_to(guild=guild)
                synced = await bot.tree.sync(guild=guild)
                print(f"슬래시 동기화: {guild.name} → {len(synced)}개")
            except discord.Forbidden:
                print(f"슬래시 동기화 실패({guild.name}): applications.commands 스코프 필요")
            except Exception as e:
                print(f"슬래시 동기화 실패({guild.name}): {e}")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if message.guild and not await is_command_message(message):
        local_emojis = {str(e.id): e for e in await load_guild_emojis(message.guild)}
        local_stickers = {str(s.id): s for s in await load_guild_stickers(message.guild)}

        for match in EMOJI_RE.finditer(message.content):
            emoji_id = match.group(3)
            local = local_emojis.get(emoji_id)
            if local:
                await bump_emoji(message.guild.id, emoji_id, local.name, local.animated)

        for sticker in message.stickers:
            local = local_stickers.get(str(sticker.id))
            if local:
                await bump_sticker(message.guild.id, str(local.id), local.name)

        try:
            enlarged = await auto_enlarge(message)
        except discord.HTTPException as e:
            print(f"자동 확대 실패: {e}")
            enlarged = False
        if not enlarged:
            try:
                await maybe_fun_chat(message)
            except Exception as e:
                print(f"대화 실패: {e}")

    await bot.process_commands(message)


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if payload.guild_id is None or payload.emoji.id is None:
        return
    if bot.user and payload.user_id == bot.user.id:
        return
    if payload.member and payload.member.bot:
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return
    local = discord.utils.get(guild.emojis, id=payload.emoji.id)
    if local is None:
        try:
            fetched = await load_guild_emojis(guild)
            local = discord.utils.get(fetched, id=payload.emoji.id)
        except Exception:
            local = None
    if local is None:
        return
    await bump_emoji(guild.id, str(local.id), local.name, local.animated)


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.MissingPermissions):
        await ctx.reply("서버 관리 권한이 필요합니다.", mention_author=False)
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.reply(f"잠시만요. `{error.retry_after:.1f}`초 뒤에 다시 시도해 주세요.", mention_author=False)
    elif isinstance(error, commands.CommandNotFound):
        return
    elif isinstance(error, commands.BadArgument):
        await ctx.reply("`이모지` 또는 `스티커`로 지정해 주세요.", mention_author=False)
    else:
        print(f"[command error] {type(error).__name__}: {error}")
        await ctx.reply("명령 처리 중 오류가 났습니다.", mention_author=False)


def kind_error() -> str:
    return "종류는 `이모지` 또는 `스티커`입니다. 예: `/인기 종류:이모지`"


async def build_popular_embed(guild: discord.Guild, kind: str) -> discord.Embed:
    guild_id = str(guild.id)
    since = await stats_since_ts(guild.id)
    show_emoji = kind in ("all", "emoji")
    show_sticker = kind in ("all", "sticker")

    alive_emoji = {str(e.id): e for e in await load_guild_emojis(guild)}
    alive_sticker = {str(s.id): s for s in await load_guild_stickers(guild)}

    emoji_rows = []
    sticker_rows = []
    if show_emoji:
        emoji_rows = [
            r
            for r in await fetchall(
                """
                SELECT emoji_id, count FROM emoji_stats
                WHERE guild_id = ? AND count > 0
                ORDER BY count DESC, emoji_name ASC
                """,
                (guild_id,),
            )
            if r["emoji_id"] in alive_emoji
        ][:TOP_N]
    if show_sticker:
        sticker_rows = [
            r
            for r in await fetchall(
                """
                SELECT sticker_id, count FROM sticker_stats
                WHERE guild_id = ? AND count > 0
                ORDER BY count DESC, sticker_name ASC
                """,
                (guild_id,),
            )
            if r["sticker_id"] in alive_sticker
        ][:TOP_N]

    title_kind = {"emoji": "인기 이모지", "sticker": "인기 스티커", "all": "인기"}.get(kind, "인기")
    embed = discord.Embed(
        title=f"🔥 {guild.name} {title_kind}",
        description=f"집계 기간: **{period_text(since)}**",
        color=discord.Color.gold(),
    )

    if show_emoji:
        if emoji_rows:
            lines = [
                rank_line(i, str(alive_emoji[r["emoji_id"]]), int(r["count"]))
                for i, r in enumerate(emoji_rows, 1)
            ]
            embed.add_field(
                name=f"인기 이모지 TOP {len(emoji_rows)}",
                value="\n".join(lines),
                inline=False,
            )
        elif alive_emoji:
            embed.add_field(name="인기 이모지", value="아직 사용 기록이 없습니다.", inline=False)
        else:
            embed.add_field(name="인기 이모지", value="이 서버에 올린 커스텀 이모지가 없습니다.", inline=False)

    if show_sticker:
        if sticker_rows:
            lines = [
                rank_line(i, f"`{alive_sticker[r['sticker_id']].name}`", int(r["count"]))
                for i, r in enumerate(sticker_rows, 1)
            ]
            embed.add_field(
                name=f"인기 스티커 TOP {len(sticker_rows)}",
                value="\n".join(lines),
                inline=False,
            )
        elif alive_sticker:
            embed.add_field(name="인기 스티커", value="아직 사용 기록이 없습니다.", inline=False)
        else:
            embed.add_field(name="인기 스티커", value="이 서버에 올린 스티커가 없습니다.", inline=False)

    embed.set_footer(text="이 서버 이모지·스티커만 · 채팅 + 리액션 · 명령어 제외")
    return embed


async def build_unpopular_embed(guild: discord.Guild, kind: str) -> discord.Embed:
    guild_id = str(guild.id)
    since = await stats_since_ts(guild.id)
    show_emoji = kind in ("all", "emoji")
    show_sticker = kind in ("all", "sticker")

    used_emoji = {
        r["emoji_id"]: int(r["count"])
        for r in await fetchall(
            "SELECT emoji_id, count FROM emoji_stats WHERE guild_id = ?",
            (guild_id,),
        )
    }
    used_sticker = {
        r["sticker_id"]: int(r["count"])
        for r in await fetchall(
            "SELECT sticker_id, count FROM sticker_stats WHERE guild_id = ?",
            (guild_id,),
        )
    }

    guild_emojis = await load_guild_emojis(guild)
    guild_stickers = await load_guild_stickers(guild)

    zero_emojis, low_emojis = [], []
    for e in guild_emojis:
        n = used_emoji.get(str(e.id), 0)
        if n == 0:
            zero_emojis.append(e)
        elif n <= LOW_USE_MAX:
            low_emojis.append((e, n))
    low_emojis.sort(key=lambda x: (x[1], x[0].name))

    zero_stickers, low_stickers = [], []
    for s in guild_stickers:
        n = used_sticker.get(str(s.id), 0)
        if n == 0:
            zero_stickers.append(s)
        elif n <= LOW_USE_MAX:
            low_stickers.append((s, n))
    low_stickers.sort(key=lambda x: (x[1], x[0].name))

    title_kind = {"emoji": "비인기 이모지", "sticker": "비인기 스티커", "all": "비인기"}.get(kind, "비인기")
    lines_desc = [f"집계 기간: **{period_text(since)}**"]
    if show_emoji:
        lines_desc.append(
            f"이모지 슬롯 {len(guild_emojis)}개 중 미사용 {len(zero_emojis)}개"
        )
    if show_sticker:
        lines_desc.append(
            f"스티커 슬롯 {len(guild_stickers)}개 중 미사용 {len(zero_stickers)}개"
        )

    embed = discord.Embed(
        title=f"🗑️ {guild.name} {title_kind}",
        description="\n".join(lines_desc),
        color=discord.Color.red(),
    )

    if show_emoji:
        if not guild_emojis:
            embed.add_field(name="비인기 이모지", value="이 서버에 올린 커스텀 이모지가 없습니다.", inline=False)
        else:
            if zero_emojis:
                preview, hidden = join_fit(str(e) for e in zero_emojis)
                note = f"\n*외 {hidden}개 생략*" if hidden else ""
                embed.add_field(
                    name=f"미사용 이모지 {len(zero_emojis)}개",
                    value=preview + note,
                    inline=False,
                )
            else:
                embed.add_field(name="미사용 이모지", value="전부 1회 이상 쓰였습니다.", inline=False)
            if low_emojis:
                preview, hidden = join_fit(
                    (f"{e}  —  **{n}회**" for e, n in low_emojis),
                    sep="\n",
                )
                note = f"\n*외 {hidden}개 생략*" if hidden else ""
                embed.add_field(
                    name=f"저조한 이모지 (1~{LOW_USE_MAX}회) {len(low_emojis)}개",
                    value=preview + note,
                    inline=False,
                )

    if show_sticker:
        if not guild_stickers:
            embed.add_field(name="비인기 스티커", value="이 서버에 올린 스티커가 없습니다.", inline=False)
        else:
            if zero_stickers:
                names, hidden = join_fit((f"`{s.name}`" for s in zero_stickers), sep=", ")
                note = f" 외 {hidden}개" if hidden else ""
                embed.add_field(
                    name=f"미사용 스티커 {len(zero_stickers)}개",
                    value=names + note,
                    inline=False,
                )
            else:
                embed.add_field(name="미사용 스티커", value="전부 1회 이상 쓰였습니다.", inline=False)
            if low_stickers:
                preview, hidden = join_fit(
                    (f"`{s.name}`  —  **{n}회**" for s, n in low_stickers),
                    sep="\n",
                )
                note = f"\n*외 {hidden}개 생략*" if hidden else ""
                embed.add_field(
                    name=f"저조한 스티커 (1~{LOW_USE_MAX}회) {len(low_stickers)}개",
                    value=preview + note,
                    inline=False,
                )

    embed.set_footer(text="0회 = 이 집계 기간 동안 한 번도 안 보임 · 외부 서버 이모지 제외")
    return embed


@bot.hybrid_command(name="인기", aliases=["통계", "stats"], description="인기 이모지·스티커")
@app_commands.describe(종류="이모지 / 스티커 / 전체")
@app_commands.choices(
    종류=[
        app_commands.Choice(name="이모지", value="emoji"),
        app_commands.Choice(name="스티커", value="sticker"),
        app_commands.Choice(name="전체", value="all"),
    ]
)
@commands.guild_only()
@commands.cooldown(1, 5, commands.BucketType.channel)
async def popular(ctx: commands.Context, 종류: Optional[str] = None):
    kind = 종류 if 종류 in ("emoji", "sticker", "all") else parse_kind(종류)
    if kind is None:
        await ctx.reply(kind_error(), mention_author=False)
        return
    embed = await build_popular_embed(ctx.guild, kind)
    await ctx.reply(embed=embed, mention_author=False)


@bot.hybrid_command(name="비인기", aliases=["unused", "방출", "미사용"], description="비인기 이모지·스티커")
@app_commands.describe(종류="이모지 / 스티커 / 전체")
@app_commands.choices(
    종류=[
        app_commands.Choice(name="이모지", value="emoji"),
        app_commands.Choice(name="스티커", value="sticker"),
        app_commands.Choice(name="전체", value="all"),
    ]
)
@commands.guild_only()
@commands.cooldown(1, 5, commands.BucketType.channel)
async def unpopular(ctx: commands.Context, 종류: Optional[str] = None):
    kind = 종류 if 종류 in ("emoji", "sticker", "all") else parse_kind(종류)
    if kind is None:
        await ctx.reply(kind_error(), mention_author=False)
        return
    embed = await build_unpopular_embed(ctx.guild, kind)
    await ctx.reply(embed=embed, mention_author=False)


@bot.hybrid_command(name="통계초기화", aliases=["초기화"], description="이 서버 사용량 집계를 처음부터 다시")
@commands.guild_only()
@commands.has_permissions(manage_guild=True)
async def reset_stats(ctx: commands.Context):
    n = await reset_guild_stats(ctx.guild.id)
    await ctx.reply(
        f"집계를 초기화했습니다. 이전 기록 **{n}개**를 지웠습니다.\n지금부터 다시 셉니다.",
        mention_author=False,
    )


def load_secret(name: str, filename: str) -> str:
    val = os.getenv(name, "").strip()
    if val:
        return val
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, filename), filename):
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
    return ""


def setting_get(key: str, default: str = "") -> str:
    cursor.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    if row and row["value"]:
        return str(row["value"])
    return default


def setting_set(key: str, value: str) -> None:
    cursor.execute(
        """
        INSERT INTO bot_settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )
    conn.commit()


def ai_provider() -> str:
    return setting_get("ai_provider", DEFAULT_PROVIDER).strip().lower()


def ai_model() -> str:
    return setting_get("ai_model", DEFAULT_MODEL).strip()


def ai_base_url() -> str:
    return setting_get("ai_base_url", DEFAULT_OPENAI_URL).rstrip("/")


def load_openrouter_key() -> str:
    return load_secret("OPENROUTER_API_KEY", "openrouter.txt")


def load_gemini_key() -> str:
    return load_secret("GEMINI_API_KEY", "gemini.txt")


def load_openai_key() -> str:
    return load_secret("OPENAI_API_KEY", "openai.txt")


def current_ai_key() -> str:
    p = ai_provider()
    if p == "gemini":
        return load_gemini_key()
    if p == "openai":
        return load_openai_key()
    return load_openrouter_key()


async def openai_compat_raw(url: str, key: str, model: str, messages: list[dict], max_tokens: int) -> str:
    import aiohttp

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max(max_tokens, 1024),
        "temperature": 0.9,
        "reasoning": {"effort": "low", "exclude": True},
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://discord.com",
        "X-Title": "kei-bot",
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{url}/chat/completions",
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=45),
        ) as resp:
            data = await resp.json(content_type=None)
            status = resp.status
    if status >= 400:
        print(f"LLM {status}: {data}")
        return ""
    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError):
        return ""


async def gemini_raw(messages: list[dict], max_tokens: int) -> str:
    import aiohttp

    key = load_gemini_key()
    if not key:
        return ""
    model = ai_model()
    if "/" in model:
        model = model.split("/")[-1]
    system = ""
    user = ""
    for m in messages:
        if m.get("role") == "system":
            system += m.get("content", "") + "\n"
        else:
            user += m.get("content", "") + "\n"
    payload = {
        "systemInstruction": {"parts": [{"text": system.strip() or " "}]},
        "contents": [{"role": "user", "parts": [{"text": user.strip()}]}],
        "generationConfig": {
            "maxOutputTokens": max(max_tokens, 512),
            "temperature": 0.9,
            "thinkingConfig": {"thinkingLevel": "LOW"},
        },
        "safetySettings": [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_CIVIC_INTEGRITY", "threshold": "BLOCK_NONE"},
        ],
    }
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    async with aiohttp.ClientSession() as session:
        async with session.post(
            url,
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await resp.json(content_type=None)
            status = resp.status
    if status >= 400:
        print(f"Gemini {status}: {data}")
        return ""
    try:
        parts = data["candidates"][0]["content"].get("parts") or []
        texts = [p.get("text", "") for p in parts if p.get("text") and not p.get("thought")]
        out = "\n".join(t.strip() for t in texts if t.strip())
        if out:
            return out
        print(f"Gemini empty parts: {data.get('candidates')}")
        return ""
    except (KeyError, IndexError, TypeError) as e:
        print(f"Gemini parse: {e} {data}")
        return ""


async def openrouter_raw(messages: list[dict], max_tokens: int = 120) -> str:
    provider = ai_provider()
    if provider == "gemini":
        return await gemini_raw(messages, max_tokens)
    if provider == "openai":
        key = load_openai_key()
        if not key:
            return ""
        return await openai_compat_raw(ai_base_url(), key, ai_model(), messages, max_tokens)
    key = load_openrouter_key()
    if not key:
        return ""
    return await openai_compat_raw(
        "https://openrouter.ai/api/v1",
        key,
        ai_model(),
        messages,
        max_tokens,
    )


async def openrouter_chat(user_text: str) -> str:
    return (await openrouter_raw(
        [
            {"role": "system", "content": chat_system()},
            {"role": "user", "content": user_text[:500]},
        ],
        max_tokens=80,
    ))[:300]


TAG_PREFIX_RE = re.compile(
    r"^\s*[\(\[]\s*([a-z_]+)\s*[\)\]]\s*",
    re.IGNORECASE,
)


def extract_json_obj(text: str) -> Optional[dict]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def salvage_speech(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    m = re.search(r'"말"\s*:\s*"(.*?)(?:"\s*,|\s*$)', text, re.DOTALL)
    if not m:
        m = re.search(r'"reply"\s*:\s*"(.*?)(?:"\s*,|\s*$)', text, re.DOTALL)
    if m:
        speech = m.group(1)
        speech = speech.replace('\\"', '"').replace("\\n", " ").strip()
        speech = re.sub(r'"\s*,\s*"태그".*$', "", speech).strip()
        return speech
    if text.startswith("{") or text.startswith('"말"'):
        text = re.sub(r'^[\s{]*"말"\s*:\s*"?', "", text)
        text = re.sub(r'"\s*,\s*"태그".*$', "", text)
        return text.strip(' "')
    return text


def salvage_tag(text: str, tags: list[str]) -> Optional[str]:
    m = re.search(r'"태그"\s*:\s*"([a-z_]+)"', text, re.I)
    if m and m.group(1).lower() in tags:
        return m.group(1).lower()
    return None


REFUSAL_MARKERS = (
    "부적절하고 모욕적인",
    "응답할 수 없습니다",
    "수행할 수 없습니다",
    "존중하는 표현을 사용",
    "성적인 신체 노출",
    "부적절한 성적",
    "성적으로 노골",
    "노골적인 묘사",
    "해당 요청은",
    "i cannot",
    "i can't assist",
    "sorry, but i can't",
    "as an ai",
    "인공지능으로서",
    "정책을 위반",
)


def looks_like_refusal(text: str) -> bool:
    low = text.lower()
    return any(m.lower() in low for m in REFUSAL_MARKERS)


def kei_deflect() -> str:
    return "그런 식으로는, 대답 안 해요. ……다른 얘기 하시죠."


def clip_speech(text: str, max_chars: int = 160) -> str:
    text = text.replace("\r", "").strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for mark in ("요.", "요!", "요?", "죠.", "죠!", "죠?", "요……", "!", "?", "。"):
        i = cut.rfind(mark)
        if i >= 24:
            return cut[: i + len(mark)].strip()
    return cut.rstrip(" ,，") + "…"


def clean_reply(text: str, tags: list[str]) -> tuple[str, Optional[str]]:
    tag = None
    match = TAG_PREFIX_RE.match(text)
    if match and match.group(1).lower() in tags:
        tag = match.group(1).lower()
        text = text[match.end() :].strip()
    return text[:300], tag


def memory_ids(guild: Optional[discord.Guild], user_id: int) -> tuple[str, str]:
    return (str(guild.id) if guild else "0", str(user_id))


def chat_history(guild: Optional[discord.Guild], user_id: int) -> list[dict]:
    gid, uid = memory_ids(guild, user_id)
    cursor.execute(
        """
        SELECT role, content FROM chat_turns
        WHERE guild_id = ? AND user_id = ?
        ORDER BY id DESC LIMIT ?
        """,
        (gid, uid, CHAT_MEMORY_MAX),
    )
    rows = cursor.fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def remember_turn(guild: Optional[discord.Guild], user_id: int, user_text: str, reply: str) -> None:
    gid, uid = memory_ids(guild, user_id)
    now = int(time.time())
    cursor.execute(
        "INSERT INTO chat_turns (guild_id, user_id, role, content, ts) VALUES (?, ?, 'user', ?, ?)",
        (gid, uid, user_text[:TURN_STORE_MAX], now),
    )
    cursor.execute(
        "INSERT INTO chat_turns (guild_id, user_id, role, content, ts) VALUES (?, ?, 'assistant', ?, ?)",
        (gid, uid, reply[:TURN_STORE_MAX], now),
    )
    cursor.execute(
        "SELECT id FROM chat_turns WHERE guild_id = ? AND user_id = ? ORDER BY id DESC",
        (gid, uid),
    )
    extra = [row["id"] for row in cursor.fetchall()][CHAT_MEMORY_MAX:]
    for i in extra:
        cursor.execute("DELETE FROM chat_turns WHERE id = ?", (i,))
    conn.commit()


def user_notes(guild: Optional[discord.Guild], user_id: int) -> str:
    gid, uid = memory_ids(guild, user_id)
    cursor.execute(
        "SELECT notes FROM user_notes WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    )
    row = cursor.fetchone()
    return (row["notes"] if row else "") or ""


def set_user_notes(guild: Optional[discord.Guild], user_id: int, notes: str) -> None:
    gid, uid = memory_ids(guild, user_id)
    cursor.execute(
        """
        INSERT INTO user_notes (guild_id, user_id, notes) VALUES (?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET notes = excluded.notes
        """,
        (gid, uid, notes[:NOTE_STORE_MAX]),
    )
    conn.commit()


def user_turn_count(guild: Optional[discord.Guild], user_id: int) -> int:
    gid, uid = memory_ids(guild, user_id)
    cursor.execute(
        "SELECT COUNT(*) AS n FROM chat_turns WHERE guild_id = ? AND user_id = ? AND role = 'user'",
        (gid, uid),
    )
    row = cursor.fetchone()
    return int(row["n"] if row else 0)


async def maybe_summarize_memory(
    guild: Optional[discord.Guild], user_id: int, history: list[dict]
) -> None:
    if user_turn_count(guild, user_id) % CHAT_SUMMARY_EVERY != 0:
        return
    if not current_ai_key():
        return
    old = user_notes(guild, user_id)
    lines = []
    for m in history[-CHAT_MEMORY_MAX:]:
        who = "선생님" if m.get("role") == "user" else "케이"
        lines.append(f"{who}: {m.get('content', '')}")
    raw = await openrouter_raw(
        [
            {
                "role": "system",
                "content": load_memory_prompt().get("summarize")
                or (
                    "선생님에 대한 사실 메모만 갱신한다. "
                    "이름, 습관, 최근 상황. 한국어 한두 문장."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"기존 메모: {old or '(없음)'}\n"
                    + "\n".join(lines)
                    + "\n갱신된 메모만 출력."
                ),
            },
        ],
        max_tokens=120,
    )
    note = (raw or "").strip()
    if not note or looks_like_refusal(note):
        return
    note = salvage_speech(note) if note.startswith("{") else note
    note = note.replace("\n", " ").strip()[:NOTE_STORE_MAX]
    if note:
        set_user_notes(guild, user_id, note)
        log.info("memory updated user=%s", user_id)


def clear_user_memory(guild: Optional[discord.Guild], user_id: int) -> None:
    gid, uid = memory_ids(guild, user_id)
    cursor.execute("DELETE FROM chat_turns WHERE guild_id = ? AND user_id = ?", (gid, uid))
    cursor.execute("DELETE FROM user_notes WHERE guild_id = ? AND user_id = ?", (gid, uid))
    conn.commit()


async def kei_reply(
    user_text: str,
    tags: list[str],
    history: Optional[list[dict]] = None,
    notes: str = "",
) -> tuple[str, Optional[str]]:
    if not tags:
        return await openrouter_chat(user_text), None
    tag_list = ", ".join(tags)
    system = (
        chat_system()
        + "\n케이로만 대답한다. 정책 안내·거절 문구·시스템 설명을 쓰지 마라. "
        + "이전 대화를 이어서 받아친다. "
    )
    mem_use = load_memory_prompt().get("use")
    if mem_use:
        system += "\n" + mem_use + "\n"
    if notes:
        system += f"이 선생님에 대해 기억: {notes[:NOTE_PROMPT_MAX]}. "
    system += (
        "출력은 JSON 한 덩어리만. "
        + '{"말":"한두 문장","태그":"neutral"} 형식. '
        + "말 안에 태그 이름을 쓰지 마라. "
        + f"태그 값만 이 목록에서 하나: {tag_list}. "
        + "애매하면 태그는 neutral."
    )
    messages = [{"role": "system", "content": system}]
    if history:
        messages.extend(history[-CHAT_MEMORY_MAX:])
    messages.append({"role": "user", "content": user_text[:500]})
    raw = await openrouter_raw(messages, max_tokens=1024)
    if not raw or looks_like_refusal(raw):
        return kei_deflect(), "serious"
    data = extract_json_obj(raw)
    if data:
        reply = str(data.get("말") or data.get("reply") or "").strip()
        tag = str(
            data.get("태그") or data.get("tag") or data.get("primary_id") or ""
        ).strip().lower()
        reply, prefix_tag = clean_reply(reply, tags)
        if not tag or tag not in tags:
            tag = prefix_tag
        if tag not in tags:
            tag = "neutral" if "neutral" in tags else None
        if looks_like_refusal(reply):
            return kei_deflect(), "serious"
        return reply or "……", tag
    reply = salvage_speech(raw)
    tag = salvage_tag(raw, tags)
    reply, prefix_tag = clean_reply(reply, tags)
    if not tag:
        tag = prefix_tag
    if looks_like_refusal(reply):
        return kei_deflect(), "serious"
    if tag not in tags:
        tag = "neutral" if "neutral" in tags else None
    return reply or "……", tag


def guess_tag(user_text: str, tags: list[str]) -> Optional[str]:
    text = user_text.lower()
    for tag in tags:
        if tag and tag in text:
            return tag
    return None


def korean_font(size: int):
    from PIL import ImageFont

    candidates = [
        os.path.join(HERE, "NanumGothic.ttf"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def wrap_text(text: str, font, max_width: int) -> list[str]:
    from PIL import ImageDraw, Image

    dummy = Image.new("RGB", (10, 10))
    draw = ImageDraw.Draw(dummy)
    lines: list[str] = []
    for raw in text.replace("\r", "").split("\n"):
        line = ""
        for ch in raw:
            trial = line + ch
            if draw.textlength(trial, font=font) <= max_width:
                line = trial
            else:
                if line:
                    lines.append(line)
                line = ch
        lines.append(line)
    if len(lines) > 6:
        lines = lines[:6]
        lines[-1] = lines[-1].rstrip() + "…"
    return lines or [""]


def compose_kei_card(face_path: str, speech: str) -> Optional[discord.File]:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("Pillow 없음. pip install Pillow")
        return None
    try:
        canvas = Image.new("RGBA", (KEI_CARD_W, KEI_CARD_H), (28, 28, 32, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((0, 0, 6, KEI_CARD_H), fill=(227, 139, 224, 255))

        with Image.open(face_path) as face:
            face = face.convert("RGBA")
            ratio = KEI_FACE_H / max(face.height, 1)
            fw, fh = int(face.width * ratio), KEI_FACE_H
            resample = getattr(Image, "Resampling", Image).LANCZOS
            face = face.resize((fw, fh), resample)
            x = 10
            y = KEI_CARD_H - fh
            canvas.paste(face, (x, y), face)

        text_x = 10 + fw + 16
        text_w = KEI_CARD_W - text_x - 24
        font = korean_font(26)
        lines = wrap_text(speech, font, text_w)
        line_h = 34
        total_h = line_h * len(lines)
        ty = max(24, (KEI_CARD_H - total_h) // 2)
        for i, line in enumerate(lines):
            draw.text((text_x, ty + i * line_h), line, font=font, fill=(240, 240, 244, 255))

        buf = io.BytesIO()
        canvas.convert("RGB").save(buf, format="PNG")
        buf.seek(0)
        log.info("kei card ok")
        return discord.File(buf, filename="kei_card.png")
    except Exception:
        log.exception("대사 카드 실패")
        return None


def attach_kei_image(path: str) -> Optional[discord.File]:
    name = os.path.splitext(os.path.basename(path))[0] + ".png"
    try:
        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail((KEI_IMAGE_SIZE, KEI_IMAGE_SIZE))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            buf.seek(0)
        return discord.File(buf, filename=name)
    except ImportError:
        print("Pillow 없음. pip install Pillow")
        return discord.File(path, filename=os.path.basename(path))
    except Exception as e:
        print(f"이미지 리사이즈 실패: {e}")
        return discord.File(path, filename=os.path.basename(path))


async def send_kei(
    destination,
    user_text: str,
    guild: Optional[discord.Guild],
    reply_to=None,
    user_id: Optional[int] = None,
) -> None:
    gid = guild.id if guild else None
    tags = hosted_tags(gid)
    uid = user_id or 0
    log.info("kei tags=%s", tags)
    reply, tag = await kei_reply(
        user_text,
        tags,
        history=chat_history(guild, uid),
        notes=user_notes(guild, uid),
    )
    if not reply:
        reply = "지금은 말이 안 나와요."
    reply = clip_speech(reply)
    if not tag:
        tag = guess_tag(user_text, tags) or FALLBACK_TAG
    path = pick_image_by_tag(gid, tag)
    log.info("kei tag=%s path=%s", tag, path)
    kwargs = {"mention_author": False}
    image_file = None
    if path and os.path.isfile(path):
        image_file = await asyncio.to_thread(compose_kei_card, path, reply)
        if image_file is None:
            image_file = attach_kei_image(path)
            kwargs["content"] = reply
    else:
        kwargs["content"] = reply
        log.warning("kei image missing. HOST_DIR=%s", HOST_DIR)
    if image_file:
        kwargs["file"] = image_file
    remember_turn(guild, uid, user_text, reply)
    if reply_to is not None:
        await reply_to.reply(**kwargs)
    else:
        await destination.send(**kwargs)
    try:
        await maybe_summarize_memory(guild, uid, chat_history(guild, uid))
    except Exception:
        log.exception("memory summarize")


def wants_chat(message: discord.Message) -> bool:
    if bot.user is None:
        return False
    if bot.user in message.mentions:
        return True
    ref = message.reference
    if ref and isinstance(ref.resolved, discord.Message):
        return ref.resolved.author.id == bot.user.id
    return False


async def maybe_fun_chat(message: discord.Message) -> None:
    if not wants_chat(message):
        return
    if is_emoji_only_message(message.content):
        return
    if not current_ai_key() or not load_chat_prompt():
        return
    text = message.clean_content
    if bot.user:
        text = text.replace(f"@{bot.user.display_name}", "").strip()
    if not text:
        text = "안녕"
    now = time.time()
    last = AI_COOLDOWN.get(message.author.id, 0)
    if now - last < AI_COOLDOWN_SEC:
        return
    AI_COOLDOWN[message.author.id] = now
    async with message.channel.typing():
        await send_kei(
            message.channel, text, message.guild, reply_to=message, user_id=message.author.id
        )


@bot.hybrid_command(name="케이야", aliases=["말해", "대화"], description="케이가 한두 줄로 받아치고 그림을 붙입니다")
@app_commands.describe(말="아무 말")
@commands.cooldown(1, 8, commands.BucketType.user)
async def keiya(ctx: commands.Context, *, 말: str):
    if not current_ai_key():
        await ctx.reply(
            f"대화 키가 없습니다. 지금 제공자는 `{ai_provider()}` 입니다.",
            mention_author=False,
        )
        return
    if not load_chat_prompt():
        await ctx.reply("`prompt.txt`가 없거나 비어 있습니다.", mention_author=False)
        return
    async with ctx.typing():
        await send_kei(ctx.channel, 말, ctx.guild, reply_to=ctx, user_id=ctx.author.id)


@bot.hybrid_command(name="기억", description="케이가 나에 대해 기억 중인 내용")
async def memory_show(ctx: commands.Context):
    notes = user_notes(ctx.guild, ctx.author.id)
    hist = chat_history(ctx.guild, ctx.author.id)
    turns = len(hist)
    text = notes or "(적어 둔 메모 없음)"
    await ctx.reply(
        f"메모: {text}\n최근 대화 {turns}줄 기억 중.",
        mention_author=False,
    )


@bot.hybrid_command(name="기억추가", description="나에 대해 기억시킬 메모")
@app_commands.describe(내용="예: 이름은 에프이, 밤에 잘 안 잠")
async def memory_add(ctx: commands.Context, *, 내용: str):
    old = user_notes(ctx.guild, ctx.author.id)
    merged = (old + " / " + 내용).strip(" /") if old else 내용.strip()
    set_user_notes(ctx.guild, ctx.author.id, merged)
    await ctx.reply("기억해 둘게요.", mention_author=False)


@bot.hybrid_command(name="기억지우기", description="나와의 대화 기억 삭제")
async def memory_clear(ctx: commands.Context):
    clear_user_memory(ctx.guild, ctx.author.id)
    await ctx.reply("기억을 지웠습니다.", mention_author=False)


@bot.hybrid_command(name="제공자", description="대화 API 바꾸기 (관리자)")
@app_commands.describe(이름="openrouter / gemini / openai")
@app_commands.choices(
    이름=[
        app_commands.Choice(name="openrouter", value="openrouter"),
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="openai", value="openai"),
    ]
)
@commands.has_permissions(manage_guild=True)
async def set_provider(ctx: commands.Context, 이름: str):
    name = 이름.strip().lower()
    if name not in ("openrouter", "gemini", "openai"):
        await ctx.reply("`openrouter` `gemini` `openai` 중 하나.", mention_author=False)
        return
    setting_set("ai_provider", name)
    await ctx.reply(
        f"제공자 `{name}` · 모델 `{ai_model()}`\n"
        f"키 파일: openrouter.txt / gemini.txt / openai.txt",
        mention_author=False,
    )


@bot.hybrid_command(name="모델", description="대화 모델 이름 바꾸기 (관리자)")
@app_commands.describe(이름="예: google/gemini-2.5-flash 또는 gemini-2.5-flash")
@commands.has_permissions(manage_guild=True)
async def set_model(ctx: commands.Context, *, 이름: str):
    name = 이름.strip()
    if not name or len(name) > 80:
        await ctx.reply("모델 이름이 이상합니다.", mention_author=False)
        return
    if ai_provider() == "gemini" and "/" in name:
        name = name.split("/")[-1]
    setting_set("ai_model", name)
    await ctx.reply(f"모델 `{name}` · 제공자 `{ai_provider()}`", mention_author=False)


@bot.hybrid_command(name="엔드포인트", description="OpenAI 호환 주소 바꾸기 (관리자)")
@app_commands.describe(주소="예: https://api.openai.com/v1")
@commands.has_permissions(manage_guild=True)
async def set_endpoint(ctx: commands.Context, 주소: str):
    url = 주소.strip().rstrip("/")
    if not url.startswith("http"):
        await ctx.reply("http로 시작하는 주소를 넣어 주세요.", mention_author=False)
        return
    setting_set("ai_base_url", url)
    setting_set("ai_provider", "openai")
    await ctx.reply(f"엔드포인트 `{url}` · 제공자 `openai`", mention_author=False)


@bot.hybrid_command(name="ai상태", description="지금 쓰는 대화 API")
async def ai_status(ctx: commands.Context):
    key_ok = "있음" if current_ai_key() else "없음"
    await ctx.reply(
        f"제공자 `{ai_provider()}`\n모델 `{ai_model()}`\n"
        f"엔드포인트 `{ai_base_url()}`\n키 {key_ok}",
        mention_author=False,
    )


@bot.hybrid_command(name="도움", aliases=["도움말", "명령"], description="명령어 안내")
async def help_cmd(ctx: commands.Context):
    embed = discord.Embed(
        title="케이",
        description="커스텀 이모지만 보내면 크게 올립니다. 스티커는 확대하지 않습니다.",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="/인기", value="`이모지` `스티커` `전체` — 사용 횟수 TOP 10", inline=False)
    embed.add_field(name="/비인기", value="`이모지` `스티커` `전체` — 미사용·저조 사용", inline=False)
    embed.add_field(name="/케이야", value="한두 줄 + `hosted/` 폴더 그림. 멘션·답장도 됨", inline=False)
    embed.add_field(name="/기억지우기", value="나와의 대화 기억 삭제", inline=False)
    embed.add_field(name="/통계초기화", value="집계 기간을 오늘부터 다시 (관리자)", inline=False)
    embed.add_field(name="/제공자 /모델 /엔드포인트 /ai상태", value="대화 API 바꾸기 (관리자)", inline=False)
    embed.set_footer(text="채팅·리액션 집계 · 이 서버에 올린 항목만")
    await ctx.reply(embed=embed, mention_author=False)


def load_token() -> str:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if token:
        return token
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, "token.txt"), "token.txt"):
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                token = f.read().strip()
            if token:
                return token
    raise SystemExit(
        "토큰이 없습니다. /root/token.txt 에 넣거나 "
        "환경변수 DISCORD_TOKEN 을 설정하세요."
    )


if __name__ == "__main__":
    bot.run(load_token())
 