"""「投稿予約」シートの行を読み書きする。

1行＝1投稿。AI（plan）が投稿日時・表紙の文字・企画メモ・素材IDを書き、
prepare がスライド画像とキャプションを作ります。人は内容を確認して「承認」にチェックするだけです。
自分で用意した写真を使いたいときは「画像フォルダ（任意）」にドライブのフォルダURLを入れます。
"""
from __future__ import annotations

import json
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .gsheet import COL, POST_COLUMNS, TAB_POSTS, folder_id_from_url

ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT / "public"
WORK_DIR = ROOT / ".work"

DATE_FORMATS = ["%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%Y/%m/%d %H時%M分", "%Y年%m月%d日 %H:%M", "%m/%d/%Y %H:%M:%S"]

# ステータス（F列）
ST_WAIT_IMAGES = "画像待ち"
ST_NEED_APPROVAL = "承認待ち"
ST_APPROVED = "承認済み・投稿待ち"
ST_POSTED = "投稿済み"
ST_ERROR = "エラー"
ST_EXPIRED = "期限切れ"
ST_STOPPED = "停止中"
ST_SCHEDULED = "予約中"
ST_SKIP = "お休み"


def parse_datetime(text: str, tz: ZoneInfo) -> datetime | None:
    text = (text or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    return None


@dataclass
class Post:
    row: int                    # シート上の行番号（1始まり、見出しは1行目）
    values: dict = field(default_factory=dict)
    scheduled_at: datetime | None = None

    def get(self, col: str) -> str:
        return (self.values.get(col) or "").strip()

    @property
    def id(self) -> str:
        return self.get("管理ID")

    @property
    def folder_id(self) -> str | None:
        return folder_id_from_url(self.get("画像フォルダ（任意）"))

    @property
    def memo(self) -> str:
        return self.get("企画メモ")

    @property
    def cover_title(self) -> str:
        return self.get("表紙の文字")

    @property
    def asset_ids(self) -> list[str]:
        return [a for a in self.get("素材ID").replace("、", ",").replace(" ", ",").split(",") if a.strip()]

    @property
    def remove_numbers(self) -> list[int]:
        """「外す写真（番号）」に書かれたスライド番号（例：「3, 5」→ [3, 5]）。"""
        text = unicodedata.normalize("NFKC", self.get("外す写真（番号）"))
        return sorted({int(n) for n in re.findall(r"\d+", text) if int(n) > 0})

    @property
    def is_skip(self) -> bool:
        return self.memo.startswith("休み") or self.memo.startswith("お休み")

    @property
    def caption(self) -> str | None:
        return self.get("キャプション") or None

    @property
    def approved(self) -> bool:
        return self.get("承認").upper() in ("TRUE", "はい", "✓", "済")

    @property
    def status(self) -> str:
        return self.get("ステータス")

    @property
    def is_posted(self) -> bool:
        return self.status == ST_POSTED or bool(self.get("投稿URL"))

    @property
    def attempts(self) -> int:
        note = self.get("エラー・備考")
        if note.startswith("[失敗") and "回]" in note:
            try:
                return int(note[3:note.index("回]")])
            except ValueError:
                return 0
        return 0

    @property
    def public_dir(self) -> Path:
        return PUBLIC_DIR / self.id

    def prepared_images(self) -> list[Path]:
        """Instagramに出すスライド（01.jpg, 02.jpg …）。確認用の preview.jpg は含めない。"""
        return sorted(self.public_dir.glob("[0-9][0-9].jpg")) if self.public_dir.exists() else []


class PostSheet:
    def __init__(self, google, tz_name: str):
        self.g = google
        self.tz = ZoneInfo(tz_name)

    def load(self) -> list[Post]:
        last = COL[POST_COLUMNS[-1]]
        rows = self.g.read(f"'{TAB_POSTS}'!A2:{last}")
        posts = []
        for i, r in enumerate(rows, start=2):
            values = {name: (r[j] if j < len(r) else "") for j, name in enumerate(POST_COLUMNS)}
            # 承認列はチェックボックスなので空行にも FALSE が入っている。それ以外が空なら空行
            if not any(v.strip() for k, v in values.items() if k != "承認"):
                continue
            p = Post(i, values, parse_datetime(values["投稿日時"], self.tz))
            posts.append(p)
        return posts

    def _row_of(self, post: Post) -> int:
        """書き込み直前に管理IDで行を探し直す（チームが行を並べ替えても安全なように）。"""
        if not post.id:
            return post.row
        col = COL["管理ID"]
        ids = self.g.read(f"'{TAB_POSTS}'!{col}2:{col}")
        for i, r in enumerate(ids, start=2):
            if r and r[0].strip() == post.id:
                return i
        raise RuntimeError(f"管理ID {post.id} の行が見つかりません（行が削除された可能性）")

    def update(self, post: Post, **cells) -> None:
        row = self._row_of(post)
        for name, value in cells.items():
            if name not in COL:  # シートにない列（古いシート）は書かない
                continue
            self.g.write(f"'{TAB_POSTS}'!{COL[name]}{row}", [[value]], raw=True)
            post.values[name] = value if isinstance(value, str) else str(value).upper()

    def ensure_id(self, post: Post) -> None:
        if post.id or post.scheduled_at is None:
            return
        new_id = f"{post.scheduled_at:%Y%m%d-%H%M}-{secrets.token_hex(2)}"
        self.g.write(f"'{TAB_POSTS}'!{COL['管理ID']}{post.row}", [[new_id]], raw=True)
        post.values["管理ID"] = new_id


def build_post_images(google, post: Post, config: dict, assets_by_id: dict, ig_factory) -> list[Path]:
    """素材（または画像フォルダ）から写真を集め、表紙・Webサイト案内を付けたスライドを public/<管理ID>/ に作る。
    材料と設定が前回と同じなら作り直さない。"""
    from .assets import fetch_asset
    from .slides import build_slides

    brand, design = config["brand"], config.get("design", {})
    if post.folder_id:
        files = google.list_images(post.folder_id)[:10]
        sources = [{"kind": "drive", "id": f["id"], "modified": f.get("modifiedTime", "")} for f in files]
    else:
        missing = [a for a in post.asset_ids if a not in assets_by_id]
        if missing:
            raise LookupError(f"「素材」シートにない素材IDがあります: {', '.join(missing)}")
        sources = [{"kind": "asset", "id": a} for a in post.asset_ids]
    if not sources:
        return []

    signature = {"sources": sources, "cover": post.cover_title, "color": design.get("color", ""),
                 "cta": bool(design.get("cta_slide", True)), "brand": brand.get("name", ""),
                 "url": brand.get("website_url", ""), "v": 4}
    manifest = post.public_dir / "source.json"
    if manifest.exists() and post.prepared_images():
        try:
            if json.loads(manifest.read_text(encoding="utf-8")) == signature:
                return post.prepared_images()
        except ValueError:
            pass

    work = WORK_DIR / post.id
    work.mkdir(parents=True, exist_ok=True)
    local, ig = [], None
    for i, src in enumerate(sources, start=1):
        dest = work / f"{i:02d}_{src['id']}"
        if src["kind"] == "drive":
            google.download(src["id"], dest)
        else:
            row = assets_by_id[src["id"]]
            if row["出典"] == "Instagram" and ig is None:
                ig = ig_factory()
            fetch_asset(row, google, ig, dest)
        local.append(dest)

    out = build_slides(local, post.public_dir, cover_title=post.cover_title, brand=brand.get("name", ""),
                       website_url=brand.get("website_url", ""), color=design.get("color", "#1F3864"),
                       add_cta=bool(design.get("cta_slide", True)))
    manifest.write_text(json.dumps(signature, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def signature_hash(post: Post) -> str:
    """プレビュー画像のURLに付ける短い値（画像を作り直したらシートの表示も更新されるように）。"""
    import hashlib

    manifest = post.public_dir / "source.json"
    data = manifest.read_bytes() if manifest.exists() else b""
    return hashlib.sha1(data).hexdigest()[:8]
