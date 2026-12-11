/**
 * Instagram 自動投稿：スプレッドシートに付けるApps Script
 *
 * - Webアプリ（投稿の確認・承認・写真の入れ替え・キャプション修正）
 * - メニュー「📷 Instagram」→「今すぐ反映」
 * - 30分ごとにGitHubの処理を実行（GitHubの自動実行が遅れても投稿がずれないように）
 *
 * 準備（最初に1回だけ）
 *   1. 「プロジェクトの設定（歯車）」→「スクリプト プロパティ」に GITHUB_TOKEN（GitHubで作った鍵）を入れる
 *   2. 関数「setup」を選んで「実行」→ 許可
 *   3. 「デプロイ」→「新しいデプロイ」→ 種類「ウェブアプリ」
 *      次のユーザーとして実行：自分 ／ アクセスできるユーザー：株式会社エクシィズ内の全員
 *
 * Webアプリで修正・承認できるのは「Webアプリの担当者」タブに書いた人（またはグループ）だけ。
 * それ以外の社内の人は見るだけ。操作は「Webアプリの記録」タブに残ります。
 */

const REPO = 'xs-nishimura/Instagram-automation';
const WORKFLOW = 'autopost.yml';
const BRANCH = 'main';
const INTERVAL_MINUTES = 30;
const TAB_POSTS = '投稿予約';
const TAB_SLIDES = '写真の入れ替え';
const ST_POSTED = '投稿済み';
const TAB_MEMBERS = 'Webアプリの担当者';   // A列にメールアドレス（グループのアドレスも可）
const TAB_LOG = 'Webアプリの記録';

// ------------------------------------------------------------ メニュー・定期実行
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('📷 Instagram')
    .addItem('Webアプリを開く', 'openWebApp')
    .addItem('今すぐ反映（写真の入れ替え・キャプション作成）', 'runNowFromMenu')
    .addSeparator()
    .addItem('実行の記録を開く（GitHub）', 'openRuns')
    .addToUi();
}

function runNowFromMenu() {
  try {
    dispatch_();
    SpreadsheetApp.getActive().toast('反映を始めました。2〜3分後にシートを開き直すと新しい内容になります。', '📷 Instagram', 8);
  } catch (e) {
    SpreadsheetApp.getUi().alert('実行できませんでした\n\n' + e.message);
  }
}

function runOnSchedule() {
  dispatch_();
}

function setup() {
  if (!PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN')) {
    throw new Error('スクリプト プロパティに GITHUB_TOKEN が入っていません');
  }
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'runOnSchedule')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('runOnSchedule').timeBased().everyMinutes(INTERVAL_MINUTES).create();
  dispatch_();
  Logger.log('設定できました。' + INTERVAL_MINUTES + '分ごとに実行します。');
}

function openWebApp() {
  const url = ScriptApp.getService().getUrl();
  if (!url) {
    SpreadsheetApp.getUi().alert('Webアプリがまだ公開されていません（「デプロイ」→「新しいデプロイ」）');
    return;
  }
  showLink_(url, 'Webアプリを開く', 'Instagram 投稿管理');
}

function openRuns() {
  showLink_('https://github.com/' + REPO + '/actions/workflows/' + WORKFLOW, 'GitHubの実行の記録を開く', '実行の記録');
}

function showLink_(url, text, title) {
  const html = HtmlService.createHtmlOutput(
    '<p style="font-family:sans-serif"><a href="' + url + '" target="_blank" onclick="google.script.host.close()">' + text + '</a></p>')
    .setWidth(320).setHeight(80);
  SpreadsheetApp.getUi().showModelessDialog(html, title);
}

// ------------------------------------------------------------ GitHub
function github_(path, options) {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('スクリプト プロパティに GITHUB_TOKEN が入っていません');
  const opts = Object.assign({
    headers: {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
    },
    muteHttpExceptions: true,
  }, options || {});
  const res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + path, opts);
  const code = res.getResponseCode();
  if (code === 401) throw new Error('GitHubの鍵が無効か期限切れです。鍵を作り直してスクリプト プロパティに入れ直してください');
  if (code === 403 || code === 404) throw new Error('GitHubの鍵に権限がありません（リポジトリと「Actions：読み取りと書き込み」を確認）');
  if (code >= 300) throw new Error('GitHubからの応答: ' + code + ' ' + res.getContentText().slice(0, 200));
  return res.getContentText() ? JSON.parse(res.getContentText()) : null;
}

