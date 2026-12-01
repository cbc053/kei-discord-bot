"""OpenRouter chat and temporary conversation history."""
import asyncio
import json
import logging
import random
from collections import OrderedDict
from time import monotonic

import aiohttp

log = logging.getLogger("aris.chat")


class Conversation:
    def __init__(self, root, api_key, model):
        self.root = root
        self.api_key = api_key
        self.model = model
        self.prompt = (root / "prompt.txt").read_text(encoding="utf-8").strip()
        self.tags = {}
        catalog = root / "bot_expressions.json"
        if catalog.is_file():
            self.tags = json.loads(catalog.read_text(encoding="utf-8-sig"))["expressions"]
        guide = {tag: entry["when"] for tag, entry in self.tags.items()}
        self.prompt += "\n사용 가능한 표정과 용도: " + json.dumps(guide, ensure_ascii=False)
        self.history = OrderedDict()
        self.busy = set()
        self.session = None

    async def start(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

    async def close(self):
        if self.session:
            await self.session.close()

    def image(self, tag):
        for candidate in (tag, "neutral"):
            files = [self.root / path for path in self.tags.get(candidate, {}).get("files", [])]
            available = [path for path in files if path.is_file()]
            if available:
                return random.choice(available)
        return None

    async def respond(self, scope, question, send):
        if not self.api_key or not self.model:
            await send("대화 설정이 필요해요. 운영자에게 알려 주세요.", None)
            return
        if scope in self.busy or len(self.busy) >= 8:
            await send("아직 답변을 준비하고 있어요. 잠시 후 다시 불러 주세요.", None)
            return
        self.busy.add(scope)
        try:
            now = monotonic()
            while self.history:
                first = next(iter(self.history))
                if now - self.history[first][0] < 900:
                    break
                self.history.popitem(last=False)
            recent = self.history.get(scope)
            if recent and now - recent[0] < 8:
                await send("잠시 후 다시 불러 주세요.", None)
                return
            previous = recent[1] if recent else []
            turn = {"role": "user", "content": question[:600]}
            messages = [{"role": "system", "content": self.prompt}, *previous, turn]
            try:
                async with self.session.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": "Bearer " + self.api_key},
                    json={"model": self.model, "messages": messages, "max_tokens": 350},
                ) as response:
                    response.raise_for_status()
                    data = await response.json()
                raw = data["choices"][0]["message"]["content"].strip()
                if raw.startswith("```") and raw.endswith("```"):
                    raw = raw.partition("\n")[2][:-3].strip()
                payload = json.loads(raw)
                reply = payload["text"]
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError("empty reply")
                reply = reply.strip()[:500]
                tag = payload.get("expression")
                path = self.image(tag if isinstance(tag, str) else "neutral")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                log.warning("OpenRouter request failed (%s, status=%s)", type(exc).__name__, getattr(exc, "status", None))
                await send("지금은 답변을 가져오기 어려워요. 잠시 후 다시 불러 주세요.", None)
                return
            await send(reply, path)
            self.history[scope] = (monotonic(), [*previous, turn, {"role": "assistant", "content": reply}][-6:])
            self.history.move_to_end(scope)
            if len(self.history) > 256:
                self.history.popitem(last=False)
        finally:
            self.busy.discard(scope)
