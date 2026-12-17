"""投稿の企画をAIが立てる：空いている投稿日に、テーマ・表紙の文字・使う写真・誘導先ページを決めて
「投稿予約」シートに行を追加する。人は内容を確認して承認するだけ。"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta

import anthropic

from . import feedback
from .assets import load_assets, mark_used
from .gsheet import COL, POST_COLUMNS, TAB_MEDIA, TAB_PAGES, TAB_POSTS, TAB_REJECTS
from .posts import Post

WEEKDAY_NAMES = "月火水木金土日"
MAX_PHOTOS = 8           # 表紙＋写真8枚＋Webサイト案内＝10枚（Instagramの上限）
MIN_PHOTOS = 3
REUSE_DAYS = 45          # この日数以内に使った写真は、ほかに素材が足りる限り使わない
MIN_LEAD_HOURS = 12      # 確認の時間を取るため、これより近い投稿日は企画しない

SCHEMA = {
    "type": "object",
    "properties": {"posts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "企画する投稿日（指定された候補日から YYYY-MM-DD）"},
            "theme": {"type": "string", "description": "投稿のテーマ（社内向けの短い説明）"},
            "cover_title": {"type": "string", "description": "表紙に載せる文字。全角22字以内、改行したい所に「／」"},
            "asset_ids": {"type": "array", "items": {"type": "string"},
                          "description": "使う写真の素材ID。見せたい順に3〜8枚。1枚目が表紙の背景になる"},
            "landing_url": {"type": "string", "description": "誘導したいWebサイトのページURL（一覧にあるもの）"},
            "memo": {"type": "string", "description": "キャプションを書く人への指示。伝えたいこと・読者にとってのメリット・写真の見どころを箇条書きで"},
        },
        "required": ["date", "theme", "cover_title", "asset_ids", "landing_url", "memo"],
        "additionalProperties": False}}},
    "required": ["posts"],
    "additionalProperties": False,
}

SYSTEM = """あなたは日本のBtoB／BtoC企業のInstagram運用を任されている編集者です。
目的は、投稿を見た人が会社のWebサイトを訪れることです。会社の実際の写真（素材一覧）だけを使って、カルーセル投稿を企画します。

企画のルール:
- 1投稿＝1テーマ。ターゲットが「自分に関係がある」「保存しておきたい」と思える切り口にする（施工事例の見どころ、選び方のコツ、空間別の使い方、素材の特徴、製造のこだわり など）。
- 写真は素材一覧の説明・タグを読んで、テーマに合うものだけを選ぶ。1枚目は表紙の背景になるので、一番目を引く写真にする。同じ投稿の中で似た写真を続けない。
- 表紙の文字は、フィードで指が止まる短い言葉にする（全角22字以内、2行に分けたいところに「／」）。
- 誘導先は Webサイトのページ一覧から、テーマに一番合うページを選ぶ。
- 直近の投稿とテーマや写真が重ならないようにし、複数の投稿を企画するときは切り口を変える。
- 同じ製品・シリーズ・ブランド（例：TEGONE、ギヤマンモザイク、WA-KEI など）は、直近12投稿で1回までにする。
  「直近の投稿でよく使ったページ」の写真は使わず、まだ紹介していない製品・ブランド・事例を優先して、扱う題材を散らす。
- 反応が良かった過去の投稿の傾向は参考にする。
- 素材一覧と会社情報にない事実（価格、実績数、受賞など）を企画メモに書かない。
- 「ブログ記事」の一覧がある場合、企画する投稿の3つに1つ程度は、ブログ記事を元にした投稿にする。
  ただし、イベント・展示会の報告や出展のお知らせ、特定の案件（施工事例・物件）を紹介する記事は元にしない。
  素材の特徴、選び方、技術、製造の工程など、時期や案件に左右されない内容の記事だけを使う。
- 季節感を出す。投稿日の季節に合う事例や素材を優先して選び、企画の半分以上は季節を感じられるものにする。
  季節の目安：春（3〜5月）＝明るい色、新生活・開業の店舗やオフィス／夏（6〜8月）＝リゾート、プール、水景、涼しげな青や白／
  秋（9〜11月）＝土ものの質感、茶系や深い色、和の空間／冬（12〜2月）＝温泉・浴室・スパ、温かみのある色や素材、暖かな照明の空間。
  季節と逆のテーマは企画しない（冬にプール・リゾート・水遊び、夏に温泉や暖かさを押し出す企画 など）。
  季節に合う写真が少ない場合は、季節を問わないテーマ（選び方のコツ、製造のこだわり など）にする。直近の投稿と同じ季節テーマを続けすぎない。
  その記事に使われている写真を中心に選び、記事の要点をInstagram向けに短く伝え、誘導先はその記事のURLにする。
  「最近Instagramで紹介したブログ記事」に載っている記事は使わない。