function dispatch_() {
  github_('/actions/workflows/' + WORKFLOW + '/dispatches', {
    method: 'post', contentType: 'application/json', payload: JSON.stringify({ ref: BRANCH }),
  });
}

// ------------------------------------------------------------ 担当者と記録
function userEmail_() {
  return String(Session.getActiveUser().getEmail() || '').toLowerCase();
}

function canEdit_() {
  const me = userEmail_();
  if (!me) return false;
  if (me === String(Session.getEffectiveUser().getEmail()).toLowerCase()) return true;
  const sh = SpreadsheetApp.getActive().getSheetByName(TAB_MEMBERS);
  if (!sh) return false;
  const entries = sh.getRange('A2:A').getDisplayValues().map(r => String(r[0]).trim().toLowerCase()).filter(Boolean);
  if (entries.indexOf(me) >= 0) return true;
  for (const e of entries) {
    try {
      if (GroupsApp.getGroupByEmail(e).hasUser(me)) return true;
    } catch (err) { /* グループでない・見られない */ }
  }
  return false;
}

function requireEditor_() {
  if (!canEdit_()) throw new Error('修正・承認の権限がありません。管理者に「Webアプリの担当者」タブへの追加を依頼してください');
}

function log_(postId, action, detail) {
  const ss = SpreadsheetApp.getActive();
  let sh = ss.getSheetByName(TAB_LOG);
  if (!sh) {
    sh = ss.insertSheet(TAB_LOG);
    sh.appendRow(['日時', '操作した人', '投稿（管理ID）', '操作', '内容']);
    sh.setFrozenRows(1);
  }
  sh.appendRow([new Date(), userEmail_(), postId, action, String(detail || '').slice(0, 500)]);
}

