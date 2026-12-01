"""Render the portrait and dialogue together as a Discord attachment."""
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
FONT_PATHS = (
    ROOT / "NanumGothic.ttf",
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
)
WIDTH = 720
MIN_HEIGHT = 220
TEXT_X = 236
TEXT_WIDTH = WIDTH - TEXT_X - 24


def wrap_text(text, draw, font):
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for char in paragraph:
            if line and draw.textlength(line + char, font=font) > TEXT_WIDTH:
                lines.append(line.rstrip())
                line = ""
            line += char
        lines.append(line.rstrip())
    return "\n".join(lines)


def render_card(path, text):
    font_path = next((candidate for candidate in FONT_PATHS if candidate.is_file()), None)
    if font_path is None:
        raise OSError("한국어 카드 글꼴이 없습니다.")
    font = ImageFont.truetype(str(font_path), 26, index=1 if font_path.suffix == ".ttc" else 0)
    background = (28, 28, 32)
    canvas = Image.new("RGB", (WIDTH, MIN_HEIGHT), background)
    draw = ImageDraw.Draw(canvas)
    wrapped = wrap_text(text, draw, font)
    _, top, _, bottom = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=8)
    text_height = bottom - top
    height = max(MIN_HEIGHT, text_height + 48)
    if height != MIN_HEIGHT:
        canvas = Image.new("RGB", (WIDTH, height), background)
        draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, 6, height - 1), fill=(106, 220, 239))
    with Image.open(path) as source:
        portrait = source.convert("RGBA")
    portrait.thumbnail((210, 210), Image.Resampling.LANCZOS)
    canvas.paste(portrait, (10 + (210 - portrait.width) // 2, height - portrait.height), portrait)
    draw.multiline_text((TEXT_X, (height - text_height) // 2 - top), wrapped,
                        font=font, spacing=8, fill=(240, 240, 244))
    output = BytesIO()
    canvas.save(output, format="PNG")
    output.seek(0)
    return output
