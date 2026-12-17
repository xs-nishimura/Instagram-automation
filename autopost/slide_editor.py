"""「写真の入れ替え」タブ：スライドの写真を、画像を見ながら外す・入れ替える・並べ替える。

1行＝スライド1枚。人がするのは次のどれかだけです。
  - 「外す」にチェック                → その写真を外す
  - 「おまかせで入れ替え」にチェック  → 投稿のテーマ・季節・ほかの写真に合う別の写真をAIが選んで入れ替える
  - 「この写真に入れ替え」で写真を選ぶ → 右側の「入れ替え候補」の写真に入れ替える
  - 「順番」の数字を書き換える        → 並べ替える（1にした写真が表紙になります）
次の自動実行（1時間ごと）でスライドとキャプションを作り直し、このタブも新しい内容に書き換わります。
"""
from __future__ import annotations

import os
import re
import unicodedata

from .gsheet import TAB_ADDS, TAB_SLIDES

HEADER = ["投稿日時", "表紙の文字", "順番", "スライド", "写真の内容", "外す", "おまかせで入れ替え",
          "この写真に入れ替え", "管理ID", "素材ID", "", "入れ替え候補の写真", "候補の名前（コピー用）"]
MAX_ROWS = 400
ID_RE = re.compile(r"[（(]\s*([A-Z]-[0-9a-f]{6,})\s*[）)]\s*$")


def _checked(v: str) -> bool:
    return str(v).strip().upper() in ("TRUE", "はい", "✓", "1")


def _num(v: str) -> float | None:
    text = unicodedata.normalize("NFKC", str(v or "")).strip()
    try:
        return float(text)
    except ValueError:
        return None


def read_edits(google) -> dict[str, list[dict]]:
    """タブに入っている指示を 管理ID ごとにまとめて返す（何も変わっていない行も含む）。"""
    try:
        rows = google.read(f"'{TAB_SLIDES}'!A2:J{MAX_ROWS}")
    except Exception:  # noqa: BLE001  タブがまだ無いときなど
        return {}
    out: dict[str, list[dict]] = {}
    pos: dict[str, int] = {}
    for r in rows:
        r = list(r) + [""] * (10 - len(r))
        post_id, asset_id = r[8].strip(), r[9].strip()
        if not post_id or not asset_id:
            continue
        pos[post_id] = pos.get(post_id, 0) + 1
        out.setdefault(post_id, []).append({
            "asset": asset_id, "shown": pos[post_id], "order": _num(r[2]),
            "remove": _checked(r[5]), "auto": _checked(r[6]), "pick": r[7].strip()})
    return out


def has_changes(edits: list[dict]) -> bool:
    return any(e["remove"] or e["auto"] or e["pick"] or (e["order"] is not None and e["order"] != e["shown"])
               for e in edits)


def _tags(a: dict) -> set[str]:
    return {t.strip() for t in re.split(r"[,、，/\s]+", a.get("タグ", "")) if t.strip()}


def _quality(a: dict) -> float:
    try:
        return float(a.get("品質") or 0)
    except ValueError:
        return 0.0


def _uses(a: dict) -> float:
    try:
        return float(a.get("使用回数") or 0)
    except ValueError:
        return 0.0


def rank_similar(old: dict | None, post_assets: list[dict], candidates: list[dict], exclude: set[str],
                 liked: dict[str, int] | None = None) -> list[dict]:
    """外す写真に近い順に並べる（タグの重なり → 品質 → あまり使っていないもの）。"""
    old_tags = _tags(old) if old else set()
    theme = set().union(*(_tags(a) for a in post_assets)) if post_assets else set()
    scored = []
    for c in candidates:
        if c["素材ID"] in exclude:
            continue
        t = _tags(c)
        score = 3 * len(t & old_tags) + len(t & theme) + _quality(c) - 0.5 * _uses(c) + 2 * (liked or {}).get(c["素材ID"], 0)
        scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored]