// ------------------------------------------------------------ Webアプリ
function doGet() {
  return HtmlService.createHtmlOutputFromFile('index')
    .setTitle('Instagram 投稿管理')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

function table_(name) {
  const sh = SpreadsheetApp.getActive().getSheetByName(name);
  if (!sh) return null;
  const rng = sh.getDataRange();
  const values = rng.getDisplayValues();
  const formulas = rng.getFormulas();
  const col = {};
  (values[0] || []).forEach((h, i) => { if (h) col[String(h).trim()] = i; });
  return { sh, values, formulas, col };
}

function imageUrl_(formula) {
  const m = String(formula || '').match(/IMAGE\(\s*"([^"]+)"/i);
  return m ? m[1] : '';
}

function idFromLabel_(label) {
  const m = String(label || '').match(/[（(]\s*([A-Z]-[0-9a-f]{6,})\s*[）)]\s*$/);
  return m ? m[1] : '';
}

/** 画面に出すデータをまとめて返す */
function getData() {
  const t = table_(TAB_POSTS);
  const c = t.col;
  const get = (row, name) => (c[name] === undefined ? '' : row[c[name]]);

  // 「写真の入れ替え」タブ：スライドと入れ替え候補
  const slidesByPost = {};
  const candidates = [];
  const s = table_(TAB_SLIDES);
  if (s) {
    for (let r = 1; r < s.values.length; r++) {
      const v = s.values[r], f = s.formulas[r];
      const postId = v[8], assetId = v[9];
      if (postId && assetId) {
        (slidesByPost[postId] = slidesByPost[postId] || []).push({
          assetId: assetId, url: imageUrl_(f[3]), desc: v[4].replace(/^【表紙】/, ''),
        });
      }
      const label = v[12];
      if (label) candidates.push({ id: idFromLabel_(label), label: label.replace(/（[^（]*）$/, ''), thumb: imageUrl_(f[11]) });
    }
  }

  const posts = [];
  for (let r = 1; r < t.values.length; r++) {
    const row = t.values[r];
    const id = get(row, '管理ID');
    const date = get(row, '投稿日時');
    if (!id && !date) continue;
    const status = get(row, 'ステータス');
    const url = get(row, '投稿URL');
    posts.push({
      id: id, date: date, cover: get(row, '表紙の文字'), caption: get(row, 'キャプション'),
      approved: String(get(row, '承認')).toUpperCase() === 'TRUE', status: status,
      memo: get(row, '企画メモ'), note: get(row, 'エラー・備考'), url: url, postedAt: get(row, '投稿した日時'),
      posted: status === ST_POSTED || !!url,
      preview: c['プレビュー（全スライド）'] === undefined ? '' : imageUrl_(t.formulas[r][c['プレビュー（全スライド）']]),
      slides: slidesByPost[id] || [],
    });
  }
  posts.sort((a, b) => String(a.date).localeCompare(String(b.date)));
  return { posts: posts, candidates: candidates, user: userEmail_(), canEdit: canEdit_() };
}

function postRow_(id) {
  const t = table_(TAB_POSTS);
  const idCol = t.col['管理ID'];
  for (let r = 1; r < t.values.length; r++) {
    if (t.values[r][idCol] === id) return { t: t, row: r + 1 };
  }
  throw new Error('投稿が見つかりません（行が消された可能性があります）');
}

function setPostCell_(id, name, value) {
  const p = postRow_(id);
  if (p.t.col[name] === undefined) throw new Error('「' + name + '」の列が見つかりません');
  const cell = p.t.sh.getRange(p.row, p.t.col[name] + 1);
  if (typeof value === 'string' && /^[=+\-@]/.test(value)) value = "'" + value;  // 数式として扱われないように
  cell.setValue(value);
}

function setApproved(id, approved) {
  requireEditor_();
  setPostCell_(id, '承認', !!approved);
  log_(id, approved ? '承認' : '承認を取り消し', '');
  return getData();
}

function saveCaption(id, caption) {
  requireEditor_();
  setPostCell_(id, 'キャプション', String(caption || ''));
  log_(id, 'キャプションを修正', caption);
  return getData();
}

/** キャプションを空にする → 次の実行でAIが書き直す */
function regenerateCaption(id) {
  requireEditor_();
  log_(id, 'キャプションをAIで書き直し', '');
  setPostCell_(id, 'キャプション', '');
  setPostCell_(id, '承認', false);
  dispatch_();
  return getData();
}

function saveCover(id, cover) {
  requireEditor_();
  setPostCell_(id, '表紙の文字', String(cover || ''));
  log_(id, '表紙の文字を修正', cover);
  dispatch_();
  return getData();
}

/** スライドの変更を「写真の入れ替え」タブに書き、すぐに反映を始める。
 *  edits: [{assetId, order, remove, auto, pick}]  pick は候補の素材ID */
function saveSlideEdits(id, edits) {
  requireEditor_();
  const s = table_(TAB_SLIDES);
  if (!s) throw new Error('「写真の入れ替え」タブがありません');
  const labels = {};
  for (let r = 1; r < s.values.length; r++) {
    const label = s.values[r][12];
    if (label) labels[idFromLabel_(label)] = label;
  }
  const byAsset = {};
  edits.forEach(e => { byAsset[e.assetId] = e; });
  let changed = 0;
  for (let r = 1; r < s.values.length; r++) {
    const v = s.values[r];
    if (v[8] !== id || !byAsset[v[9]]) continue;
    const e = byAsset[v[9]];
    const pick = e.pick ? (labels[e.pick] || ('（' + e.pick + '）')) : '';
    s.sh.getRange(r + 1, 3).setValue(e.order);
    s.sh.getRange(r + 1, 6, 1, 3).setValues([[!!e.remove, !!e.auto && !pick, pick]]);
    changed++;
  }
  if (!changed) throw new Error('スライドの行が見つかりませんでした。「最新にする」を押してからやり直してください');
  SpreadsheetApp.flush();
  log_(id, '写真を変更', edits.map(e => e.assetId + (e.remove ? ' 外す' : e.pick ? ' → ' + e.pick : e.auto ? ' おまかせ' : '') + ' 順番' + e.order).join(' / '));
  dispatch_();
  return true;
}

function runNow() {
  requireEditor_();
  dispatch_();
  return true;
}

/** 最新の実行の状態（反映中かどうか） */
function getRunStatus() {
  const res = github_('/actions/workflows/' + WORKFLOW + '/runs?per_page=1');
  const run = (res && res.workflow_runs && res.workflow_runs[0]) || null;
  if (!run) return null;
  return { status: run.status, conclusion: run.conclusion, created: run.created_at, url: run.html_url };
}
