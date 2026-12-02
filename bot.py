"""Aris Discord bot. Python 3.10+."""
import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Literal

import discord
from discord import app_commands
from dotenv import load_dotenv

from card import render_card
from chat import Conversation
from stats import Statistics

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
EMOJI = re.compile(r"<(a?):([A-Za-z0-9_]+):(\d+)>")
log = logging.getLogger("aris")


class Aris(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.tree = app_commands.CommandTree(self)
        self.stats = Statistics(ROOT / "data" / "aris-stats.db")
        self.chat = Conversation(ROOT, os.getenv("OPENROUTER_API_KEY", "").strip(),
                                 os.getenv("OPENROUTER_MODEL", "").strip())
        self.synced = set()

    async def setup_hook(self):
        await self.chat.start()

    async def close(self):
        await self.chat.close()
        await super().close()

    async def sync_commands(self, guild):
        if guild.id in self.synced:
            return
        self.tree.copy_global_to(guild=guild)
        try:
            await self.tree.sync(guild=guild)
        except discord.HTTPException:
            log.exception("서버 명령어 등록 실패 (%s)", guild.id)
        else:
            self.synced.add(guild.id)

    async def on_ready(self):
        for guild in self.guilds:
            await self.sync_commands(guild)
        log.info("아리스 준비 완료")

    async def on_guild_join(self, guild):
        await self.sync_commands(guild)

    async def on_raw_reaction_add(self, event):
        if not event.guild_id or not event.emoji.id or event.user_id == self.user.id:
            return
        if not event.member or event.member.bot:
            return
        guild = self.get_guild(event.guild_id)
        emoji = self.get_emoji(event.emoji.id)
        if guild and emoji and emoji.guild_id == guild.id:
            await asyncio.to_thread(self.stats.record, guild.id, [emoji], [])

    async def on_message(self, message):
        if not message.guild or message.author.bot or message.webhook_id:
            return
        guild = message.guild
        emojis = []
        for match in EMOJI.finditer(message.content):
            emoji = self.get_emoji(int(match[3]))
            if emoji and emoji.guild_id == guild.id:
                emojis.append(emoji)
        if message.stickers:
            local = {s.id for s in guild.stickers}
            stickers = [s for s in message.stickers if s.id in local]
        else:
            stickers = []
        if emojis or stickers:
            await asyncio.to_thread(self.stats.record, guild.id, emojis, stickers)

        match = EMOJI.fullmatch(message.content.strip())
        if match and not (message.attachments or message.stickers or message.reference or message.poll):
            extension = "gif" if match[1] else "png"
            embed = discord.Embed()
            embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
            embed.set_image(url=f"https://cdn.discordapp.com/emojis/{match[3]}.{extension}?size=4096")
            await message.channel.send(embed=embed)
            try:
                await message.delete()
            except discord.HTTPException:
                log.info("이모지 원본 메시지를 삭제할 수 없습니다.")
            return

        ref = message.reference
        original = ref.resolved if ref else None
        called = self.user in message.mentions
        replied = isinstance(original, discord.Message) and original.author.id == self.user.id
        if called or replied:
            question = re.sub(rf"<@!?{self.user.id}>", "", message.content).strip() or "아리스야"
            async def send(text, path):
                await deliver(message.channel.send, text, path)
            async with message.channel.typing():
                await self.chat.respond((guild.id, message.channel.id, message.author.id), question, send)


async def deliver(send, text, path):
    if path:
        try:
            card = await asyncio.to_thread(render_card, path, text)
        except (OSError, ValueError):
            log.exception("대사 카드를 만들 수 없습니다.")
        else:
            with card:
                file = discord.File(card, filename="aris-card.png", description=text)
                try:
                    await send(file=file)
                    return
                except discord.Forbidden:
                    log.info("카드 첨부 권한이 없습니다.")
                finally:
                    file.close()
    await send(text)


bot = Aris()
Kind = Literal["전체", "이모지", "스티커"]


@bot.tree.command(name="아리스야", description="아리스와 짧게 대화해요.")
@app_commands.describe(내용="아리스에게 건넬 말")
@app_commands.checks.cooldown(1, 8)
async def converse(interaction: discord.Interaction, 내용: app_commands.Range[str, 1, 600]):
    await interaction.response.defer()
    async def send(text, path):
        await deliver(interaction.followup.send, text, path)
    await bot.chat.respond((interaction.guild_id, interaction.channel_id, interaction.user.id), 내용, send)


async def ranking(interaction, kind, popular):
    guild = interaction.guild
    since, emojis, stickers = await asyncio.to_thread(bot.stats.report, guild.id)
    title = "자주 쓴 항목" if popular else "적게 쓴 항목"
    embed = discord.Embed(title=title, description=f"집계 시작 · <t:{since}:f>" if since else "아직 사용 기록이 없어요.")
    for label, items, counts in (("이모지", guild.emojis, emojis), ("스티커", guild.stickers, stickers)):
        if kind not in ("전체", label):
            continue
        rows = [(counts.get(str(item.id), 0), item.name, item.id, item) for item in items]
        rows.sort(key=lambda row: ((-1 if popular else 1) * row[0], row[1], row[2]))
        entries = [row for row in rows if (row[0] > 0 if popular else row[0] <= 2)]
        shown = entries[:10] if popular else entries
        lines = []
        length = 0
        for count, name, _, item in shown:
            display = str(item) if label == "이모지" else discord.utils.escape_markdown(name)
            line = f"{display} · {count}회"
            if length + len(line) + 1 > 960:
                break
            lines.append(line)
            length += len(line) + 1
        if len(shown) > len(lines):
            lines.append(f"외 {len(shown) - len(lines)}개")
        embed.add_field(name=label, value="\n".join(lines) or "해당하는 항목이 없어요.", inline=False)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="인기", description="많이 쓴 이모지와 스티커를 종류별로 10개까지 보여 줘요.")
