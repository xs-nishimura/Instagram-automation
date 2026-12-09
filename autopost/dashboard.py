"""ダッシュボード（パスワード付きの1枚のHTML）を作る。

データはパスワードから作った鍵でAES-GCM暗号化して埋め込みます。
ページ自体は誰でも開けますが、パスワードを知らないと数値は一切読めません。
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

TEMPLATE = Path(__file__).with_name("dashboard_template.html")
ITERATIONS = 310_000


def encrypt(data: dict, password: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
    key = kdf.derive(password.encode("utf-8"))
    ct = AESGCM(key).encrypt(iv, json.dumps(data, ensure_ascii=False).encode("utf-8"), None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"v": 1, "iter": ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def build(data: dict, password: str, out_dir: Path) -> Path:
    if len(password) < 10:
        raise ValueError("DASHBOARD_PASSWORD は10文字以上にしてください")
    payload = json.dumps(encrypt(data, password))
    html = TEMPLATE.read_text(encoding="utf-8").replace("__PAYLOAD__", payload)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return out


def dataset(cfg: dict, account: dict, daily: list[dict], media: list[dict], schedule: list[dict],
            spreadsheet_url: str = "") -> dict:
    tz = ZoneInfo(cfg["posting"]["timezone"])
    return {
        "updated_at": datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
        "account": {k: account.get(k) for k in ("username", "name", "followers_count", "media_count")},
        "website_url": cfg.get("brand", {}).get("website_url", ""),
        "spreadsheet_url": spreadsheet_url,
        "daily": daily,
        "media": media,
        "schedule": schedule,
    }