def pick_similar(old: dict | None, post_assets: list[dict], candidates: list[dict], exclude: set[str],
                 liked: dict[str, int] | None = None) -> dict | None:
    ranked = rank_similar(old, post_assets, candidates, exclude, liked)
    return ranked[0] if ranked else None


def picked_ids(edits: list[dict]) -> set[str]:
    out = set()
    for e in edits:
        m = ID_RE.search(e.get("pick") or "")
        if m:
            out.add(m.group(1))
    return out


def _default_chooser(candidates, liked):
    return lambda old, post_assets, exclude: pick_similar(old, post_assets, candidates, exclude, liked)


def apply_edits(post_ids: list[str], edits: list[dict], assets_by_id: dict, candidates: list[dict],
                liked: dict[str, int] | None = None, chooser=None) -> tuple[list[str], list[str]]:
    """指示を素材IDの並びに反映する。戻り値は（新しい並び, 人向けのメモ）。
    chooser(外す写真, 投稿の写真, 除外ID) で「おまかせ」の写真を選ぶ（なければタグの近さで選ぶ）。"""
    chooser = chooser or _default_chooser(candidates, liked)
    notes: list[str] = []
    by_asset = {e["asset"]: e for e in edits}
    used = set(post_ids)
    items = []  # (並び順, 番号を書き換えたものを先に, 元の位置, 素材ID)
    for i, aid in enumerate(post_ids, start=1):
        e = by_asset.get(aid)
        if e is None:
            items.append((float(i), 1, i, aid))
            continue
        order = e["order"] if e["order"] is not None else float(i)
        moved = 0 if order != e["shown"] else 1
        if e["remove"]:
            notes.append(f"{i}枚目を外しました")
            continue
        new = None
        if e["pick"]:
            m = ID_RE.search(e["pick"])
            new = m.group(1) if m else None
            if not new or new not in assets_by_id:
                notes.append(f"{i}枚目：選んだ写真が見つからないため、そのままにしました")
                new = None
            elif new in used:
                notes.append(f"{i}枚目：選んだ写真はすでにこの投稿に入っているため、そのままにしました")
                new = None
        elif e["auto"]:
            post_assets = [assets_by_id[a] for a in post_ids if a in assets_by_id and a != aid]
            c = chooser(assets_by_id.get(aid), post_assets, used)
            new = c["素材ID"] if c else None
            if not new:
                notes.append(f"{i}枚目：入れ替えられる写真が見つかりませんでした")
        if new:
            used.add(new)
            notes.append(f"{i}枚目を入れ替えました")
            aid = new
        items.append((order, moved, i, aid))
    items.sort(key=lambda x: x[:3])
    if any(m == 0 for _, m, _, _ in items):
        notes.append("順番を変えました")
    return [x[3] for x in items], notes


# ---------------------------------------------------------------- タブの書き換え
def _image(url: str) -> str:
    return f'=IMAGE("{url}")' if url else ""


def _short(text: str, n: int = 28) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def candidate_label(a: dict) -> str:
    return f"{_short(a.get('説明', '')) or '写真'}（{a['素材ID']}）"


def _thumb_url(a: dict) -> str:
    return a.get("元の場所", "") if a.get("出典") == "Webサイト" else ""


def write_tab(google, posts: list, assets_by_id: dict, candidates: list[dict], signature_of) -> None:
    """未投稿の投稿のスライドを1枚1行で書き出す。右側には入れ替え候補の写真を並べる。"""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    rows = []
    for p in posts:
        first = True
        for i, aid in enumerate(p.asset_ids, start=1):
            a = assets_by_id.get(aid, {})
            url = (f"https://raw.githubusercontent.com/{repo}/{branch}/public/{p.id}/{i:02d}.jpg?v={signature_of(p)}"
                   if repo else "")
            rows.append([p.get("投稿日時") if first else "", p.cover_title if first else "", i, _image(url),
                         ("【表紙】" if i == 1 else "") + _short(a.get("説明", ""), 60),
                         False, False, "", p.id, aid])
            first = False
    cand_rows = [[_image(_thumb_url(c)), candidate_label(c)] for c in candidates[:MAX_ROWS - 1]]

    google.clear(f"'{TAB_SLIDES}'!A2:M{MAX_ROWS}")
    google.write(f"'{TAB_SLIDES}'!A1:M1", [HEADER])
    if rows:
        google.write(f"'{TAB_SLIDES}'!A2:J{len(rows) + 1}", rows)
        if hasattr(google, "set_checkboxes"):
            try:  # 「外す」「おまかせで入れ替え」をチェックボックスにする
                google.set_checkboxes(TAB_SLIDES, 5, 7, 1, len(rows) + 1)
            except Exception as e:  # noqa: BLE001
                print(f"△ チェックボックスを設定できませんでした - {e}")
    if cand_rows:
        google.write(f"'{TAB_SLIDES}'!L2:M{len(cand_rows) + 1}", cand_rows)


