"""Claude で画像を見ながら、Webサイトへの訪問につながるキャプションを作る。"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import anthropic

from .posts import Post

SYSTEM_PROMPT = """あなたは日本の企業アカウントを担当するInstagram運用のプロです。
目的は、投稿を見た人に興味を持ってもらい、その会社のWebサイトに訪問してもらうことです。

キャプションの書き方:
- 1行目は、フィードで「続きを読む」の前に表示される部分です。思わず続きを読みたくなる一文にしてください（全角40字以内目安）。
- 本文は画像の内容に沿って、読み手にとって役立つ情報や気づきを具体的に書いてください。読みやすいように適度に改行し、絵文字は控えめに使います。
- 「詳しくはWebサイトで」と思える理由を本文の中で作り、最後に行動を促す一文（CTA）を入れてください。
- キャプションにURLやドメイン名（www.〜、〜.co.jp など）は書かないでください（Instagramではリンクにならないため）。誘導は「プロフィールのリンクから」と案内してください。
- 事実として確認できないこと（実績の数字、受賞歴、価格など）は書かないでください。メモや会社情報にある内容だけを使います。
- 誇大表現、断定的な効果の約束、他社を貶める表現は使いません。
- キャプション本文にハッシュタグ（#〜）は入れないでください。ハッシュタグを依頼されたときだけ hashtags に分けて返し、それ以外は hashtags を空にしてください。
- 全体で全角600字以内を目安にしてください。"""

SCHEMA = {
    "type": "object",
    "properties": {
        "caption": {"type": "string", "description": "ハッシュタグを含まないキャプション本文"},
        "hashtags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "#から始まるハッシュタグ。投稿内容に関連し、検索されやすいもの",
        },
    },
    "required": ["caption", "hashtags"],
    "additionalProperties": False,
}


def _image_block(path: Path) -> dict:
    data = base64.standard_b64encode(path.read_bytes()).decode("utf-8")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


STYLE_GUIDE = """
# 文体について
次の「これまでの投稿」は、このアカウントが実際に投稿してきた文章です。
- 語り口、言葉づかい、改行のリズム、絵文字や記号の使い方は、これらに寄せてください（過去の投稿にあるハッシュタグやURLは、今回は真似しないでください）。読者が「いつものアカウントの投稿」と感じることを大切にします。
- ただし、そのまま真似するのではなく、ターゲットに届けるために次の点は改善してください。
  - 1行目で、ターゲットが自分ごとと感じる悩み・メリット・意外性を示す
  - 商品やサービスの特徴を、ターゲットにとっての具体的なメリット（使う場面、解決できること）に言い換える
  - 「詳しくはWebサイトで」と思える理由を作り、最後に明確な行動の案内を入れる
- 過去の投稿の文章をそのまま流用したり、過去の投稿にある事実を今回の投稿の内容として書いたりしないでください。"""


URL_RE = re.compile(r"(https?://\S+|www\.[\w.-]+\S*|\b[\w-]+\.(?:co\.jp|jp|com|net)\b/?\S*)")
TAG_RE = re.compile(r"(?<![\w&])[#＃][^\s#＃]+")


def clean_body(text: str, allow_hashtags: bool) -> str:
    """AIが指示に反してURLやハッシュタグを書いた場合の保険として取り除く。"""
    text = URL_RE.sub("", text)
    if not allow_hashtags:
        text = TAG_RE.sub("", text)
    lines = [ln.rstrip() for ln in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def generate_caption(post: Post, prepared_images: list[Path], config: dict, style_examples: str = "") -> str:
    brand = config["brand"]
    traffic = config.get("traffic", {})
    tags_cfg = config.get("hashtags", {})
    fixed_tags = tags_cfg.get("fixed", [])
    max_total = int(tags_cfg.get("max_total", 12))

    if max_total > len(fixed_tags):
        tag_request = (f"ハッシュタグは {max_total - len(fixed_tags)} 個まで提案してください"
                       f"（次の固定タグは別途つけるので不要: {' '.join(fixed_tags) or 'なし'}）。")
    else:
        tag_request = "ハッシュタグは付けません（hashtags は空の配列にしてください）。"

    slides_note = ""
    if post.cover_title:
        slides_note += ("\n# 表紙（1枚目）に入っている文字\n" + post.cover_title.replace("／", " ")
                        + "\n表紙の文字とキャプションの1行目は、同じことを繰り返さず補い合うようにしてください。\n")
    if config.get("design", {}).get("cta_slide", True):
        slides_note += "最後の1枚は「続きはWebサイトで」の案内画像です。\n"

    brief = f"""# 会社情報
- 名前: {brand['name']}
- Webサイト: {brand['website_url']}
- 事業内容: {brand['description'].strip()}
- ターゲット: {brand.get('target_audience', '')}
- 文体: {brand.get('tone', '')}
- 誘導方法: {traffic.get('cta_style', 'プロフィールのリンクからWebサイトへ誘導する')}

# この投稿の企画メモ（空なら画像から内容を判断してください）
{post.memo or '（メモなし）'}
{slides_note}

# 依頼
添付の画像{len(prepared_images)}枚（{'カルーセル投稿、この順番で表示' if len(prepared_images) > 1 else '1枚投稿'}）に合わせたキャプションを作ってください。
{tag_request}"""

    if style_examples:
        brief += f"{STYLE_GUIDE}\n\n# これまでの投稿\n{style_examples}"

    content = [_image_block(p) for p in prepared_images]
    content.append({"type": "text", "text": brief})

    client = anthropic.Anthropic()
    ai = config.get("ai", {})
    response = client.beta.messages.create(
        model=ai.get("model", "claude-opus-5-5"),
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": content}],
        thinking={"type": "adaptive"},
        output_config={"effort": ai.get("effort", "medium"), "format": {"type": "json_schema", "schema": SCHEMA}},
        # 安全フィルタで断られた場合に、自動で別モデルが引き継ぐ設定
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise RuntimeError(f"キャプション生成が断られました: {post.id}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError(f"キャプション生成が途中で切れました: {post.id}")

    text = next(b.text for b in response.content if b.type == "text")
    data = json.loads(text)

    tags = []
    if max_total > 0:
        for t in list(fixed_tags) + data["hashtags"]:
            t = t.strip().replace(" ", "")
            if not t:
                continue
            if not t.startswith("#"):
                t = "#" + t
            if t not in tags:
                tags.append(t)
        tags = tags[:max_total]

    body = clean_body(data["caption"], allow_hashtags=max_total > 0)
    parts = [body]
    if traffic.get("include_url_in_caption"):
        parts.append(f"▼Webサイト\n{brand['website_url']}")
    if tags:
        parts.append(" ".join(tags))
    caption = "\n\n".join(parts)
    return caption[:2200]  # Instagramの上限
