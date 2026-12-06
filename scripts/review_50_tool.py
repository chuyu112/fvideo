#!/usr/bin/env python3
# ruff: noqa: E501
"""
Minimal local Yes/No review tool for the 50 curated jadeite product showcase frames.

Serves http://127.0.0.1:18769:
- Click 「是（保留）」 or 「否（不要）」 (or press → / Y vs ← / N) -> auto-saves to disk & jumps to next frame.
- Persists every decision immediately to `assets_library/product_showcase_review_50/review_decisions.json`.
"""

from __future__ import annotations

import json
import mimetypes
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

REVIEW_DIR = Path(__file__).resolve().parent.parent / "assets_library" / "product_showcase_review_50"
INDEX_FILE = REVIEW_DIR / "index.json"
DECISIONS_FILE = REVIEW_DIR / "review_decisions.json"
HOST = "127.0.0.1"
PORT = 18769

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>货品展示图 50 选审图工具 · 拾花集</title>
<style>
  :root {
    --bg: #0f1115;
    --card: #171a21;
    --border: #262b36;
    --text: #f3f5f8;
    --muted: #9aa3b2;
    --yes: #10b981;
    --yes-hover: #059669;
    --no: #ef4444;
    --no-hover: #dc2626;
    --accent: #f59e0b;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 16px 20px 24px;
    user-select: none;
  }
  .topbar {
    width: 100%;
    max-width: 900px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
  }
  .title { font-size: 16px; font-weight: 600; letter-spacing: 0.2px; }
  .stats { display: flex; gap: 10px; font-size: 13px; color: var(--muted); align-items: center; }
  .pill {
    padding: 4px 10px;
    border-radius: 999px;
    background: var(--card);
    border: 1px solid var(--border);
    font-variant-numeric: tabular-nums;
  }
  .pill.yes { color: #34d399; border-color: rgba(16,185,129,0.35); }
  .pill.no { color: #f87171; border-color: rgba(239,68,68,0.35); }
  .progress-wrap {
    width: 100%;
    max-width: 900px;
    height: 6px;
    background: #1f2430;
    border-radius: 999px;
    overflow: hidden;
    margin-bottom: 16px;
  }
  .progress-bar {
    height: 100%;
    width: 0%;
    background: linear-gradient(90deg, #10b981, #34d399);
    transition: width 0.2s ease;
  }
  .stage {
    width: 100%;
    max-width: 900px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 18px;
    padding: 18px 22px 22px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 14px;
  }
  .meta {
    width: 100%;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    font-weight: 600;
  }
  .num-tag {
    background: var(--accent);
    color: #111;
    padding: 2px 10px;
    border-radius: 8px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
  }
  .cat-tag {
    background: #232836;
    color: #cbd5e1;
    padding: 3px 10px;
    border-radius: 8px;
    font-size: 12px;
  }
  .desc { color: var(--muted); font-size: 13px; }
  .img-box {
    position: relative;
    width: 100%;
    max-width: 390px;
    height: min(62vh, 620px);
    background: #090a0d;
    border-radius: 14px;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid #232836;
  }
  .img-box img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
    display: block;
  }
  .status-stamp {
    position: absolute;
    top: 12px;
    right: 12px;
    padding: 4px 10px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 700;
    display: none;
  }
  .status-stamp.yes { display: block; background: rgba(16,185,129,0.92); color: #052e16; }
  .status-stamp.no { display: block; background: rgba(239,68,68,0.92); color: #fff; }
  .actions {
    width: 100%;
    max-width: 460px;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    margin-top: 4px;
  }
  button {
    border: none;
    border-radius: 14px;
    cursor: pointer;
    font-family: inherit;
    transition: transform 0.08s ease, background 0.15s ease, opacity 0.15s ease;
  }
  button:active { transform: scale(0.97); }
  .btn-no {
    background: var(--no);
    color: #fff;
    padding: 18px 20px;
    font-size: 20px;
    font-weight: 700;
    box-shadow: 0 8px 24px rgba(239,68,68,0.22);
  }
  .btn-no:hover { background: var(--no-hover); }
  .btn-yes {
    background: var(--yes);
    color: #032217;
    padding: 18px 20px;
    font-size: 20px;
    font-weight: 700;
    box-shadow: 0 8px 24px rgba(16,185,129,0.25);
  }
  .btn-yes:hover { background: var(--yes-hover); color: #fff; }
  .sub-actions {
    display: flex;
    gap: 10px;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    margin-top: 2px;
  }
  .btn-ghost {
    background: #222733;
    color: #cbd5e1;
    padding: 8px 14px;
    font-size: 13px;
    border-radius: 10px;
  }
  .btn-ghost:hover { background: #2d3444; color: #fff; }
  .hint { font-size: 12px; color: var(--muted); }
  .saved-toast {
    font-size: 12px;
    color: #34d399;
    min-height: 16px;
  }
  .grid-view {
    width: 100%;
    max-width: 900px;
    display: none;
    grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
    gap: 10px;
    margin-top: 12px;
  }
  .grid-view.open { display: grid; }
  .thumb {
    position: relative;
    background: #14171e;
    border: 2px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    cursor: pointer;
    aspect-ratio: 9 / 16;
  }
  .thumb.dec-yes { border-color: var(--yes); }
  .thumb.dec-no { border-color: var(--no); opacity: 0.45; }
  .thumb.current { box-shadow: 0 0 0 2px var(--accent); }
  .thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .thumb .tlabel {
    position: absolute;
    top: 4px; left: 4px;
    background: rgba(0,0,0,0.8);
    color: #fde047;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 6px;
  }
  .thumb .tmark {
    position: absolute;
    bottom: 4px; right: 4px;
    font-size: 13px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 6px;
  }
  .thumb.dec-yes .tmark { background: var(--yes); color: #052e16; }
  .thumb.dec-no .tmark { background: var(--no); color: #fff; }
  .done-panel {
    display: none;
    width: 100%;
    text-align: center;
    padding: 20px 10px;
  }
  .done-panel.open { display: block; }
  .done-panel h2 { font-size: 22px; margin-bottom: 10px; color: #34d399; }
  .done-panel p { color: var(--muted); font-size: 14px; margin-bottom: 16px; line-height: 1.6; }
  .code-box {
    background: #0d1016;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 14px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 13px;
    color: #e2e8f0;
    word-break: break-all;
    margin-bottom: 14px;
  }
</style>
</head>
<body>
  <div class="topbar">
    <div class="title">拾花集 · 货品展示抽帧 50 选审图</div>
    <div class="stats">
      <span class="pill yes">是：<b id="cnt-yes">0</b></span>
      <span class="pill no">否：<b id="cnt-no">0</b></span>
      <span class="pill">进度：<b id="cnt-done">0</b> / <b id="cnt-total">50</b></span>
    </div>
  </div>
  <div class="progress-wrap"><div class="progress-bar" id="pbar"></div></div>

  <div class="stage" id="card-stage">
    <div class="meta">
      <div class="badge">
        <span class="num-tag" id="item-num">#01</span>
        <span class="cat-tag" id="item-cat">-</span>
      </div>
      <div class="desc" id="item-desc">加载中...</div>
    </div>

    <div class="img-box">
      <img id="item-img" src="" alt="preview" />
      <div class="status-stamp" id="status-stamp"></div>
    </div>

    <div class="actions">
      <button class="btn-no" id="btn-no" onclick="decide(false)">✕ 否（不要）</button>
      <button class="btn-yes" id="btn-yes" onclick="decide(true)">✓ 是（保留）</button>
    </div>

    <div class="sub-actions">
      <button class="btn-ghost" onclick="goPrev()">← 上一张</button>
      <button class="btn-ghost" onclick="goNextUnreviewed()">跳到下一张未审</button>
      <button class="btn-ghost" onclick="toggleGrid()">总览 / 改选</button>
      <button class="btn-ghost" onclick="showDone()">查看结果</button>
    </div>
    <div class="hint">快捷键：<b>→ / Y / Enter</b> = 是（保留） · <b>← / N</b> = 否（不要） · <b>Z / Backspace</b> = 上一张</div>
    <div class="saved-toast" id="toast"></div>

    <div class="done-panel" id="done-panel">
      <h2>✓ 审核结果已自动落盘保存</h2>
      <p>
        已自动写入 <code>assets_library/product_showcase_review_50/review_decisions.json</code>。<br/>
        回到对话框跟我说一句 <b>「审完了」</b>，我就立刻把你选「是」的图反推成可复用的模板提示词库！
      </p>
      <div class="code-box" id="approved-list"></div>
      <div class="sub-actions">
        <button class="btn-yes" style="padding:10px 18px;font-size:14px;" onclick="copyApproved()">复制已选编号</button>
        <button class="btn-ghost" onclick="closeDone()">继续微调</button>
        <button class="btn-ghost" onclick="toggleGrid()">总览所有 50 张</button>
      </div>
    </div>
  </div>

  <div class="grid-view" id="grid-view"></div>

<script>
let items = [];
let decisions = {};
let idx = 0;

async function init() {
  const res = await fetch('/api/state');
  const data = await res.json();
  items = data.items || [];
  decisions = data.decisions || {};
  document.getElementById('cnt-total').textContent = items.length;
  // Jump to first unreviewed item
  const firstUn = items.findIndex(it => !(it.num in decisions));
  idx = firstUn >= 0 ? firstUn : 0;
  render();
  if (firstUn < 0 && items.length > 0) showDone();
}

function updateStats() {
  let yes = 0, no = 0;
  for (const it of items) {
    if (decisions[it.num] === true) yes++;
    else if (decisions[it.num] === false) no++;
  }
  const done = yes + no;
  document.getElementById('cnt-yes').textContent = yes;
  document.getElementById('cnt-no').textContent = no;
  document.getElementById('cnt-done').textContent = done;
  document.getElementById('pbar').style.width = (items.length ? (done * 100 / items.length) : 0) + '%';
}

function render() {
  updateStats();
  if (!items.length) return;
  const it = items[idx];
  document.getElementById('item-num').textContent = `#${it.num} / ${items.length}`;
  document.getElementById('item-cat').textContent = it.category;
  document.getElementById('item-desc').textContent = it.desc;
  document.getElementById('item-img').src = `/images/${encodeURIComponent(it.filename)}`;
  const stamp = document.getElementById('status-stamp');
  if (decisions[it.num] === true) {
    stamp.textContent = '已选：是 ✓';
    stamp.className = 'status-stamp yes';
  } else if (decisions[it.num] === false) {
    stamp.textContent = '已选：否 ✕';
    stamp.className = 'status-stamp no';
  } else {
    stamp.className = 'status-stamp';
  }
  // Preload next image for zero-latency click
  if (idx + 1 < items.length) {
    const pre = new Image();
    pre.src = `/images/${encodeURIComponent(items[idx + 1].filename)}`;
  }
  if (document.getElementById('grid-view').classList.contains('open')) renderGrid();
}

async function decide(val) {
  if (!items.length) return;
  closeDone();
  const it = items[idx];
  decisions[it.num] = val;
  // Save immediately to disk
  fetch('/api/decision', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ num: it.num, approved: val }),
  }).then(() => {
    document.getElementById('toast').textContent = `已自动保存 #${it.num} → ${val ? '是（保留）' : '否（不要）'}`;
  }).catch(() => {});

  // Advance to next frame automatically
  if (idx + 1 < items.length) {
    idx++;
    render();
  } else {
    render();
    showDone();
  }
}

function goPrev() {
  closeDone();
  if (idx > 0) { idx--; render(); }
}

function goNextUnreviewed() {
  closeDone();
  for (let off = 1; off <= items.length; off++) {
    const cand = (idx + off) % items.length;
    if (!(items[cand].num in decisions)) {
      idx = cand;
      render();
      return;
    }
  }
  showDone();
}

function showDone() {
  const approved = items.filter(it => decisions[it.num] === true).map(it => it.num);
  const rejected = items.filter(it => decisions[it.num] === false).map(it => it.num);
  document.getElementById('approved-list').textContent =
    `保留（${approved.length}张）：${approved.join(', ') || '暂无'}\n不要（${rejected.length}张）：${rejected.join(', ') || '暂无'}`;
  document.getElementById('done-panel').classList.add('open');
}

function closeDone() {
  document.getElementById('done-panel').classList.remove('open');
}

function copyApproved() {
  const approved = items.filter(it => decisions[it.num] === true).map(it => it.num);
  navigator.clipboard.writeText(`审完了，保留：${approved.join(', ')}`);
  document.getElementById('toast').textContent = '已复制已选编号到剪贴板';
}

function toggleGrid() {
  const g = document.getElementById('grid-view');
  g.classList.toggle('open');
  if (g.classList.contains('open')) renderGrid();
}

function renderGrid() {
  const g = document.getElementById('grid-view');
  g.innerHTML = items.map((it, i) => {
    const d = decisions[it.num];
    const cls = d === true ? 'dec-yes' : (d === false ? 'dec-no' : '');
    const cur = i === idx ? 'current' : '';
    const mark = d === true ? '是' : (d === false ? '否' : '');
    return `<div class="thumb ${cls} ${cur}" onclick="jumpTo(${i})">
      <img src="/images/${encodeURIComponent(it.filename)}" loading="lazy" />
      <span class="tlabel">#${it.num}</span>
      ${mark ? `<span class="tmark">${mark}</span>` : ''}
    </div>`;
  }).join('');
}

function jumpTo(i) {
  closeDone();
  idx = i;
  render();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'ArrowRight' || e.key === 'y' || e.key === 'Y' || e.key === 'Enter') {
    e.preventDefault(); decide(true);
  } else if (e.key === 'ArrowLeft' || e.key === 'n' || e.key === 'N') {
    e.preventDefault(); decide(false);
  } else if (e.key === 'z' || e.key === 'Z' || e.key === 'Backspace') {
    e.preventDefault(); goPrev();
  }
});

init();
</script>
</body>
</html>
"""


def _load_items() -> list[dict]:
    raw = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    out = []
    for r in raw:
        fp = Path(r["file_path"])
        out.append(
            {
                "num": r["num"],
                "cid": r["cid"],
                "category": r["category"],
                "desc": r["desc"],
                "filename": fp.name,
                "source_folder": r.get("source_folder", ""),
            }
        )
    return out


def _load_decisions() -> dict[str, bool]:
    if not DECISIONS_FILE.is_file():
        return {}
    try:
        data = json.loads(DECISIONS_FILE.read_text(encoding="utf-8"))
        return dict(data.get("decisions") or {})
    except Exception:
        return {}


def _save_decisions(decisions: dict[str, bool]) -> None:
    items = _load_items()
    approved = [it["num"] for it in items if decisions.get(it["num"]) is True]
    rejected = [it["num"] for it in items if decisions.get(it["num"]) is False]
    payload = {
        "updated_at": datetime.now(UTC).isoformat(),
        "total": len(items),
        "approved_count": len(approved),
        "rejected_count": len(rejected),
        "approved_nums": approved,
        "rejected_nums": rejected,
        "decisions": decisions,
    }
    tmp = DECISIONS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DECISIONS_FILE)


class ReviewHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return  # Keep logs silent

    def _send_json(self, obj: dict, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/state":
            self._send_json({"items": _load_items(), "decisions": _load_decisions()})
            return

        if parsed.path.startswith("/images/"):
            from urllib.parse import unquote

            fname = Path(unquote(parsed.path[len("/images/") :])).name
            fpath = REVIEW_DIR / fname
            if not fpath.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(fpath))
            data = fpath.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/decision":
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            req = json.loads(raw.decode("utf-8"))
            num = str(req.get("num") or "").strip()
            approved = bool(req.get("approved"))
            decisions = _load_decisions()
            if num:
                decisions[num] = approved
                _save_decisions(decisions)
            self._send_json({"ok": True, "num": num, "approved": approved})
            return
        self.send_error(HTTPStatus.NOT_FOUND)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), ReviewHandler)
    print(f"Review 50 tool running at http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
