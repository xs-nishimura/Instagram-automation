"""「おまかせ」で写真を入れ替える・追加するときに、投稿のテーマ・季節・ほかの写真に合う1枚をAIに選ばせる。
AIが使えないときは、これまでどおりタグの近さで選ぶ。"""
from __future__ import annotations

import json

import anthropic

from . import slide_editor

SHORTLIST = 80

SYSTEM = """あなたはタイルメーカーのInstagram投稿の写真を選ぶ編集者です。
投稿のテーマ・企画メモ・季節・すでに入っている写真を読み、候補の中からこの投稿に一番合う写真を1枚だけ選んでください。
- 企画メモやテーマの内容（例：温泉・浴室）に写真の中身が合っていることを最優先にする。
- 投稿日の季節に合わない写真は選ばない（冬にプール・リゾート・夏の青空の水辺、夏に温泉の温かみ など）。
- すでに入っている写真と、ほぼ同じ写真・同じ場所の写真は避ける。
- 入れ替える写真があるときは、その写真の役割（表紙・寄り・空間 など）も参考にする。
- 候補の素材IDだけから選ぶ。"""

SCHEMA = {
    "type": "object",
    "properties": {"asset_id": {"type": "string"}, "reason": {"type": "string"}},
    "required": ["asset_id", "reason"],
    "additionalProperties": False,
}


def _season(d) -> str:
    if d is None:
        return "不明"
    return {12: "冬", 1: "冬", 2: "冬", 3: "春", 4: "春", 5: "春", 6: "夏", 7: "夏", 8: "夏"}.get(d.month, "秋")


def _line(a: dict) -> str:
    return f"- {a['素材ID']}｜{a.get('説明', '')}｜{a.get('タグ', '')}"


def make_chooser(post, cfg: dict, candidates: list[dict], liked: dict[str, int] | None):
    """slide_editor.apply_edits / apply_adds に渡す chooser を作る。"""
    def choose(old, post_assets, exclude):
        ranked = slide_editor.rank_similar(old, post_assets, candidates, exclude, liked)
        if not ranked:
            return None
        shortlist = ranked[:SHORTLIST]
        by_id = {c["素材ID"]: c for c in shortlist}
        when = post.scheduled_at
        brief = f"""# 投稿日
{f"{when:%Y-%m-%d}" if when else "未定"}（季節：{_season(when)}）

# 表紙の文字・テーマ
{post.cover_title}

# 企画メモ
{(post.memo or "（なし）")[:2000]}

# すでに入っている写真
{chr(10).join(_line(a) for a in post_assets) or "（なし）"}

# 入れ替える写真
{_line(old) if old else "（なし：最後に1枚追加する）"}

# 候補（素材ID｜説明｜タグ）
{chr(10).join(_line(c) for c in shortlist)}"""
        try:
            ai = cfg.get("ai", {})
            response = anthropic.Anthropic().beta.messages.create(
                model=ai.get("model", "claude-opus-5-5"), max_tokens=4000, system=SYSTEM,
                messages=[{"role": "user", "content": brief}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
            if response.stop_reason not in ("refusal", "max_tokens"):
                data = json.loads(next(b.text for b in response.content if b.type == "text"))
                pick = by_id.get(data["asset_id"].strip())
                if pick:
                    print(f"  おまかせ：{pick['素材ID']}（{data['reason'][:60]}）")
                    return pick
        except Exception as e:  # noqa: BLE001  AIが使えなくても、タグの近さで選べばよい
            print(f"  おまかせ：AIで選べなかったため、タグの近さで選びます - {e}")
        return ranked[0]
    return choose
