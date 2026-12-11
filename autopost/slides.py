"""カルーセル用のスライド画像を作る。

- 表紙：選んだ写真＋タイトル文字
- 最後：「続きはWebサイトで」の案内
- プレビュー：全スライドを横に並べた確認用の1枚（スプレッドシートに表示）
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import images as _images  # noqa: F401  iPhoneのHEIC形式を開けるようにする

W, H = 1080, 1350

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Bold.otf",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:
                # Noto CJK の .ttc は 0番目がJP
                return ImageFont.truetype(path, size, index=0)
            except OSError:
                continue
    raise RuntimeError("日本語フォントが見つかりません（fonts-noto-cjk をインストールしてください）")


def _hex(color: str) -> tuple[int, int, int]:
    c = color.strip().lstrip("#")
    if len(c) != 6:
        c = "1F3864"
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    """日本語向けの折り返し。「／」や改行は明示的な改行として扱う。"""
    lines = []
    for para in text.replace("／", "\n").replace("/", "\n").split("\n"):
        para = para.strip()
        line = ""
        for ch in para:
            if draw.textlength(line + ch, font=font) <= max_width:
                line += ch
            else:
                # 行頭に句読点が来ないようにする
                if ch in "、。！？」）ー・" and line:
                    line += ch
                    continue
                lines.append(line)
                line = ch
        if line:
            lines.append(line)
    return lines


def _fit_text(draw, text: str, max_width: int, max_lines: int, start: int, minimum: int):
    paragraphs = [t for t in text.replace("／", "\n").replace("/", "\n").split("\n") if t.strip()]
    # 「／」で区切ってあるときは、区切りごとに1行に収まる大きさを優先する
    target = len(paragraphs) if 1 < len(paragraphs) <= max_lines else max_lines
    for goal in (target, max_lines):
        size = start
        while size >= minimum:
            font = _font(size)
            lines = _wrap(draw, text, font, max_width)
            if len(lines) <= goal:
                return font, lines
            size -= 4
    font = _font(minimum)
    return font, _wrap(draw, text, font, max_width)[:max_lines]


def fit_photo(path: Path) -> Image.Image:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        return ImageOps.fit(im, (W, H), method=Image.Resampling.LANCZOS)


def cover(photo: Path, title: str, brand: str, color: str) -> Image.Image:
    base = fit_photo(photo).convert("RGBA")
    r, g, b = _hex(color)
    # 下から上へ濃くなる帯（文字を読みやすくする）
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    top = int(H * 0.38)
    for y in range(top, H):
        a = int(225 * ((y - top) / (H - top)) ** 0.8)
        od.line([(0, y), (W, y)], fill=(r // 2, g // 2, b // 2, a))
    im = Image.alpha_composite(base, overlay)
    d = ImageDraw.Draw(im)

    margin = 80
    font, lines = _fit_text(d, title, W - margin * 2, 3, 96, 60)
    line_h = int(font.size * 1.32)
    y = H - 120 - line_h * len(lines)
    for line in lines:
        d.text((margin, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_h
    return im.convert("RGB")


def cta(brand: str, website_url: str, color: str) -> Image.Image:
    rgb = _hex(color)
    im = Image.new("RGB", (W, H), rgb)
    d = ImageDraw.Draw(im)
    white = (255, 255, 255)
    margin = 90

    head = _font(92)
    y = 420
    for line in ["続きは", "Webサイトで"]:
        d.text((margin, y), line, font=head, fill=white)
        y += 124

    body = _font(42)
    y += 50
    for line in ["プロフィールのリンクから", "ご覧いただけます"]:
        d.text((margin, y), line, font=body, fill=white)
        y += 62

    domain = urlparse(website_url).netloc or website_url
    if domain:
        y += 60
        f = _font(38)
        tw = d.textlength(domain, font=f)
        d.rounded_rectangle([margin, y, margin + tw + 64, y + 84], radius=42, fill=white)
        d.text((margin + 32, y + 18), domain, font=f, fill=rgb)

    if brand:
        d.text((margin, H - 140), brand, font=_font(34), fill=white)
    return im


def preview_strip(slides: list[Path], out: Path, thumb_w: int = 240) -> Path:
    """確認用：全スライドを横一列に並べた画像。"""
    thumb_h = int(thumb_w * H / W)
    gap = 10
    strip = Image.new("RGB", (len(slides) * (thumb_w + gap) + gap, thumb_h + gap * 2), (255, 255, 255))
    d = ImageDraw.Draw(strip)
    try:
        num_font = _font(26)
    except RuntimeError:
        num_font = None
    for i, p in enumerate(slides):
        x = gap + i * (thumb_w + gap)
        with Image.open(p) as im:
            strip.paste(im.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS), (x, gap))
        # スライド番号（「外す写真（番号）」で指定するときの番号）
        d.ellipse([x + 8, gap + 8, x + 50, gap + 50], fill=(255, 255, 255), outline=(40, 40, 40), width=2)
        if num_font:
            label = str(i + 1)
            d.text((x + 29 - d.textlength(label, font=num_font) / 2, gap + 12), label, font=num_font, fill=(20, 20, 20))
    strip.save(out, "JPEG", quality=85, optimize=True)
    return out


def build_slides(sources: list[Path], out_dir: Path, *, cover_title: str, brand: str, website_url: str,
                 color: str, add_cta: bool) -> list[Path]:
    """表紙（任意）→ 写真 → Webサイト案内（任意）の順に 01.jpg, 02.jpg … を書き出す。最大10枚。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    images: list[Image.Image] = []
    photos = list(sources)
    room = 10 - (1 if cover_title else 0) - (1 if add_cta else 0)
    if cover_title and photos:
        images.append(cover(photos[0], cover_title, brand, color))
        photos = photos[1:]  # 表紙に使った写真は2枚目以降には入れない
    images += [fit_photo(p) for p in photos[:room]]
    if add_cta:
        images.append(cta(brand, website_url, color))
    paths = []
    for i, im in enumerate(images[:10], start=1):
        p = out_dir / f"{i:02d}.jpg"
        im.save(p, "JPEG", quality=90, optimize=True)
        paths.append(p)
    preview_strip(paths, out_dir / "preview.jpg")
    return paths
