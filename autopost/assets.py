"""投稿の素材（写真）を集めて、AIで中身を判別し、「素材」シートに一覧にする。

素材の出どころ:
  - 自社のWebサイト（ページを巡回して写真を集める）
  - 自社Instagramの過去の投稿
  - 共有ドライブの素材フォルダ（任意）
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import anthropic
import requests
from PIL import Image, ImageOps

from .gsheet import TAB_ASSETS, TAB_PAGES, folder_id_from_url
ASSET_COLUMNS = ["素材ID", "出典", "元の場所", "掲載ページ", "説明", "タグ", "品質", "使用可", "使用回数", "最終使用日", "登録日"]
PAGE_COLUMNS = ["URL", "ページ名", "内容の抜粋", "取得日"]
UA = {"User-Agent": "Mozilla/5.0 (compatible; instagram-autopost/1.0; own-site asset collector)"}
MIN_SIDE = 600
SKIP_EXT = (".svg", ".gif", ".ico", ".pdf", ".zip", ".mp4", ".mov")


def asset_id(source: str, location: str) -> str:
    prefix = {"Webサイト": "W", "Instagram": "I", "ドライブ": "D"}.get(source, "X")
    return f"{prefix}-{hashlib.sha1(location.encode('utf-8')).hexdigest()[:10]}"


# ---------------------------------------------------------------- Webサイト巡回
class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.images, self.title, self.text = [], [], "", []
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "nav", "footer", "header"):
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in ("img", "source"):
            srcset = a.get("srcset") or a.get("data-srcset")
            if srcset:
                # 一番大きい候補を使う
                cands = [c.strip().split(" ") for c in srcset.split(",") if c.strip()]
                def width(c):
                    m = re.match(r"(\d+)", c[1]) if len(c) > 1 else None
                    return int(m.group(1)) if m else 0
                self.images.append(max(cands, key=width)[0])
            for key in ("data-src", "data-lazy-src", "src"):
                if a.get(key) and not a[key].startswith("data:"):
                    self.images.append(a[key])
                    break
        if tag == "meta" and a.get("property") in ("og:image", "og:image:url") and a.get("content"):
            self.images.append(a["content"])
        style = a.get("style", "")
        for m in re.finditer(r"url\(['\"]?([^'\")]+)", style):
            self.images.append(m.group(1))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "nav", "footer", "header") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()
        elif not self._skip and data.strip():
            self.text.append(data.strip())


def crawl_website(start_url: str, max_pages: int = 60) -> tuple[list[dict], list[dict]]:
    """自社サイトを巡回し、ページ一覧と画像URL一覧を返す（robots.txtに従う）。"""
    host = urlparse(start_url).netloc
    robots = RobotFileParser()
    try:
        r = requests.get(f"{urlparse(start_url).scheme}://{host}/robots.txt", headers=UA, timeout=20)
        robots.parse(r.text.splitlines() if r.status_code == 200 else [])
    except requests.RequestException:
        robots.parse([])

    queue, seen, pages, images = [start_url], set(), [], {}
    while queue and len(pages) < max_pages:
        url = urldefrag(queue.pop(0))[0]
        if url in seen or urlparse(url).netloc != host or not robots.can_fetch(UA["User-Agent"], url):
            continue
        seen.add(url)
        try:
            r = requests.get(url, headers=UA, timeout=30)
        except requests.RequestException:
            continue
        if r.status_code != 200 or "text/html" not in r.headers.get("Content-Type", ""):
            continue
        r.encoding = r.apparent_encoding or r.encoding
        p = _PageParser()
        try:
            p.feed(r.text)
        except Exception:  # noqa: BLE001  壊れたHTMLでも続ける
            pass
        text = re.sub(r"\s+", " ", " ".join(p.text))
        pages.append({"url": url, "title": p.title[:80], "excerpt": text[:300]})
        for src in p.images:
            img = urljoin(url, src.strip())
            if urlparse(img).scheme in ("http", "https") and not urlparse(img).path.lower().endswith(SKIP_EXT):
                images.setdefault(img, url)
        for href in p.links:
            nxt = urldefrag(urljoin(url, href))[0]
            if urlparse(nxt).netloc == host and nxt not in seen and not urlparse(nxt).path.lower().endswith(
                    SKIP_EXT + (".jpg", ".jpeg", ".png", ".webp")):
                queue.append(nxt)
    return pages, [{"url": u, "page": pg} for u, pg in images.items()]


# ---------------------------------------------------------------- 画像の取得
def download_bytes(url: str) -> bytes:
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    return r.content


def fetch_asset(row: dict, google, ig, dest: Path) -> Path:
    """素材1件を手元にダウンロードする。"""
    source, loc = row["出典"], row["元の場所"]
    if source == "Webサイト":
        dest.write_bytes(download_bytes(loc))
    elif source == "Instagram":
        url = ig.media_url(loc)
        dest.write_bytes(download_bytes(url))
    elif source == "ドライブ":
        google.download(loc, dest)
    else:
        raise ValueError(f"不明な出典: {source}")
    return dest


def _thumb_b64(data: bytes) -> str | None:
    """AIに見せる縮小版（小さすぎる画像は素材にしないので None）。"""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            if min(im.size) < MIN_SIDE:
                return None
            im = im.convert("RGB")
            im.thumbnail((768, 768))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=80)
            return base64.standard_b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001  画像として開けないものは除外
        return None


# ---------------------------------------------------------------- AIで判別
TAG_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "index": {"type": "integer"},
            "usable": {"type": "boolean"},
            "description": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "quality": {"type": "integer"},
        },
        "required": ["index", "usable", "description", "tags", "quality"],
        "additionalProperties": False}}},
    "required": ["items"],
    "additionalProperties": False,
}

TAG_PROMPT = """あなたは企業のInstagram運用担当です。添付の画像それぞれについて、自社のInstagram投稿（写真のカルーセル）の素材として使えるかを判定してください。

