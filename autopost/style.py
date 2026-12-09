"""これまでの投稿を「文体の手本」として集める。

1. スプレッドシートの「文体の手本」シートに貼られた投稿文
2. Instagramのトークンが設定されていれば、自社アカウントの最近の投稿をAPIで取得し、
   反応の良かった投稿と最近の投稿を手本にする
"""
from __future__ import annotations

import os

from .instagram import Instagram, InstagramError


def collect_style_examples(config: dict, manual: str = "") -> str:
    cfg = config.get("style", {})
    parts: list[str] = []
    if manual.strip():
        parts.append(manual.strip())

    if cfg.get("learn_from_account", True) and os.environ.get("IG_USER_ID") and os.environ.get("IG_ACCESS_TOKEN"):
        try:
            ig = Instagram(os.environ["IG_USER_ID"], os.environ["IG_ACCESS_TOKEN"],
                           os.environ.get("GRAPH_API_VERSION") or "v23.0")
            media = [m for m in ig.recent_media(30) if (m.get("caption") or "").strip()]
        except InstagramError as e:
            print(f"⚠ 過去の投稿を取得できませんでした（手本なしで続行）: {e}")
            media = []
        if media:
            top_n = int(cfg.get("top_examples", 4))
            recent_n = int(cfg.get("recent_examples", 4))
            top = sorted(media, key=lambda m: (m.get("like_count") or 0) + 3 * (m.get("comments_count") or 0),
                         reverse=True)[:top_n]
            recent = [m for m in media if m not in top][:recent_n]
            for label, items in (("反応が良かった投稿", top), ("最近の投稿", recent)):
                for m in items:
                    parts.append(
                        f"【{label}｜{m.get('timestamp', '')[:10]}｜いいね{m.get('like_count', '-')}"
                        f"・コメント{m.get('comments_count', '-')}】\n{m['caption'].strip()}")

    return "\n\n---\n\n".join(parts)
