"""Googleスプレッドシート・Googleドライブとのやり取り（サービスアカウントで接続）。"""
from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path

TAB_POSTS = "投稿予約"
TAB_SETTINGS = "設定"
TAB_STYLE = "文体の手本"
TAB_DAILY = "日次インサイト"
TAB_MEDIA = "投稿インサイト"
TAB_ASSETS = "素材"
TAB_PAGES = "Webサイト"
TAB_SLIDES = "写真の入れ替え"
TAB_FEEDBACK = "写真の好み（学習）"
TAB_ADDS = "写真の追加依頼"
TAB_REJECTS = "ボツの記録"

# 投稿予約シートの列（A列から）
POST_COLUMNS = ["投稿日時", "プレビュー（全スライド）", "表紙の文字", "キャプション", "承認",
                "ステータス", "企画メモ", "素材ID", "画像フォルダ（任意）", "投稿URL", "投稿した日時", "エラー・備考", "管理ID"]


def col_letter(i: int) -> str:
    """0始まりの列番号を A, B, …, Z, AA … に変換する。"""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(ord("A") + r) + s
    return s


COL = {name: col_letter(i) for i, name in enumerate(POST_COLUMNS)}


def sync_post_columns(google) -> None:
    """実際のシートの見出し行に合わせて列の位置を決め直す。
    チームが列を追加・並べ替えても、ツールのバージョンとシートの列がずれても壊れないようにする。"""
    try:
        header = google.read(f"'{TAB_POSTS}'!1:1")
    except Exception:  # noqa: BLE001
        return
    names = [str(h).strip() for h in (header[0] if header else [])]
    while names and not names[-1]:
        names.pop()
    if "管理ID" not in names or "投稿日時" not in names:
        return
    POST_COLUMNS[:] = names
    COL.clear()
    COL.update({n: col_letter(i) for i, n in enumerate(names) if n})

FOLDER_RE = re.compile(r"(?:folders/|[?&]id=)([\w-]{10,})")


def folder_id_from_url(url: str) -> str | None:
    m = FOLDER_RE.search(url or "")
    if m:
        return m.group(1)
    if re.fullmatch(r"[\w-]{20,}", (url or "").strip()):
        return url.strip()
    return None


class Google:
    """実際のGoogle APIに接続するクライアント。テストでは同じメソッドを持つ偽物に差し替える。"""

    def __init__(self, spreadsheet_id: str, credentials_json: str | None = None):
        from googleapiclient.discovery import build

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive.readonly",
        ]
        key_json = credentials_json or os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if key_json:
            # サービスアカウントの鍵（JSON）を使う方式
            from google.oauth2.service_account import Credentials
            creds = Credentials.from_service_account_info(json.loads(key_json), scopes=scopes)
        else:
            # 鍵なし方式（GitHub Actions の google-github-actions/auth が用意した認証情報を使う）
            import google.auth
            creds, _ = google.auth.default(scopes=scopes)
        self.sheet_id = spreadsheet_id
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    # --- スプレッドシート ---
    def read(self, a1: str) -> list[list[str]]:
        res = self.sheets.values().get(spreadsheetId=self.sheet_id, range=a1,
                                       valueRenderOption="FORMATTED_VALUE").execute(num_retries=3)
        return res.get("values", [])

    def write(self, a1: str, rows: list[list], raw: bool = False) -> None:
        """raw=True: 文字をそのまま入れる（キャプションが数式などに解釈されないように）"""
        self.sheets.values().update(spreadsheetId=self.sheet_id, range=a1,
                                    valueInputOption="RAW" if raw else "USER_ENTERED",
                                    body={"values": rows}).execute(num_retries=3)

    def append(self, tab: str, rows: list[list]) -> None:
        self.sheets.values().append(spreadsheetId=self.sheet_id, range=f"'{tab}'!A1", valueInputOption="USER_ENTERED",
                                    insertDataOption="INSERT_ROWS", body={"values": rows}).execute(num_retries=3)

    def clear(self, a1: str) -> None:
        self.sheets.values().clear(spreadsheetId=self.sheet_id, range=a1, body={}).execute(num_retries=3)

    def set_checkboxes(self, tab: str, first_col: int, last_col: int, first_row: int, last_row: int) -> None:
        """指定範囲をチェックボックスにする（列・行は0始まり、last は含まない）。"""
        meta = self.sheets.get(spreadsheetId=self.sheet_id, fields="sheets.properties").execute(num_retries=3)
        sid = next((s["properties"]["sheetId"] for s in meta.get("sheets", []) if s["properties"]["title"] == tab), None)
        if sid is None:
            return
        rng = {"sheetId": sid, "startRowIndex": first_row, "endRowIndex": last_row,
               "startColumnIndex": first_col, "endColumnIndex": last_col}
        self.sheets.batchUpdate(spreadsheetId=self.sheet_id, body={"requests": [
            {"setDataValidation": {"range": rng, "rule": {"condition": {"type": "BOOLEAN"}}}}]}).execute(num_retries=3)

    # --- ドライブ ---
    def list_images(self, folder_id: str) -> list[dict]:
        files, token = [], None
        while True:
            res = self.drive.files().list(
                q=f"'{folder_id}' in parents and trashed = false and mimeType contains 'image/'",
                fields="nextPageToken, files(id, name, mimeType, modifiedTime)", orderBy="name",
                supportsAllDrives=True, includeItemsFromAllDrives=True, pageSize=100, pageToken=token).execute(num_retries=3)
            files += res.get("files", [])
            token = res.get("nextPageToken")
            if not token:
                return files

    def list_images_recursive(self, folder_id: str, depth: int = 3) -> list[dict]:
        """フォルダとその中のフォルダ（3階層まで）の画像をすべて返す。"""
        files = self.list_images(folder_id)
        if depth <= 0:
            return files
        token = None
        while True:
            res = self.drive.files().list(
                q=f"'{folder_id}' in parents and trashed = false and mimeType = 'application/vnd.google-apps.folder'",
                fields="nextPageToken, files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True,
                pageSize=100, pageToken=token).execute(num_retries=3)
            for sub in res.get("files", []):
                files += self.list_images_recursive(sub["id"], depth - 1)
            token = res.get("nextPageToken")
            if not token:
                return files

    def download(self, file_id: str, dest: Path) -> None:
        from googleapiclient.http import MediaIoBaseDownload

        request = self.drive.files().get_media(fileId=file_id, supportsAllDrives=True)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        dest.write_bytes(buf.getvalue())


def connect() -> Google:
    return Google(os.environ["SPREADSHEET_ID"])
