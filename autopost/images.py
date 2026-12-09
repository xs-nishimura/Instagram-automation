"""画像をInstagram向けのJPEG（同じ縦横比・幅1080px）に変換する。

カルーセルは全枚が1枚目と同じ比率で表示されるため、全画像を同じ比率に中央トリミングします。
iPhoneのHEIC形式にも対応しています。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # HEICに対応しないだけで、他の形式は使える
    pass


def _ratio(text: str) -> float:
    w, h = text.split(":")
    return float(w) / float(h)


def convert_images(sources: list[Path], out_dir: Path, aspect_ratio: str = "4:5", width: int = 1080) -> list[Path]:
    ratio = _ratio(aspect_ratio)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for i, src in enumerate(sources, start=1):
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode != "RGB":
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                im = bg
            height = round(width / ratio)
            im = ImageOps.fit(im, (width, height), method=Image.Resampling.LANCZOS)
            dst = out_dir / f"{i:02d}.jpg"
            im.save(dst, "JPEG", quality=90, optimize=True)
            outputs.append(dst)
    return outputs