usable を false にするもの:
- ロゴ、アイコン、ボタン、バナー、地図、図表、文字が大半を占める画像
- ぼやけている・暗すぎる・小さく切り取られている画像
- 個人の顔が大きく写っていて、本人の了承が確認できないもの

description には、何が写っているかを日本語で1文（40字程度）で書いてください（例：「白い大判タイルを貼った明るい玄関ホールの施工事例」）。
tags は内容を表す語を3〜6個（例：玄関、施工事例、大判タイル、白、明るい）。
quality は Instagram の写真としての見栄えを1〜5で（5が最高）。
index は添付した順番（0始まり）です。"""


def tag_images(items: list[dict], config: dict) -> list[dict]:
    """items: [{"b64": ...}, ...] を最大6枚ずつAIで判別する。"""
    client = anthropic.Anthropic()
    ai = config.get("ai", {})
    results: list[dict] = []
    for start in range(0, len(items), 6):
        batch = items[start:start + 6]
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": it["b64"]}}
                   for it in batch]
        brand = config.get("brand", {})
        content.append({"type": "text", "text": f"{TAG_PROMPT}\n\n会社：{brand.get('name', '')}\n事業：{brand.get('description', '')}"})
        response = client.beta.messages.create(
            model=ai.get("model", "claude-opus-5-5"), max_tokens=8000,
            messages=[{"role": "user", "content": content}],
            thinking={"type": "adaptive"},
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": TAG_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            results += [{"usable": False, "description": "判定できませんでした", "tags": [], "quality": 0}] * len(batch)
            continue
        data = json.loads(next(b.text for b in response.content if b.type == "text"))
        by_index = {d["index"]: d for d in data["items"]}
        for i in range(len(batch)):
            results.append(by_index.get(i, {"usable": False, "description": "判定できませんでした", "tags": [], "quality": 0}))
    return results


# ---------------------------------------------------------------- 「素材」シート
def load_assets(google) -> list[dict]:
    rows = google.read(f"'{TAB_ASSETS}'!A2:K")
    out = []
    for r in rows:
        if r and r[0].strip():
            out.append({k: (r[i] if i < len(r) else "") for i, k in enumerate(ASSET_COLUMNS)})
    return out


def refresh(google, ig, config: dict, limit_new: int = 60, skip_permalinks: set[str] | None = None) -> dict:
    """新しい素材だけを集めて判別し、「素材」「Webサイト」シートに追記する。"""
    known = {a["素材ID"] for a in load_assets(google)}
    candidates: list[dict] = []  # {source, location, page}
    summary = {"pages": 0, "found": 0, "added": 0}

    site = config.get("brand", {}).get("website_url", "")
    if site:
        pages, images = crawl_website(site, int(config.get("assets", {}).get("max_pages", 60)))
        summary["pages"] = len(pages)
        today = datetime.now().strftime("%Y/%m/%d")
        google.clear(f"'{TAB_PAGES}'!A2:D")
        if pages:
            google.write(f"'{TAB_PAGES}'!A2", [[p["url"], p["title"], p["excerpt"], today] for p in pages], raw=True)
        candidates += [{"source": "Webサイト", "location": i["url"], "page": i["page"]} for i in images]

    if ig is not None:
        try:
            for m in ig.media_list(int(config.get("assets", {}).get("instagram_posts", 60))):
                if m.get("permalink") in (skip_permalinks or set()):
                    continue  # このツールが作った投稿（文字入りの表紙など）は素材にしない
                for child_id in ig.image_ids_of(m):
                    candidates.append({"source": "Instagram", "location": child_id, "page": m.get("permalink", "")})
        except Exception as e:  # noqa: BLE001
            print(f"⚠ Instagramの過去投稿を読めませんでした: {e}")

    folder = folder_id_from_url(config.get("assets", {}).get("drive_folder", ""))
    if folder:
        try:
            for f in google.list_images_recursive(folder):
                candidates.append({"source": "ドライブ", "location": f["id"], "page": f.get("name", "")})
        except Exception as e:  # noqa: BLE001
            print(f"⚠ 素材フォルダを読めませんでした: {e}")

    new = []
    for c in candidates:
        aid = asset_id(c["source"], c["location"])
        if aid in known:
            continue
        known.add(aid)
        new.append({**c, "id": aid})
    summary["found"] = len(new)

    prepared = []
    tmp = Path(".work/assets")
    tmp.mkdir(parents=True, exist_ok=True)
    for c in new:
        if len(prepared) >= limit_new:
            break
        try:
            row = {"出典": c["source"], "元の場所": c["location"]}
            data = fetch_asset(row, google, ig, tmp / c["id"]).read_bytes()
        except Exception:  # noqa: BLE001
            continue
        b64 = _thumb_b64(data)
        if b64:
            prepared.append({**c, "b64": b64})

    if not prepared:
        return summary
    tags = tag_images(prepared, config)
    today = datetime.now().strftime("%Y/%m/%d")
    rows = []
    for c, t in zip(prepared, tags):
        rows.append([c["id"], c["source"], c["location"], c["page"], t.get("description", ""),
                     " ".join(t.get("tags", [])), t.get("quality", 0), bool(t.get("usable")), 0, "", today])
    google.append(TAB_ASSETS, rows)
    summary["added"] = len(rows)
    return summary


def mark_used(google, asset_ids: list[str], date: str) -> None:
    rows = google.read(f"'{TAB_ASSETS}'!A2:J")
    for i, r in enumerate(rows, start=2):
        if r and r[0] in asset_ids:
            count = int(float(r[8])) if len(r) > 8 and r[8].strip() else 0
            google.write(f"'{TAB_ASSETS}'!I{i}:J{i}", [[count + 1, date]], raw=True)