- 「担当者がボツにした企画」は、同じテーマ・切り口・写真の組み合わせで企画し直さない。
  ボツの理由が書かれていれば、その理由を今後の企画全体の方針として必ず守る（キャプションの書き方への指摘なら、企画メモに書き方の注意として入れる）。"""


def norm_page(u: str) -> str:
    return (u or "").split("?")[0].rstrip("/")


def _season(d: datetime) -> str:
    return {12: "冬", 1: "冬", 2: "冬", 3: "春", 4: "春", 5: "春", 6: "夏", 7: "夏", 8: "夏"}.get(d.month, "秋")


def stock_posts(posts: list[Post], t: datetime) -> list[Post]:
    """これから投稿する予定の投稿（投稿済み・お休みを除く）を日時順に。"""
    return sorted((p for p in posts if p.scheduled_at and p.scheduled_at > t and not p.is_posted and not p.is_skip),
                  key=lambda p: p.scheduled_at)


def _md(text: str, year=None):
    """「2026/12/28」「12/28」などを (年 or None, 月, 日) に。"""
    m = re.match(r"\s*(?:(\d{4})\s*[/\-.年]\s*)?(\d{1,2})\s*[/\-.月]\s*(\d{1,2})\s*日?\s*$", text or "")
    if not m:
        return None
    return (int(m.group(1)) if m.group(1) else None, int(m.group(2)), int(m.group(3)))


def off_ranges(text: str) -> list:
    """「お休みの期間」を読む。例：「2026/12/28〜2027/1/5」「12/28〜1/5」（年なし＝毎年）「8/13」。
    複数あるときは改行・カンマ・読点で区切る。"""
    out = []
    for item in re.split(r"[\n,、，;]+", text or ""):
        item = item.strip()
        if not item:
            continue
        parts = re.split(r"\s*(?:〜|～|~|から)\s*", item)
        a = _md(parts[0])
        b = _md(parts[1]) if len(parts) > 1 else a
        if a and b:
            out.append((a, b))
    return out


def is_off(day, ranges) -> bool:
    for (ay, am, ad), (by, bm, bd) in ranges:
        if ay and by:  # 年つき：その期間だけ
            try:
                if datetime(ay, am, ad).date() <= day <= datetime(by, bm, bd).date():
                    return True
            except ValueError:
                continue
        else:  # 年なし：毎年（年をまたぐ期間もOK）
            k, s, e = (day.month, day.day), (am, ad), (bm, bd)
            if (s <= k <= e) if s <= e else (k >= s or k <= e):
                return True
    return False


def load_rejects(google, n: int = 20) -> list[str]:
    """Webアプリでボツにされた企画（日時｜投稿日時｜表紙の文字｜テーマ｜素材ID｜理由｜ボツにした人｜管理ID）"""
    try:
        rows = google.read(f"'{TAB_REJECTS}'!A2:F")
    except Exception:
        return []
    out = []
    for r in reversed([r for r in rows if len(r) >= 3][-n:]):
        r = list(r) + [""] * 6
        reason = r[5].strip() or "（理由なし）"
        out.append(f"- {r[1][:10]}「{r[2].replace(chr(10), ' ')}」テーマ：{r[3][:120]}｜写真：{r[4][:120]}｜理由：{reason[:300]}")
    return out


def _slots(cfg: dict, t: datetime, posts: list[Post] | None = None) -> list[datetime]:
    """企画する投稿日。「ストックする投稿数」があれば、これからの投稿がその数になるまで先の投稿日を埋める。"""
    p = cfg["posting"]
    hh, mm = (int(x) for x in p.get("time", "11:45").split(":"))
    posts = posts or []
    taken = {x.scheduled_at.date() for x in posts if x.scheduled_at}
    stock = int(p.get("stock", 0) or 0)
    off = off_ranges(p.get("off_days", ""))
    need = stock - len(stock_posts(posts, t)) if stock > 0 else None
    days = 180 if stock > 0 else int(p.get("plan_days", 7)) + 1
    out = []
    for d in range(days):
        if need is not None and len(out) >= need:
            break
        day = (t + timedelta(days=d)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if (day.weekday() in p.get("weekdays", [0, 2, 4]) and day > t + timedelta(hours=MIN_LEAD_HOURS)
                and day.date() not in taken and not is_off(day.date(), off)):
            out.append(day)
    return out


def _parse_date(text: str):
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime((text or "").strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


def _usable_assets(google, posts: list[Post], t: datetime) -> list[dict]:
    reserved = {a for p in posts if not p.is_posted for a in p.asset_ids}
    reserved |= feedback.excluded(feedback.load(google))  # 担当者に何度も外された写真は使わない
    usable = []
    for a in load_assets(google):
        if a["使用可"].strip().upper() not in ("TRUE", "はい", "✓"):
            continue
        try:
            if int(float(a["品質"] or 0)) < 3:
                continue
        except ValueError:
            continue
        if a["素材ID"] in reserved:
            continue
        usable.append(a)
    fresh = [a for a in usable if not (_parse_date(a["最終使用日"])
                                       and (t.date() - _parse_date(a["最終使用日"])).days < REUSE_DAYS)]
    return fresh if len(fresh) >= 15 else usable


def _label(p: Post) -> str:
    return (p.cover_title or (p.memo.splitlines()[0] if p.memo else "")).replace("／", " ")


def _text(value: str) -> str:
    """シートに入れたとき数式として扱われないように。"""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def _write_rows(google, rows: list[list]) -> None:
    """空いている行（承認のチェックボックスだけの行）に上から書き込む。
    チェックボックスが1000行目まで入っているので、末尾への追記は使わない。"""
    last = COL[POST_COLUMNS[-1]]
    existing = google.read(f"'{TAB_POSTS}'!A2:{last}")
    approve = POST_COLUMNS.index("承認")
    free = [i for i, r in enumerate(existing, start=2)
            if not any(str(v).strip() for j, v in enumerate(r) if j != approve)]
    nxt = len(existing) + 2
    for row in rows:
        target = free.pop(0) if free else nxt
        if target == nxt:
            nxt += 1
        google.write(f"'{TAB_POSTS}'!A{target}:{last}{target}", [row])


def plan(google, cfg: dict, posts: list[Post], t: datetime) -> list[list]:
    """空いている投稿日を企画して、追加した行を返す。"""
    slots = _slots(cfg, t, posts)
    if not slots:
        return []
    assets = _usable_assets(google, posts, t)
    if len(assets) < MIN_PHOTOS:
        raise RuntimeError("使える素材が足りません（「素材」シートを確認するか、素材フォルダに写真を追加してください）")
    by_id = {a["素材ID"]: a for a in assets}

    pages = google.read(f"'{TAB_PAGES}'!A2:C")
    recent = sorted((p for p in posts if p.scheduled_at and not p.is_skip), key=lambda p: p.scheduled_at)[-12:]
    # 直近の投稿で使った写真の中身と掲載ページ（同じ製品・ブランドばかりにならないように）
    all_assets = {a["素材ID"]: a for a in load_assets(google)}

    def used_desc(p):
        return " / ".join(all_assets[x]["説明"][:25] for x in p.asset_ids if x in all_assets)[:200]
    page_count = {}
    for p in recent:
        for pg in {norm_page(all_assets[x]["掲載ページ"]) for x in p.asset_ids if x in all_assets}:
            page_count[pg] = page_count.get(pg, 0) + 1
    busy_pages = sorted((n, pg) for pg, n in page_count.items() if n >= 2)[::-1]
    media = google.read(f"'{TAB_MEDIA}'!A2:J")
    rejects = load_rejects(google)

    def score(r):
        try:
            return float(r[9] or 0) * 3 + float(r[7] or 0)  # プロフィール訪問を重視、次に保存
        except (ValueError, IndexError):
            return 0
    top = sorted((r for r in media if len(r) > 9), key=score, reverse=True)[:6]

    # ブログ記事と、その記事に使われている写真（記事を元にした投稿を作れるように）
    def norm(u):
        return (u or "").split("?")[0].rstrip("/")
    blog_rows = [r for r in pages if r and "/blog/" in r[0]]
    by_page = {}
    for a in assets:
        by_page.setdefault(norm(a["掲載ページ"]), []).append(a["素材ID"])
    featured = {norm(line.split("】", 1)[1]) for p in posts for line in p.memo.splitlines()
                if line.startswith("【誘導先】") and "/blog/" in line}
    # 設定の「紹介しないブログ記事」と、イベント報告・案件紹介らしい記事は除く
    excluded = {norm(u) for u in re.split(r"[\s,、]+", cfg.get("traffic", {}).get("blog_exclude", "")) if u}
    skip_words = ("施工事例", "実績", "レポート", "report", "展示会", "建材展", "イベント", "出展", "開催", "セミナー")
    blogs = [r for r in blog_rows if norm(r[0]) not in featured and norm(r[0]) not in excluded
             and by_page.get(norm(r[0]))
             and not any(w.lower() in (r[0] + " " + (r[1] if len(r) > 1 else "")).lower() for w in skip_words)]

    brand = cfg["brand"]
    brief = f"""# 会社情報
