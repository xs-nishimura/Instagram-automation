"""Instagram Graph API（公式）で投稿する。"""
from __future__ import annotations

import time

import requests

GRAPH = "https://graph.facebook.com"


class InstagramError(RuntimeError):
    pass


class Instagram:
    def __init__(self, ig_user_id: str, access_token: str, api_version: str = "v23.0"):
        self.ig_user_id = ig_user_id
        self.token = access_token
        self.base = f"{GRAPH}/{api_version}"

    def _call(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.token
        try:
            r = requests.request(method, f"{self.base}/{path}", data=params if method == "POST" else None,
                                 params=params if method == "GET" else None, timeout=60)
            body = r.json() if r.content else {}
        except (requests.RequestException, ValueError) as e:
            raise InstagramError(f"Instagram APIに接続できませんでした: {type(e).__name__}") from None
        if r.status_code >= 400 or "error" in body:
            err = body.get("error", {})
            raise InstagramError(f"Instagram APIエラー ({r.status_code}): {err.get('message', r.text)}")
        return body

    # --- 投稿の部品 ---
    def _wait_until_ready(self, container_id: str, timeout_sec: int = 300) -> None:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            status = self._call("GET", container_id, fields="status_code,status").get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"メディアの処理に失敗しました（{status}）: {container_id}")
            time.sleep(5)
        raise InstagramError(f"メディアの処理がタイムアウトしました: {container_id}")

    def publish(self, image_urls: list[str], caption: str) -> dict:
        """画像1枚なら通常投稿、2枚以上ならカルーセル投稿。投稿IDとURLを返す。"""
        if len(image_urls) == 1:
            container = self._call("POST", f"{self.ig_user_id}/media", image_url=image_urls[0], caption=caption)["id"]
        else:
            children = []
            for url in image_urls:
                children.append(self._call("POST", f"{self.ig_user_id}/media",
                                           image_url=url, is_carousel_item="true")["id"])
            for cid in children:
                self._wait_until_ready(cid)
            container = self._call("POST", f"{self.ig_user_id}/media", media_type="CAROUSEL",
                                   children=",".join(children), caption=caption)["id"]
        self._wait_until_ready(container)
        media_id = self._call("POST", f"{self.ig_user_id}/media_publish", creation_id=container)["id"]
        try:
            permalink = self._call("GET", media_id, fields="permalink").get("permalink", "")
        except InstagramError:
            permalink = ""
        return {"media_id": media_id, "permalink": permalink}

    def recent_media(self, limit: int = 30) -> list[dict]:
        """自社アカウントの最近の投稿（キャプション・いいね数など）を取得する。"""
        data = self._call("GET", f"{self.ig_user_id}/media", limit=str(limit),
                          fields="caption,timestamp,like_count,comments_count,media_type,permalink")
        return data.get("data", [])

    def account_info(self) -> dict:
        return self._call("GET", self.ig_user_id, fields="username,name,followers_count,media_count")

    # --- インサイト ---
    def _insights(self, obj_id: str, metrics: list[str], **params) -> dict:
        """まとめて取得し、失敗したら1指標ずつ取り直す（アカウントや投稿の種類で使えない指標があるため）。"""
        def parse(data: list) -> dict:
            out = {}
            for d in data:
                if "total_value" in d:
                    out[d["name"]] = d["total_value"].get("value", 0)
                elif d.get("values"):
                    out[d["name"]] = d["values"][-1].get("value", 0)
            return out
        try:
            return parse(self._call("GET", f"{obj_id}/insights", metric=",".join(metrics), **params).get("data", []))
        except InstagramError:
            result = {}
            for m in metrics:
                try:
                    result.update(parse(self._call("GET", f"{obj_id}/insights", metric=m, **params).get("data", [])))
                except InstagramError:
                    pass
            return result

    def account_day(self, since_ts: int, until_ts: int) -> dict:
        """指定した期間（通常は1日）のアカウント全体の数値。"""
        metrics = ["reach", "views", "profile_views", "website_clicks", "accounts_engaged", "total_interactions",
                   "likes", "comments", "saves", "shares"]
        return self._insights(self.ig_user_id, metrics, period="day", metric_type="total_value",
                              since=str(since_ts), until=str(until_ts))

    def follower_series(self, since_ts: int, until_ts: int) -> dict[str, int]:
        """日ごとの新規フォロワー数（直近30日まで）。キーはend_timeの日付。"""
        try:
            data = self._call("GET", f"{self.ig_user_id}/insights", metric="follower_count", period="day",
                              since=str(since_ts), until=str(until_ts)).get("data", [])
        except InstagramError:
            return {}
        out = {}
        for d in data:
            for v in d.get("values", []):
                out[v["end_time"][:10]] = v.get("value", 0)
        return out

    def media_list(self, limit: int = 50) -> list[dict]:
        fields = ("id,caption,media_type,media_product_type,timestamp,permalink,thumbnail_url,media_url,"
                  "like_count,comments_count")
        items, after = [], None
        while len(items) < limit:
            params = {"fields": fields, "limit": str(min(50, limit - len(items)))}
            if after:
                params["after"] = after
            res = self._call("GET", f"{self.ig_user_id}/media", **params)
            items += res.get("data", [])
            after = res.get("paging", {}).get("cursors", {}).get("after")
            if not res.get("paging", {}).get("next"):
                break
        return items[:limit]

    def media_url(self, media_id: str) -> str:
        """画像の今のダウンロードURL（InstagramのURLは時間がたつと無効になるので、使う直前に取り直す）。"""
        url = self._call("GET", media_id, fields="media_url").get("media_url")
        if not url:
            raise InstagramError(f"画像のURLを取得できませんでした: {media_id}")
        return url

    def image_ids_of(self, media: dict) -> list[str]:
        """投稿に含まれる写真のID（動画は除く）。"""
        if media.get("media_type") == "IMAGE":
            return [media["id"]]
        if media.get("media_type") == "CAROUSEL_ALBUM":
            res = self._call("GET", f"{media['id']}/children", fields="id,media_type")
            return [c["id"] for c in res.get("data", []) if c.get("media_type") == "IMAGE"]
        return []

    def media_insights(self, media_id: str) -> dict:
        metrics = ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions",
                   "profile_visits", "follows"]
        return self._insights(media_id, metrics)

    def publishing_quota(self) -> dict:
        data = self._call("GET", f"{self.ig_user_id}/content_publishing_limit", fields="quota_usage,config")
        return data.get("data", [{}])[0]


# --- 初期設定用：トークン交換とID確認 ---
def setup_tokens(app_id: str, app_secret: str, short_user_token: str, api_version: str = "v23.0") -> list[dict]:
    """短期ユーザートークン → 長期トークン → 期限なしのページトークンとInstagram IDを取得。"""
    base = f"{GRAPH}/{api_version}"
    r = requests.get(f"{base}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": app_id,
        "client_secret": app_secret, "fb_exchange_token": short_user_token}, timeout=60)
    body = r.json()
    if "access_token" not in body:
        raise InstagramError(f"トークン交換に失敗: {body.get('error', {}).get('message', body)}")
    long_user_token = body["access_token"]

    r = requests.get(f"{base}/me/accounts", params={
        "access_token": long_user_token, "fields": "id,name,access_token,instagram_business_account{id,username}"},
        timeout=60)
    body = r.json()
    if "data" not in body:
        raise InstagramError(f"Facebookページの取得に失敗: {body.get('error', {}).get('message', body)}")
    results = []
    for page in body["data"]:
        ig = page.get("instagram_business_account") or {}
        results.append({"page_name": page.get("name"), "page_token": page.get("access_token"),
                        "ig_user_id": ig.get("id"), "ig_username": ig.get("username")})
    return results