@app_commands.describe(종류="확인할 항목")
async def popular(interaction: discord.Interaction, 종류: Kind = "전체"):
    await ranking(interaction, 종류, True)


@bot.tree.command(name="비인기", description="사용 횟수가 0~2회인 이모지와 스티커를 보여 줘요.")
@app_commands.describe(종류="확인할 항목")
async def unpopular(interaction: discord.Interaction, 종류: Kind = "전체"):
    await ranking(interaction, 종류, False)


@bot.tree.command(name="통계초기화", description="이 서버의 사용 횟수를 지우고 오늘부터 다시 집계해요.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(확인="기록을 지우려면 True를 선택해 주세요.")
async def reset(interaction: discord.Interaction, 확인: bool):
    if 확인:
        await asyncio.to_thread(bot.stats.reset, interaction.guild_id)
    await interaction.response.send_message("통계를 초기화했어요." if 확인 else "초기화를 취소했어요.", ephemeral=True)


async def bot_owner(interaction):
    application = await bot.application_info()
    owner_id = application.team.owner_id if application.team else application.owner.id
    if interaction.user.id != owner_id:
        raise app_commands.CheckFailure()
    return True


@bot.tree.command(name="ai상태", description="OpenRouter 설정과 최근 대화 요청 결과를 확인해요.")
@app_commands.check(bot_owner)
async def ai_status(interaction: discord.Interaction):
    chat = bot.chat
    embed = discord.Embed(title="AI 상태")
    embed.add_field(name="제공자", value="OpenRouter", inline=False)
    embed.add_field(name="모델", value=chat.model or "미설정", inline=False)
    embed.add_field(name="API 키", value="설정됨" if chat.api_key else "미설정")
    embed.add_field(name="웹 검색 도구", value="켜짐" if chat.search else "꺼짐")
    embed.add_field(name="표정 태그", value=str(len(chat.tags)))
    embed.add_field(name="최근 요청", value=chat.last_result, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="모델", description="OpenRouter 대화 모델을 바꿔요.")
@app_commands.describe(모델="OpenRouter 모델 ID")
@app_commands.check(bot_owner)
async def set_model(interaction: discord.Interaction, 모델: app_commands.Range[str, 1, 150]):
    model = 모델.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+", model) and not re.fullmatch(r"@preset/[A-Za-z0-9_-]+", model):
        await interaction.response.send_message("제공자/모델 또는 @preset/이름를 입력해 주세요.", ephemeral=True)
        return
    bot.chat.set_model(model)
    await interaction.response.send_message(f"대화 모델을 `{model}`로 변경했어요.", ephemeral=True)


@bot.tree.command(name="기억", description="이 서버에서 아리스가 기억한 내 취향을 보거나 지워요.")
async def preferences(interaction: discord.Interaction, 작업: Literal["보기", "삭제"] = "보기"):
    guild, user = interaction.guild_id, interaction.user.id
    if 작업 == "삭제":
        if any(key[0] == guild and key[2] == user for key in bot.chat.busy):
            await interaction.response.send_message("진행 중인 대화가 끝나면 다시 시도해 주세요.", ephemeral=True)
            return
        for key in list(bot.chat.history):
            if key[0] == guild and key[2] == user:
                del bot.chat.history[key]
        await asyncio.to_thread(bot.chat.preferences.clear, guild, user)
        text = "이 서버의 내 대화 기억과 취향을 지웠어요."
    else:
        rows = await asyncio.to_thread(bot.chat.preferences.read, guild, user)
        text = "\n".join(rows) or "아직 기억한 취향이 없어요."
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.error
async def command_error(interaction, error):
    if isinstance(error, app_commands.CommandOnCooldown):
        text = "잠시 후 다시 불러 주세요."
    elif isinstance(error, app_commands.MissingPermissions):
        text = "서버 관리 권한이 필요해요."
    elif isinstance(error, app_commands.CheckFailure):
        text = "봇 소유자만 사용할 수 있어요."
    else:
        log.error("명령 처리 실패", exc_info=error)
        text = "명령을 처리하지 못했어요. 잠시 후 다시 시도해 주세요."
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(text, ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit(".env에 DISCORD_TOKEN을 입력해 주세요.")
    bot.run(token)