def sort_candidates(candidates: list[dict]) -> list[dict]:
    return sorted(candidates, key=lambda c: (-_quality(c), _uses(c)))


# ---------------------------------------------------------------- 写真の追加（Webアプリから）
ADD_HEADER = ["日時", "管理ID", "種類", "素材ID", "依頼した人", "状態"]
ADD_UPLOAD, ADD_AUTO, ADD_PICK = "アップロード", "おまかせ", "選択"
MAX_SLIDES = 10  # Instagramのカルーセルは10枚まで


def read_adds(google) -> dict[str, list[dict]]:
    """「写真の追加依頼」タブの、まだ反映していない依頼を 管理ID ごとに返す。"""
    try:
        rows = google.read(f"'{TAB_ADDS}'!A2:F{MAX_ROWS * 5}")
    except Exception:  # noqa: BLE001  タブがまだ無いとき
        return {}
    out: dict[str, list[dict]] = {}
    for i, r in enumerate(rows, start=2):
        r = list(r) + [""] * (6 - len(r))
        if not r[1].strip() or r[5].strip():
            continue
        out.setdefault(r[1].strip(), []).append({"row": i, "kind": r[2].strip(), "asset": r[3].strip()})
    return out


def apply_adds(post_ids: list[str], adds: list[dict], assets_by_id: dict, candidates: list[dict],
               liked: dict[str, int] | None = None, chooser=None) -> tuple[list[str], list[str], dict[int, str]]:
    """追加の依頼を最後のスライドとして足す。戻り値は（新しい並び, 人向けのメモ, 依頼の行→結果）。"""
    chooser = chooser or _default_chooser(candidates, liked)
    ids = list(post_ids)
    notes: list[str] = []
    results: dict[int, str] = {}
    for a in adds:
        if len(ids) >= MAX_SLIDES:
            results[a["row"]] = f"反映できず（{MAX_SLIDES}枚まで）"
            msg = f"写真は{MAX_SLIDES}枚までのため、追加できなかった写真があります"
            if msg not in notes:
                notes.append(msg)
            continue
        new = None
        if a["kind"] == ADD_AUTO:
            post_assets = [assets_by_id[x] for x in ids if x in assets_by_id]
            c = chooser(None, post_assets, set(ids))
            new = c["素材ID"] if c else None
            if not new:
                results[a["row"]] = "反映できず（合う写真がありません）"
                notes.append("おまかせで追加できる写真が見つかりませんでした")
                continue
        else:
            new = a["asset"]
            if new not in assets_by_id:
                results[a["row"]] = "反映できず（写真が見つかりません）"
                notes.append("追加した写真が素材の一覧に見つかりませんでした")
                continue
            if new in ids:
                results[a["row"]] = "反映済み（すでに入っています）"
                continue
        ids.append(new)
        results[a["row"]] = f"反映済み（{len(ids)}枚目）"
        notes.append(f"{len(ids)}枚目に写真を追加しました")
    return ids, notes, results


def mark_adds(google, results: dict[int, str]) -> None:
    for row, text in results.items():
        try:
            google.write(f"'{TAB_ADDS}'!F{row}", [[text]])
        except Exception as e:  # noqa: BLE001
            print(f"△ 追加依頼の状態を書けませんでした - {e}")
