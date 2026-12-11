"""写真の好みを覚える。

人が「写真の入れ替え」タブやWebアプリで写真を外したり選んだりするたびに、
「写真の好み（学習）」タブに記録し、次の企画や「おまかせで入れ替え」に反映する。
  - 2回以上外された写真（選ばれた回数を差し引いて）は、自動では使わない
  - 外された写真・選ばれた写真の傾向を、AIが企画するときに伝える
"""
from __future__ import annotations

from datetime import datetime

from .gsheet import TAB_FEEDBACK

COLUMNS = ["日時", "管理ID", "投稿のテーマ（表紙の文字）", "素材ID", "写真の説明", "タグ", "評価"]
REMOVED = "外した"
PICKED = "選ばれた"
COVER = "表紙にした"
WEIGHT = {REMOVED: -1, PICKED: 1, COVER: 1}
EXCLUDE_AT = -2


def record(google, post, before: list[str], after: list[str], picked: set[str], assets_by_id: dict, when: datetime) -> None:
    rows = []

    def add(aid: str, label: str) -> None:
        a = assets_by_id.get(aid, {})
        rows.append([f"{when:%Y/%m/%d %H:%M}", post.id, post.cover_title.replace("／", " "), aid,
                     a.get("説明", ""), a.get("タグ", ""), label])

    for aid in before:
        if aid not in after:
            add(aid, REMOVED)
    for aid in after:
        if aid not in before and aid in picked:
            add(aid, PICKED)
    if after and before and after[0] != before[0] and after[0] in before:
        add(after[0], COVER)
    if not rows:
        return
    try:
        if not google.read(f"'{TAB_FEEDBACK}'!A1:G1"):
            google.write(f"'{TAB_FEEDBACK}'!A1:G1", [COLUMNS])
        google.append(TAB_FEEDBACK, rows)
    except Exception as e:  # noqa: BLE001  記録に失敗しても投稿の準備は止めない
        print(f"△ 写真の好みを記録できませんでした - {e}")


def load(google) -> list[dict]:
    try:
        rows = google.read(f"'{TAB_FEEDBACK}'!A2:G")
    except Exception:  # noqa: BLE001  タブがまだ無いとき
        return []
    out = []
    for r in rows:
        r = list(r) + [""] * (7 - len(r))
        if r[3].strip() and r[6].strip():
            out.append(dict(zip(COLUMNS, r)))
    return out


def scores(entries: list[dict]) -> dict[str, int]:
    s: dict[str, int] = {}
    for e in entries:
        s[e["素材ID"]] = s.get(e["素材ID"], 0) + WEIGHT.get(e["評価"].strip(), 0)
    return s


def excluded(entries: list[dict]) -> set[str]:
    return {a for a, v in scores(entries).items() if v <= EXCLUDE_AT}


def prompt_section(entries: list[dict], limit: int = 25) -> str:
    """AIに渡す「チームの写真の好み」。"""
    removed = [e for e in entries if e["評価"].strip() == REMOVED][-limit:]
    liked = [e for e in entries if e["評価"].strip() in (PICKED, COVER)][-limit:]
    if not removed and not liked:
        return ""

    def line(e: dict) -> str:
        return f"- {e['写真の説明']}｜{e['タグ']}（投稿：{e['投稿のテーマ（表紙の文字）']}）"

    return f"""
# チームの写真の好み（担当者が実際に直した記録）
担当者が外した写真と、自分で選んだ写真です。ここから「好まれる写真」「避けたい写真」の特徴
（被写体・構図・明るさ・製品写真か施工写真か・テーマとの合い方など）を読み取り、写真選びに反映してください。
外された写真と同じような写真は、テーマに合っていても選ばないでください。
## 外された写真
{chr(10).join(line(e) for e in removed) or "（なし）"}
## 担当者が選んだ写真・表紙にした写真
{chr(10).join(line(e) for e in liked) or "（なし）"}
"""
