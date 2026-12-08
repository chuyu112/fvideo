#!/usr/bin/env python3
"""Review the original and cleaned jadeite images on the local machine."""

from __future__ import annotations

import json
from contextlib import suppress
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import urlsplit

try:
    from .clean_showcase_images_flova import (
        DEFAULT_PILOT_IDS,
        REASONS,
        REVIEWABLE,
        ROOT,
        WORK_DIR,
        atomic_json,
        current_output,
        inspect_image,
        load_items,
        read_json,
    )
except ImportError:
    from clean_showcase_images_flova import (
        DEFAULT_PILOT_IDS,
        REASONS,
        REVIEWABLE,
        ROOT,
        WORK_DIR,
        atomic_json,
        current_output,
        inspect_image,
        load_items,
        read_json,
    )

HOST = "127.0.0.1"
PORT = 18770
HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>翡翠货品图验收</title>
<style>
:root{color-scheme:dark;font:15px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;
  color:#f3f1e9;background:#111513;--muted:#b1bcb4;--edge:#344139;--card:#1a211d;--green:#b7e4bc}
*{box-sizing:border-box}body{margin:0;padding:24px;max-width:1440px;margin-inline:auto}
header,.toolbar,.actions,.reading{display:flex;flex-wrap:wrap;align-items:center;gap:12px}
header{justify-content:space-between;margin-bottom:22px}h1{font-size:24px;margin:0;font-weight:640}
h2{font-size:18px;margin:0;font-weight:590}.sub{margin:5px 0 0;color:var(--muted)}
button,select{font:inherit;color:inherit;background:var(--card);border:1px solid var(--edge);
  border-radius:8px;padding:9px 13px}button:not(:disabled){cursor:pointer}
button:not(:disabled):hover,select:hover{border-color:var(--green)}
button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--green);outline-offset:3px}
button:disabled{opacity:.42}.reading{margin:16px 0 12px}.reading p{margin:0}
#status{margin-left:auto;color:var(--green)}#qa{color:var(--muted)}
.views{display:grid;grid-template-columns:.82fr 1.18fr;gap:14px}
figure{min-width:0;margin:0;background:var(--card);border:1px solid var(--edge);border-radius:12px;overflow:hidden}
figcaption{display:flex;justify-content:space-between;gap:8px;padding:12px 14px}
figcaption span+span{font-variant-numeric:tabular-nums;color:var(--muted)}
.image-box{display:grid;place-items:center;background:#090d0b;height:clamp(260px,59vh,720px)}
.image-box img{display:block;width:100%;height:100%;object-fit:contain}.image-box [hidden]{display:none}
.actions{margin-top:14px}.pass{background:var(--green);color:#112418;border-color:var(--green)}
.redo{border-color:#ad806e}fieldset{margin:14px 0 0;padding:10px 12px;border:1px solid var(--edge);border-radius:8px}
fieldset label{display:inline-flex;gap:5px;margin:3px 12px 3px 0;color:var(--muted)}
output{color:var(--muted);overflow-wrap:anywhere}kbd{font:inherit;opacity:.7;margin-left:8px}
@media(max-width:700px){body{padding:14px}.views{grid-template-columns:1fr}.image-box{height:42vh}}
</style>
</head>
<body>
<header>
  <div><h1>翡翠货品图验收</h1><p id="progress" class="sub">读取本地清单</p></div>
  <button id="export">复制待重洗命令</button>
</header>
<div class="toolbar">
  <button id="prev" aria-label="上一张">←</button>
  <select id="picker" aria-label="选择货品图"></select>
  <button id="next" aria-label="下一张">→</button>
</div>
<div class="reading"><h2 id="title"></h2><p id="qa"></p><p id="status" role="status"></p></div>
<section class="views" aria-label="原图与清洗结果">
  <figure><figcaption><span id="sourceLabel">原图</span><span id="originalSize"></span></figcaption>
    <div class="image-box"><img id="original" alt="清洗前的货品图"></div></figure>
  <figure><figcaption><span id="outputLabel">Seedream 5.5 清洗图</span><span id="cleanedSize"></span></figcaption>
    <div class="image-box"><img id="cleaned" alt="清洗后的货品图"><span id="placeholder">等待清洗结果</span></div>
  </figure>
</section>
<div class="actions">
  <button id="pass" class="pass">通过 <kbd>Y</kbd></button>
  <button id="redo" class="redo">需重洗 <kbd>R</kbd></button>
  <output id="feedback" aria-live="polite"></output>
</div>
<fieldset id="reasonBox"><legend>重洗原因</legend></fieldset>
<script>
const $=id=>document.getElementById(id);
let rows=[], reasons=[], index=0, saving=false;
function render() {
  const row=rows[index];
  if(!row)return;
  $('picker').value=row.id;
  $('prev').disabled=index===0;
  $('next').disabled=index===rows.length-1;
  $('title').textContent=row.id+' · '+row.title;
  $('sourceLabel').textContent=row.is_design?'造型参考':'原图';
  $('outputLabel').textContent=row.is_design?'Seedream 5.5 设计图':'Seedream 5.5 清洗图';
  $('originalSize').textContent=row.original_size;
  $('cleanedSize').textContent=row.cleaned_size||'';
  const qa=row.qa ? '独立质检 '+row.qa.score+'/10 '+row.qa.blocking_issues.join(' · ') : '';
  $('qa').textContent=[qa,row.visual_note].filter(Boolean).join(' · ');
  $('status').textContent=row.decision?.status==='PASS'?'已通过':row.decision?.status==='REDO'?'待重洗':'';
  $('original').src='/image/'+row.id+'/original';
  $('cleaned').hidden=!row.ready;
  if(row.ready)$('cleaned').src='/image/'+row.id+'/cleaned?v='+row.version;
  else $('cleaned').removeAttribute('src');
  $('placeholder').hidden=row.ready;
  $('placeholder').textContent=row.error||'等待清洗结果';
  $('pass').disabled=$('redo').disabled=$('reasonBox').disabled=!row.ready||saving;
  for(const input of $('reasonBox').querySelectorAll('input')){
    input.checked=row.decision?.reasons?.includes(input.value)||false;
  }
  const ready=rows.filter(r=>r.ready).length;
  const pass=rows.filter(r=>r.decision?.status==='PASS').length;
  const redo=rows.filter(r=>r.decision?.status==='REDO').length;
  $('progress').textContent='已生成 '+ready+' · 已通过 '+pass+' · 待重洗 '+redo;
  $('export').disabled=redo===0;
}
function go(delta) {
  if(saving)return;
  index=Math.max(0,Math.min(rows.length-1,index+delta));
  render();
}
async function decide(status) {
  const row=rows[index];
  if(!row?.ready||saving)return;
  const checked=[...$('reasonBox').querySelectorAll('input:checked')].map(input=>input.value);
  saving=true;
  $('pass').disabled=$('redo').disabled=$('reasonBox').disabled=true;
  try {
    const response=await fetch('/decision',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:row.id,status,reasons:status==='REDO'?checked:[],output_sha256:row.version})});
    if(!response.ok)throw Error('保存失败。若图片已更新，请刷新页面。');
    row.decision=await response.json();
    $('feedback').textContent=row.id+' 已保存';
    if(index<rows.length-1)index++;
  } catch(error) {$('feedback').textContent=error.message}
  finally{saving=false;render()}
}
$('prev').onclick=()=>go(-1);
$('next').onclick=()=>go(1);
$('picker').onchange=event=>{if(!saving)index=rows.findIndex(row=>row.id===event.target.value);render()};
$('pass').onclick=()=>decide('PASS');
$('redo').onclick=()=>decide('REDO');
$('export').onclick=async()=>{
  const ids=rows.filter(row=>row.decision?.status==='REDO').map(row=>row.id).join(',');
  const command='.venv-platform/bin/python scripts/clean_showcase_images_flova.py '
    +'--mode ids --ids '+ids+' --force-rerun';
  try{await navigator.clipboard.writeText(command);$('feedback').textContent='已复制 '+ids}
  catch{$('feedback').textContent=command}
};
window.addEventListener('keydown',event=>{
  if(event.ctrlKey||event.altKey||event.metaKey||event.repeat||event.target.matches('select'))return;
  const handlers={ArrowLeft:()=>go(-1),ArrowRight:()=>go(1),y:()=>decide('PASS'),r:()=>decide('REDO')};
  const handler=handlers[event.key]||handlers[event.key.toLowerCase()];
  if(handler){event.preventDefault();handler()}
});
fetch('/catalog').then(response=>{
  if(!response.ok)throw Error('无法读取本地清单');
  return response.json();
}).then(data=>{
  rows=data.rows;reasons=data.reasons;
  $('picker').replaceChildren(...rows.map(row=>new Option(row.id+' · '+row.title,row.id)));
  for(const reason of reasons){
    const label=document.createElement('label'), input=document.createElement('input');
    input.type='checkbox';input.value=reason;label.append(input,reason);$('reasonBox').append(label);
  }
  const selected=new URLSearchParams(window.location.search).get('id');
  const requested=rows.findIndex(row=>row.id===selected);
  const ready=rows.findIndex(row=>row.ready&&!row.decision);
  if(requested>=0)index=requested;
  else if(ready>=0)index=ready;
  render();
}).catch(error=>{$('feedback').textContent=error.message});
</script>
</body>
</html>
"""


class ReviewServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__((HOST, PORT), Handler)
        items = load_items(ROOT)
        self.items = {id_: items[id_] for id_ in dict.fromkeys((*DEFAULT_PILOT_IDS, *items))}
        self.source_sizes = {}
        self.decisions_path = ROOT / WORK_DIR / "review_decisions.json"
        self.manifest_path = ROOT / WORK_DIR / "manifest.json"
        self.write_lock = Lock()

    def records(self) -> dict:
        return read_json(self.manifest_path, {}).get("items", {})

    def catalog(self) -> dict:
        records = self.records()
        decisions = read_json(self.decisions_path, {})
        rows = []
        for item in self.items.values():
            record = records.get(item.id, {})
            if not record and item.id not in DEFAULT_PILOT_IDS:
                continue
            ready = record.get("status") in REVIEWABLE and current_output(item, record)
            decision = decisions.get(item.id)
            if decision and (not ready or decision.get("output_sha256") != record["output_sha256"]):
                decision = None
            if item.id not in self.source_sizes:
                self.source_sizes[item.id] = "×".join(map(str, inspect_image(item.source)))
            rows.append(
                {
                    "id": item.id,
                    "title": item.title,
                    "is_design": item.is_design,
                    "ready": ready,
                    "original_size": self.source_sizes[item.id],
                    "cleaned_size": f"{record['width']}×{record['height']} · 4:3" if ready else None,
                    "version": record.get("output_sha256"),
                    "qa": record.get("qa_result"),
                    "error": record.get("error"),
                    "visual_note": record.get("visual_note"),
                    "decision": decision,
                }
            )
        return {"rows": rows, "reasons": REASONS}


class Handler(BaseHTTPRequestHandler):
    server: ReviewServer

    def log_message(self, *args):
        pass

    def local(self) -> bool:
        return self.headers.get("Host") in {f"{HOST}:{PORT}", f"localhost:{PORT}"}

    def send(self, body: bytes, content_type: str, status=HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        with suppress(ConnectionError):
            self.wfile.write(body)

    def send_json(self, data: dict) -> None:
        self.send(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if not self.local():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        path = urlsplit(self.path).path
        if path == "/":
            self.send(HTML.encode(), "text/html; charset=utf-8")
            return
        if path == "/catalog":
            self.send_json(self.server.catalog())
            return
        parts = path.split("/")
        if len(parts) == 4 and parts[1] == "image" and (item := self.server.items.get(parts[2])):
            if parts[3] == "original":
                content_type = "image/png" if item.source.suffix.lower() == ".png" else "image/jpeg"
                self.send(item.source.read_bytes(), content_type)
                return
            record = self.server.records().get(item.id, {})
            if parts[3] == "cleaned" and current_output(item, record):
                self.send(item.output.read_bytes(), "image/png")
                return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if (
            not self.local()
            or self.path != "/decision"
            or self.headers.get("Origin") != f"http://{self.headers.get('Host')}"
            or self.headers.get_content_type() != "application/json"
        ):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            item = self.server.items[body["id"]]
            status = body["status"]
            reasons = body["reasons"]
            if (
                status not in {"PASS", "REDO"}
                or not isinstance(reasons, list)
                or any(reason not in REASONS for reason in reasons)
                or (status == "PASS" and reasons)
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        with self.server.write_lock:
            record = self.server.records().get(item.id, {})
            if not current_output(item, record) or body.get("output_sha256") != record["output_sha256"]:
                self.send_error(HTTPStatus.CONFLICT)
                return
            decisions = read_json(self.server.decisions_path, {})
            decision = {
                "status": status,
                "reasons": list(dict.fromkeys(reasons)),
                "output_sha256": record["output_sha256"],
                "updated_at": datetime.now(UTC).isoformat(),
            }
            decisions[item.id] = decision
            atomic_json(self.server.decisions_path, decisions)
        self.send_json(decision)


def main() -> None:
    with ReviewServer() as server:
        print(f"货品图验收页 http://{HOST}:{PORT}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
