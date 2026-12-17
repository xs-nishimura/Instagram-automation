"""設定の読み込み：config.yaml（技術設定）＋スプレッドシートの「設定」シート（チームが編集する項目）。"""
from __future__ import annotations

import re

import yaml

from .gsheet import TAB_SETTINGS, TAB_STYLE

ROOT_CONFIG = __import__("pathlib").Path(__file__).resolve().parent.parent / "config.yaml"

# 「設定」シートのA列の項目名 → 内部の設定キー
SETTING_KEYS = {
    "会社名": ("brand", "name"),
    "WebサイトURL": ("brand", "website_url"),
    "事業内容": ("brand", "description"),
    "ターゲット": ("brand", "target_audience"),
    "文体・トーン": ("brand", "tone"),
    "誘導の方針": ("traffic", "cta_style"),
    "キャプションにURLを載せる": ("traffic", "include_url_in_caption"),
    "固定ハッシュタグ": ("hashtags", "fixed"),
    "ハッシュタグの最大数": ("hashtags", "max_total"),
    "キャプションを作る日（投稿の何日前）": ("posting", "caption_lead_days"),
    "投稿する曜日": ("posting", "weekdays"),
    "投稿時刻": ("posting", "time"),
    "企画する日数（先の何日分）": ("posting", "plan_days"),
    "ストックする投稿数": ("posting", "stock"),
    "お休みの期間": ("posting", "off_days"),
    "紹介しないブログ記事": ("traffic", "blog_exclude"),
    "承認なしで投稿する": ("posting", "auto_approve"),
    "テーマカラー": ("design", "color"),
    "最後にWebサイト案内の画像を付ける": ("design", "cta_slide"),
    "表紙の写真に文字を入れる": ("design", "cover_text"),
    "素材フォルダ": ("assets", "drive_folder"),
}

WEEKDAYS = "月火水木金土日"
BOOL_KEYS = ("include_url_in_caption", "auto_approve", "cta_slide", "cover_text")
INT_KEYS = ("max_total", "caption_lead_days", "plan_days", "stock")

DEFAULTS = {
    "brand": {"name": "", "website_url": "", "description": "", "target_audience": "", "tone": ""},
    "traffic": {"cta_style": "プロフィールのリンクからWebサイトへ誘導する", "include_url_in_caption": False,
                "blog_exclude": ""},
    "hashtags": {"fixed": [], "max_total": 0},
    "posting": {"caption_lead_days": 7, "weekdays": [0, 2, 4], "time": "11:45", "plan_days": 7, "stock": 0,
                "auto_approve": False, "off_days": ""},
    "design": {"color": "#1F3864", "cta_slide": True, "cover_text": True},
    "assets": {"drive_folder": "", "max_pages": 60, "instagram_posts": 60},
}


def _convert(section: str, key: str, raw: str):
    raw = (raw or "").strip()
    if key in BOOL_KEYS:
        return raw in ("はい", "TRUE", "true", "Yes", "yes", "ON", "on", "1")
    if key == "weekdays":
        days = sorted({WEEKDAYS.index(ch) for ch in raw if ch in WEEKDAYS})
        return days or DEFAULTS[section][key]
    if key == "time":
        m = re.search(r"(\d{1,2})\s*[:：時]\s*(\d{0,2})", raw)
        if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
            return DEFAULTS[section][key]
        return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"
    if key == "color":
        return raw if re.fullmatch(r"#?[0-9A-Fa-f]{6}", raw) else DEFAULTS[section][key]
    if key == "fixed":
        return [t for t in raw.replace("　", " ").replace(",", " ").split() if t]
    if key in INT_KEYS:
        try:
            return int(float(raw))
        except ValueError:
            return DEFAULTS[section][key]
    return raw


def load_config(google=None) -> dict:
    cfg = yaml.safe_load(ROOT_CONFIG.read_text(encoding="utf-8"))
    for section, values in DEFAULTS.items():
        cfg.setdefault(section, {})
        for k, v in values.items():
            cfg[section].setdefault(k, v)
    if google is not None:
        for row in google.read(f"'{TAB_SETTINGS}'!A2:B"):
            if len(row) >= 2 and row[0].strip() in SETTING_KEYS and row[1].strip():
                section, key = SETTING_KEYS[row[0].strip()]
                cfg[section][key] = _convert(section, key, row[1])
    return cfg


def load_manual_style_examples(google) -> str:
    rows = google.read(f"'{TAB_STYLE}'!A2:A")
    return "\n\n---\n\n".join(r[0].strip() for r in rows if r and r[0].strip())