- 名前: {brand['name']}
- Webサイト: {brand['website_url']}
- 事業内容: {brand['description']}
- ターゲット: {brand.get('target_audience', '')}

# 企画してほしい投稿日（それぞれ1投稿）
{chr(10).join(f"- {s:%Y-%m-%d}（{WEEKDAY_NAMES[s.weekday()]}）季節：{_season(s)}" for s in slots)}

# Webサイトのページ一覧（URL｜ページ名｜内容の抜粋）
{chr(10).join(f"- {r[0]}｜{r[1] if len(r) > 1 else ''}｜{(r[2] if len(r) > 2 else '')[:120]}" for r in pages[:80]) or "（なし：トップページへ誘導）"}

# ブログ記事（URL｜タイトル｜内容の抜粋｜記事に使われている写真の素材ID）
{chr(10).join(f"- {r[0]}｜{r[1] if len(r) > 1 else ''}｜{(r[2] if len(r) > 2 else '')[:300]}｜{', '.join(by_page[norm(r[0])][:10])}" for r in blogs) or "（なし）"}

# 最近Instagramで紹介したブログ記事
{chr(10).join(f"- {u}" for u in sorted(featured)) or "（なし）"}

# 使える写真の素材一覧（素材ID｜説明｜タグ｜見栄え1-5｜使用回数｜掲載元）
{chr(10).join(f"- {a['素材ID']}｜{a['説明']}｜{a['タグ']}｜{a['品質']}｜{a['使用回数'] or 0}｜{a['掲載ページ'][:80]}" for a in assets[:300])}

