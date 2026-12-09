"""Instagramのインサイトを集め、スプレッドシートに記録する（ダッシュボードの元データ）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .gsheet import TAB_DAILY, TAB_MEDIA
from .instagram import Instagram

DAILY_COLUMNS = [
    ("日付", "date"), ("フォロワー数", "followers"), ("新規フォロワー", "new_followers"), ("リーチ", "reach"),
    ("閲覧数", "views"), ("プロフィール閲覧", "profile_views"), ("Webサイトクリック", "website_clicks"),
    ("エンゲージしたアカウント", "accounts_engaged"), ("インタラクション合計", "total_interactions"),
    ("いいね", "likes"), ("コメント", "comments"), ("保存", "saves"), ("シェア", "shares"),
]
MEDIA_COLUMNS = [
    ("投稿日時", "timestamp"), ("種類", "type"), ("キャプション冒頭", "caption_head"), ("リーチ", "reach"),
    ("閲覧数", "views"), ("いいね", "likes"), ("コメント", "comments"), ("保存", "saved"), ("シェア", "shares"),
    ("プロフィール訪問", "profile_visits"), ("フォロー", "follows"), ("インタラクション合計", "total_interactions"),
    ("投稿URL", "permalink"), ("このツールで投稿", "auto"),
]
TYPE_LABEL = {"CAROUSEL_ALBUM": "カルーセル", "IMAGE": "画像", "VIDEO": "動画"}


def _num(v):
    if v in (None, ""):
        return None
    try:
        f = float(str(v).replace(",", ""))
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def _norm_date(text: str) -> str | None:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y/%m/%d %H:%M:%S", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def collect(ig: Instagram, cfg: dict, auto_permalinks: set[str]) -> dict:
    tz = ZoneInfo(cfg["posting"]["timezone"])
    today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    days = int(cfg.get("insights", {}).get("days", 90))

    daily: dict[str, dict] = {}
    for i in range(days, 0, -1):  # 昨日までの確定した日
        start = today - timedelta(days=i)
        values = ig.account_day(int(start.timestamp()), int((start + timedelta(days=1)).timestamp()))
        daily[start.strftime("%Y-%m-%d")] = values

    # 新規フォロワー（APIの上限で直近30日のみ）。end_timeは期間の終わりなので前日の値として扱う
    series = ig.follower_series(int((today - timedelta(days=29)).timestamp()), int(today.timestamp()))
    for end_date, value in series.items():
        d = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        daily.setdefault(d, {})["new_followers"] = value

    account = ig.account_info()
    daily.setdefault(today.strftime("%Y-%m-%d"), {})["followers"] = account.get("followers_count")

    media = []
    for m in ig.media_list(int(cfg.get("insights", {}).get("media_limit", 50))):
        ins = ig.media_insights(m["id"])
        ts = datetime.strptime(m["timestamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
        caption = (m.get("caption") or "").strip()
        media.append({
            "timestamp": ts.strftime("%Y-%m-%d %H:%M"),
            "type": TYPE_LABEL.get(m.get("media_type"), m.get("media_type", "")),
            "product": m.get("media_product_type", ""),
            "caption_head": caption.split("\n")[0][:60],
            "reach": ins.get("reach"), "views": ins.get("views"),
            "likes": ins.get("likes", m.get("like_count")), "comments": ins.get("comments", m.get("comments_count")),
            "saved": ins.get("saved"), "shares": ins.get("shares"), "profile_visits": ins.get("profile_visits"),
            "follows": ins.get("follows"), "total_interactions": ins.get("total_interactions"),
            "permalink": m.get("permalink", ""),
            "thumbnail": m.get("thumbnail_url") or m.get("media_url") or "",
            "auto": "はい" if m.get("permalink") in auto_permalinks else "",
        })
    return {"daily": daily, "media": media, "account": account}


def write_to_sheet(google, collected: dict) -> list[dict]:
    """日次インサイトは日付ごとに上書き・追記（過去の記録は残す）。投稿インサイトは毎回入れ替え。
    シートに残っている全期間の日次データを返す。"""
    keys = [k for _, k in DAILY_COLUMNS]
    existing = {}
    for r in google.read(f"'{TAB_DAILY}'!A2:{chr(ord('A') + len(keys) - 1)}"):
        d = _norm_date(r[0]) if r else None
        if d:
            existing[d] = {k: (_num(r[i]) if i < len(r) else None) for i, k in enumerate(keys) if k != "date"}
    for date, values in collected["daily"].items():
        row = existing.setdefault(date, {})
        for k, v in values.items():
            if v is not None:
                row[k] = v
    dates = sorted(existing)
    rows = [[d] + [("" if existing[d].get(k) is None else existing[d][k]) for k in keys[1:]] for d in dates]
    google.write(f"'{TAB_DAILY}'!A1", [[h for h, _ in DAILY_COLUMNS]] + rows)

    mkeys = [k for _, k in MEDIA_COLUMNS]
    google.clear(f"'{TAB_MEDIA}'!A2:{chr(ord('A') + len(mkeys) - 1)}")
    google.write(f"'{TAB_MEDIA}'!A1", [[h for h, _ in MEDIA_COLUMNS]] +
                 [[("" if m.get(k) is None else m[k]) for k in mkeys] for m in collected["media"]])
    return [{"date": d, **existing[d]} for d in dates]
