"""コマンド（通常はGitHub Actionsが自動で実行します）:
  python -m autopost assets       Webサイト・過去の投稿・素材フォルダから写真を集めてAIで判別（「素材」シート）
  python -m autopost plan         空いている投稿日の企画をAIが立てて「投稿予約」に追加
  python -m autopost prepare      スライド画像（表紙・写真・Webサイト案内）とキャプションを作成
  python -m autopost publish      承認済みで予定時刻を過ぎた投稿をInstagramへ投稿
  python -m autopost dashboard    インサイトを集めてシートに記録し、ダッシュボードを作る
  python -m autopost status       投稿予約の一覧を表示
  python -m autopost check        Instagram・スプレッドシートへの接続確認
  python -m autopost setup-token  初期設定：期限なしトークンとInstagram IDを取得
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import feedback, gsheet, photo_picker, slide_editor
from .caption import generate_caption
from .instagram import Instagram, InstagramError, setup_tokens
from .posts import (ROOT, ST_APPROVED, ST_ERROR, ST_EXPIRED, ST_NEED_APPROVAL, ST_POSTED, ST_SCHEDULED,
                    ST_SKIP, ST_STOPPED, ST_WAIT_IMAGES, Post, PostSheet, build_post_images, signature_hash)
from .assets import load_assets
from .settings import load_config, load_manual_style_examples
from .style import collect_style_examples


def instagram() -> Instagram:
    return Instagram(os.environ["IG_USER_ID"], os.environ["IG_ACCESS_TOKEN"],
                     os.environ.get("GRAPH_API_VERSION") or "v23.0")


def now(cfg: dict) -> datetime:
    return datetime.now(ZoneInfo(cfg["posting"]["timezone"]))


def _set(sheet: PostSheet, post: Post, **cells) -> None:
    """値が変わるときだけ書き込む（APIの回数を節約）。"""
    changed = {k: v for k, v in cells.items() if post.get(k) != (v if isinstance(v, str) else str(v).upper())}
    if changed:
        sheet.update(post, **changed)


def cmd_prepare(google, cfg: dict) -> int:
    sheet = PostSheet(google, cfg["posting"]["timezone"])
    t = now(cfg)
    lead = timedelta(days=cfg["posting"].get("caption_lead_days", 3))
    max_delay = timedelta(hours=cfg["posting"].get("max_delay_hours", 48))
    max_attempts = cfg["posting"].get("max_attempts", 3)
    style_examples = None
    assets_by_id = None
    candidates = None
    errors = 0
    all_edits = slide_editor.read_edits(google)
    slide_edits = {pid: e for pid, e in all_edits.items() if slide_editor.has_changes(e)}
    photo_adds = slide_editor.read_adds(google)
    # 「ストックする投稿数」の分は、投稿日が先でもスライドとキャプションまで作っておく
    from .planner import stock_posts
    stock_n = int(cfg["posting"].get("stock", 0) or 0)
    stock_ids = {p.id for p in stock_posts(sheet.load(), t)[:stock_n] if p.id} if stock_n > 0 else set()

    for post in sheet.load():
        if post.is_skip and not post.is_posted:
            _set(sheet, post, ステータス=ST_SKIP)
            continue
        if post.is_posted:
            if post.status != ST_POSTED:
                _set(sheet, post, ステータス=ST_POSTED)
            continue
        if post.scheduled_at is None:
            _set(sheet, post, ステータス=ST_ERROR, **{"エラー・備考": "投稿日時を「2026/12/15 11:45」の形で入力してください"})
            continue
        sheet.ensure_id(post)
        if post.attempts >= max_attempts:
            _set(sheet, post, ステータス=ST_STOPPED)
            continue
        if t - post.scheduled_at > max_delay:
            _set(sheet, post, ステータス=ST_EXPIRED,
                 **{"エラー・備考": "予定時刻を大きく過ぎたため投稿しませんでした。投稿する場合は日時を変更してください"})
            continue
        if post.scheduled_at > t + lead and post.id not in stock_ids:
            _set(sheet, post, ステータス=ST_SCHEDULED)
            # 先の投稿でも、すでにスライドを作ってあるものは設定の変更（表紙の文字なし など）に合わせて作り直す
            if post.prepared_images() and (post.asset_ids or post.folder_id):
                if assets_by_id is None:
                    assets_by_id = {a["素材ID"]: a for a in load_assets(google)}
                before = signature_hash(post)
                try:
                    build_post_images(google, post, cfg, assets_by_id, instagram)
                    if signature_hash(post) != before:
                        _write_preview(google, sheet, post)
                        print(f"▣ {post.id}: 設定に合わせてスライドを作り直しました")
                except Exception as e:  # noqa: BLE001  先の投稿なので、失敗しても次回また試す
                    print(f"△ {post.id}: スライドを作り直せませんでした - {e}")
            continue
        edits = slide_edits.get(post.id) or []
        adds = photo_adds.get(post.id) or []
        if post.folder_id and adds:
            slide_editor.mark_adds(google, {a["row"]: "反映できず（画像フォルダで作る投稿のため）" for a in adds})
        elif edits or adds:
            if assets_by_id is None:
                assets_by_id = {a["素材ID"]: a for a in load_assets(google)}
            if candidates is None:
                candidates = _candidates(google, sheet, t)
            liked = feedback.scores(feedback.load(google))
            chooser = photo_picker.make_chooser(post, cfg, candidates, liked)
            before_ids = post.asset_ids
            new_ids, notes = (slide_editor.apply_edits(post.asset_ids, edits, assets_by_id, candidates, liked, chooser)
                              if edits else (list(post.asset_ids), []))
            picked = slide_editor.picked_ids(edits)
            if adds and new_ids:
                new_ids, add_notes, results = slide_editor.apply_adds(new_ids, adds, assets_by_id, candidates, liked, chooser)
                notes += add_notes
                picked |= {x for x in new_ids if x not in before_ids}
                slide_editor.mark_adds(google, results)
            if not new_ids:
                _set(sheet, post, **{"エラー・備考": "すべての写真は外せません（行を消すとAIが企画し直します）"})
            elif new_ids != post.asset_ids:
                memo = post.memo
                if EDIT_NOTE not in memo:
                    memo = (memo + "\n" if memo else "") + EDIT_NOTE
                # 写真が変わるとキャプションの内容もずれるので、キャプションを作り直して承認を外す
                sheet.update(post, **{"素材ID": ",".join(new_ids), "企画メモ": memo, "キャプション": "",
                                      "承認": False, "エラー・備考": "写真の変更：" + "、".join(notes)})
                candidates = [c for c in candidates if c["素材ID"] not in new_ids]
                feedback.record(google, post, before_ids, new_ids, picked, assets_by_id, t)
                print(f"✂ {post.id}: {'、'.join(notes)}")
            elif notes:
                _set(sheet, post, **{"エラー・備考": "写真の変更：" + "、".join(notes)})
        if not post.folder_id and not post.asset_ids:
            _set(sheet, post, ステータス=ST_WAIT_IMAGES,
                 **{"エラー・備考": "素材IDか画像フォルダのURLを入れてください（行を消すとAIが企画し直します）"})
            continue

        if assets_by_id is None:
            assets_by_id = {a["素材ID"]: a for a in load_assets(google)}
        before = signature_hash(post)
        try:
            images = build_post_images(google, post, cfg, assets_by_id, instagram)
        except Exception as e:  # noqa: BLE001
            print(f"✗ {post.id}: 画像の準備に失敗 - {e}")
            _set(sheet, post, ステータス=ST_WAIT_IMAGES, **{"エラー・備考": f"画像を準備できませんでした: {e}"[:300]})
            errors += 1
            continue
        if not images:
            _set(sheet, post, ステータス=ST_WAIT_IMAGES, **{"エラー・備考": "フォルダに画像がありません"})
            continue
        if signature_hash(post) != before:
            _write_preview(google, sheet, post)
            print(f"▣ {post.id}: スライド{len(images)}枚を作成しました")

        if post.caption is None:
            if style_examples is None:
                style_examples = collect_style_examples(cfg, load_manual_style_examples(google))
            try:
                caption = generate_caption(post, images, cfg, style_examples)
            except Exception as e:  # noqa: BLE001
                print(f"✗ {post.id}: キャプション作成に失敗 - {e}")
                _set(sheet, post, **{"エラー・備考": f"キャプションを作れませんでした（次回再試行）: {e}"[:300]})
                errors += 1
                continue
            # 新しいキャプションは必ず人が確認してから投稿されるよう、承認を外す（承認なしで投稿する設定を除く）
            auto = bool(cfg["posting"].get("auto_approve"))
            sheet.update(post, キャプション=caption, 承認=False,
                         ステータス=ST_APPROVED if auto else ST_NEED_APPROVAL, **{"エラー・備考": ""})
            print(f"✎ {post.id}: キャプションを作成しました（{post.scheduled_at:%m/%d %H:%M} 投稿予定）")
            continue

        status = ST_APPROVED if (post.approved or cfg["posting"].get("auto_approve")) else ST_NEED_APPROVAL
        note = "" if post.attempts == 0 else post.get("エラー・備考")
        _set(sheet, post, ステータス=status, **{"エラー・備考": note})

    _refresh_slide_tab(google, sheet, t, all_edits)
    return 1 if errors else 0


EDIT_NOTE = "・写真を入れ替えたので、上の「何枚目」のメモより実際の写真の内容を優先してキャプションを書く"


def _candidates(google, sheet: PostSheet, t) -> list[dict]:
    from .planner import _usable_assets

    return slide_editor.sort_candidates(_usable_assets(google, sheet.load(), t))


def _refresh_slide_tab(google, sheet: PostSheet, t, edits_before: dict) -> None:
    """「写真の入れ替え」タブを今の内容で書き直す。作業中に人が新しく入れた指示は消さない。"""
    try:
        if slide_editor.read_edits(google) != edits_before:
            print("「写真の入れ替え」タブが実行中に編集されたため、次回に反映します")
            return
        posts = [p for p in sheet.load()
                 if p.status in (ST_NEED_APPROVAL, ST_APPROVED) and not p.is_posted and not p.folder_id
                 and p.asset_ids and p.prepared_images()]
        posts.sort(key=lambda p: p.scheduled_at or t)
        assets_by_id = {a["素材ID"]: a for a in load_assets(google)}
        slide_editor.write_tab(google, posts, assets_by_id, _candidates(google, sheet, t), signature_hash)
    except Exception as e:  # noqa: BLE001  このタブの失敗で投稿の準備を止めない
        print(f"△ 「写真の入れ替え」タブを更新できませんでした - {e}")


def _write_preview(google, sheet: PostSheet, post: Post) -> None:
    """スプレッドシートで全スライドを確認できるよう、プレビュー画像を表示する式を入れる。"""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    url = f"https://raw.githubusercontent.com/{repo}/{branch}/public/{post.id}/preview.jpg?v={signature_hash(post)}"
    row = sheet._row_of(post)
    google.write(f"'{gsheet.TAB_POSTS}'!{gsheet.COL['プレビュー（全スライド）']}{row}", [[f'=IMAGE("{url}")']])


def cmd_plan(google, cfg: dict) -> int:
    from .planner import plan

    posts = PostSheet(google, cfg["posting"]["timezone"]).load()
    try:
        rows = plan(google, cfg, posts, now(cfg))
    except Exception as e:  # noqa: BLE001
        print(f"✗ 企画に失敗 - {e}")
        return 1
    for r in rows:
        print(f"✎ {r[0]} の企画を追加しました：{r[2]}")
    if not rows:
        print("企画が必要な投稿日はありません。")
    return 0


def cmd_assets(google, cfg: dict) -> int:
    from .assets import refresh

    posts = PostSheet(google, cfg["posting"]["timezone"]).load()
    own = {p.get("投稿URL") for p in posts if p.get("投稿URL")}
    try:
        ig = instagram()
    except KeyError:
        ig = None
    summary = refresh(google, ig, cfg, skip_permalinks=own)
    print(f"素材：Webサイト{summary['pages']}ページを確認、新しい写真{summary['found']}件、うち{summary['added']}件を登録")
    return 0


def _wait_public(urls: list[str], timeout_sec: int = 120) -> None:
    deadline = time.time() + timeout_sec
    for url in urls:
        while True:
            try:
                r = requests.head(url, timeout=20, allow_redirects=True)
                if r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image/"):
                    break
            except requests.RequestException:
                pass
            if time.time() > deadline:
                raise InstagramError(f"画像が公開URLで見られません（GitHubリポジトリが公開か確認）: {url}")
            time.sleep(5)


def cmd_publish(google, cfg: dict, dry_run: bool) -> int:
    sheet = PostSheet(google, cfg["posting"]["timezone"])
    t = now(cfg)
    max_delay = timedelta(hours=cfg["posting"].get("max_delay_hours", 48))
    base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    due = [p for p in sheet.load()
           if not p.is_posted and p.id and p.scheduled_at and p.scheduled_at <= t
           and t - p.scheduled_at <= max_delay and (p.approved or cfg["posting"].get("auto_approve"))
           and p.caption and p.prepared_images() and not p.is_skip
           and p.attempts < cfg["posting"].get("max_attempts", 3)]
    if not due:
        print("投稿するものはありません。")
        return 0
    ig = None if dry_run else instagram()
    errors = 0
    for post in due[: cfg["posting"].get("max_posts_per_run", 2)]:
        urls = [f"{base_url}/public/{post.id}/{p.name}" for p in post.prepared_images()]
        if dry_run:
            print(f"[テスト] {post.id} を投稿します（{len(urls)}枚）\n{post.caption}\n")
            continue
        try:
            _wait_public(urls)
            result = ig.publish(urls, post.caption)
        except (InstagramError, requests.RequestException) as e:
            n = post.attempts + 1
            sheet.update(post, ステータス=ST_ERROR, **{"エラー・備考": f"[失敗{n}回] {e}"[:400]})
            print(f"✗ {post.id}: 投稿に失敗 - {e}")
            errors += 1
        else:
            sheet.update(post, ステータス=ST_POSTED, 投稿URL=result.get("permalink", ""),
                         投稿した日時=now(cfg).strftime("%Y/%m/%d %H:%M"), **{"エラー・備考": ""})
            print(f"✓ {post.id}: 投稿しました {result.get('permalink', '')}")
    return 1 if errors else 0


def cmd_dashboard(google, cfg: dict, out_dir: Path) -> int:
    from .dashboard import build, dataset
    from .insights import collect, write_to_sheet

    password = os.environ.get("DASHBOARD_PASSWORD", "")
    posts = PostSheet(google, cfg["posting"]["timezone"]).load()
    auto = {p.get("投稿URL") for p in posts if p.get("投稿URL")}
    collected = collect(instagram(), cfg, auto)
    daily = write_to_sheet(google, collected)
    print(f"インサイトを記録しました（日次 {len(daily)}日分・投稿 {len(collected['media'])}件）")

    t = now(cfg)
    schedule = []
    for p in sorted(posts, key=lambda p: (p.scheduled_at is None, p.scheduled_at or t)):
        if p.is_posted and p.scheduled_at and t - p.scheduled_at > timedelta(days=14):
            continue
        schedule.append({"datetime": p.scheduled_at.strftime("%Y/%m/%d %H:%M") if p.scheduled_at else "",
                         "status": p.status, "memo": (p.cover_title.replace("／", " ") or p.memo.split("\n")[0])[:60],
                         "permalink": p.get("投稿URL"), "note": p.get("エラー・備考")[:80]})
    sheet_url = f"https://docs.google.com/spreadsheets/d/{os.environ['SPREADSHEET_ID']}/edit"
    data = dataset(cfg, collected["account"], daily, collected["media"], schedule, sheet_url)
    out = build(data, password, out_dir)
    print(f"ダッシュボードを作成しました: {out}")
    return 0


def cmd_status(google, cfg: dict) -> int:
    for p in PostSheet(google, cfg["posting"]["timezone"]).load():
        when = p.scheduled_at.strftime("%Y-%m-%d %H:%M") if p.scheduled_at else "日時未入力"
        memo = p.memo.splitlines()[0][:30] if p.memo else ""
        print(f"[{p.status or '未処理'}] {when}  承認:{'○' if p.approved else '－'}  {memo}")
    return 0


def cmd_check(google) -> int:
    ig = instagram()
    info = ig.account_info()
    print(f"Instagram 接続OK: @{info.get('username')}（フォロワー {info.get('followers_count')}）")
    quota = ig.publishing_quota()
    print(f"直近24時間のAPI投稿数: {quota.get('quota_usage')} / {quota.get('config', {}).get('quota_total')}")
    rows = google.read(f"'{gsheet.TAB_POSTS}'!A1:A1")
    print(f"スプレッドシート 接続OK（1行目: {rows[0][0] if rows else '空'}）")
    return 0


def cmd_setup_token() -> int:
    print("Meta for Developers の情報を入力してください（docs/meta-setup.md 参照）")
    app_id = input("アプリID: ").strip()
    app_secret = input("app secret: ").strip()
    short = input("グラフAPIエクスプローラで取得したアクセストークン: ").strip()
    for r in setup_tokens(app_id, app_secret, short):
        print("\n----------------------------------------")
        print(f"Facebookページ: {r['page_name']}")
        if not r["ig_user_id"]:
            print("  → このページにはInstagramビジネスアカウントが連携されていません")
            continue
        print(f"Instagram: @{r['ig_username']}")
        print(f"IG_USER_ID      = {r['ig_user_id']}")
        print(f"IG_ACCESS_TOKEN = {r['page_token']}")
    print("\n上の2つを GitHub の Secrets に登録してください。トークンは他人に見せないでください。")
    return 0


def main(google_factory=gsheet.connect) -> int:
    parser = argparse.ArgumentParser(prog="autopost")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("assets")
    sub.add_parser("plan")
    sub.add_parser("prepare")
    pub = sub.add_parser("publish")
    pub.add_argument("--dry-run", action="store_true")
    dash = sub.add_parser("dashboard")
    dash.add_argument("--out", default=str(ROOT / "site"))
    sub.add_parser("status")
    sub.add_parser("check")
    sub.add_parser("setup-token")
    args = parser.parse_args()

    if args.cmd == "setup-token":
        return cmd_setup_token()
    google = google_factory()
    gsheet.sync_post_columns(google)
    if args.cmd == "check":
        return cmd_check(google)
    cfg = load_config(google)
    if args.cmd == "assets":
        return cmd_assets(google, cfg)
    if args.cmd == "plan":
        return cmd_plan(google, cfg)
    if args.cmd == "prepare":
        return cmd_prepare(google, cfg)
    if args.cmd == "publish":
        return cmd_publish(google, cfg, args.dry_run)
    if args.cmd == "dashboard":
        return cmd_dashboard(google, cfg, Path(args.out))
    return cmd_status(google, cfg)


if __name__ == "__main__":
    sys.exit(main())