# 直近の投稿（重ならないように）
{chr(10).join(f"- {p.scheduled_at:%m/%d} {_label(p)}｜写真：{used_desc(p)}" for p in recent) or "（なし）"}

# 直近の投稿でよく使ったページ（このページの写真・製品は今回は避ける）
{chr(10).join(f"- {pg}（{n}投稿）" for n, pg in busy_pages) or "（なし）"}

# 担当者がボツにした企画（新しい順。同じ方向で企画しない・理由は今後の方針として守る）
{chr(10).join(rejects) or "（なし）"}

# 反応が良かった過去の投稿（キャプション冒頭｜リーチ｜保存｜プロフィール訪問）
{chr(10).join(f"- {r[2][:60]}｜{r[3]}｜{r[7]}｜{r[9]}" for r in top) or "（データなし）"}
{feedback.prompt_section(feedback.load(google))}"""
    client = anthropic.Anthropic()
    ai = cfg.get("ai", {})
    response = client.beta.messages.create(
        model=ai.get("model", "claude-opus-5-5"), max_tokens=16000, system=SYSTEM,
        messages=[{"role": "user", "content": brief}],
        thinking={"type": "adaptive"},
        output_config={"effort": ai.get("effort", "medium"), "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    )
    if response.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"企画を作れませんでした（{response.stop_reason}）")
    data = json.loads(next(b.text for b in response.content if b.type == "text"))

    slot_by_date = {f"{s:%Y-%m-%d}": s for s in slots}
    rows, used = [], []
    for item in data["posts"]:
        when = slot_by_date.pop(item["date"].strip()[:10], None)
        if when is None:
            continue
        ids = []
        for a in item["asset_ids"]:
            a = a.strip()
            if a in by_id and a not in ids and a not in used:
                ids.append(a)
        ids = ids[:MAX_PHOTOS]
        if len(ids) < MIN_PHOTOS:
            print(f"⚠ {item['date']}: 使える写真が足りないため企画を見送りました")
            continue
        used += ids
        memo = f"【テーマ】{item['theme']}\n【誘導先】{item['landing_url']}\n{item['memo']}"
        values = {"投稿日時": f"{when:%Y/%m/%d %H:%M}", "表紙の文字": _text(item["cover_title"].strip()),
                  "承認": False, "ステータス": "画像準備中", "企画メモ": _text(memo), "素材ID": ",".join(ids),
                  "管理ID": f"{when:%Y%m%d-%H%M}-{secrets.token_hex(2)}"}
        rows.append([values.get(c, "") for c in POST_COLUMNS])
    if rows:
        _write_rows(google, rows)
        mark_used(google, used, t.strftime("%Y/%m/%d"))
    return rows
