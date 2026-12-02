"""Makes a 1280x720 thumbnail from a frame of the video plus bold text."""
import textwrap

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from .util import run

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
]


def _font(size):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make(video, at_seconds, text, out):
    frame = out.with_suffix(".frame.png")
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at_seconds:.2f}", "-i", str(video),
         "-frames:v", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
         str(frame)])
    img = Image.open(frame).convert("RGB")
    img = ImageEnhance.Contrast(img).enhance(1.25)
    img = ImageEnhance.Color(img).enhance(1.3)
    # darken the left side so text pops
    shade = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(shade)
    for x in range(img.width):
        d.line([(x, 0), (x, img.height)], fill=int(170 * max(0, 1 - x / (img.width * 0.75))))
    img = Image.composite(Image.new("RGB", img.size, (0, 0, 0)), img, shade)

    draw = ImageDraw.Draw(img)
    words = text.upper().strip()
    lines = textwrap.wrap(words, width=12)[:3] or [words]
    size = 150 if len(lines) <= 2 else 120
    font = _font(size)
    # shrink until the widest line fits inside the image
    while size > 50 and max(draw.textlength(ln, font=font) for ln in lines) > img.width - 140:
        size -= 6
        font = _font(size)
    y = (img.height - len(lines) * (size + 10)) // 2
    for i, line in enumerate(lines):
        fill = (255, 229, 0) if i == len(lines) - 1 else (255, 255, 255)
        draw.text((60, y), line, font=font, fill=fill, stroke_width=10, stroke_fill=(0, 0, 0))
        y += size + 10
    img.save(out, "JPEG", quality=90)
    frame.unlink(missing_ok=True)
    return out
