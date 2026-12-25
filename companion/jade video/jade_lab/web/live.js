(() => {
'use strict';
const api=window.JadeHost;
const {h,svg,img,local,range,seconds,clock,request,toast,remixAction,msg}=api;
const $=(s,root=document)=>root.querySelector(s), $$=(s,root=document)=>[...root.querySelectorAll(s)];
const encoded=encodeURIComponent;
const time=t=>clock(t,true);
const percent=value=>Math.max(0,Math.min(100,Math.round(+value||0)));
const array=a=>Array.isArray(a)?a:[];
const tx=v=>Array.isArray(v)?v.filter(Boolean).join('\n'):String(v??'');
const list=new Map(), cache=new Map(), watchers=new Map(), memories=new Map();
const setup={file:null, id:'', url:'', linkNotice:null, deep:false, preference:null, sending:false, hint:''};
let mounted=null, previous='', latestJobs=0;
const stageNames={queued:'等待处理',frames:'抽帧识字',transcript:'口播转写',compare:'样本对照',gpt:'GPT 深拆',done:'分析完成',error:'分析未完成'};
const titles={review:'内容分析',diagnosis:'逐段复盘',segments:'原片分镜',timeline:'逐帧音轨',text:'口播字幕',compare:'样本对照',draft:'升级稿'};
const active=()=>mounted&&mounted.el.isConnected;
const selected=()=>active()?cache.get(mounted.id):null;
const completed=row=>row?.status==='done';
const badge=()=>api.liveCount(watchers.size+Number(setup.sending));
const defaultSample=()=>mounted?.cases.filter(c=>c.source==='library')||[];
const baselineLabel=()=>'96 条原片';
const statusText=row=>row.status==='error'?'未完成':completed(row)?(row.deep?'GPT 深拆':'本地完成'):`${percent(row.progress)}% · ${stageNames[row.stage]||'处理中'}`;
const routeTo=id=>'#live/'+encoded(id);
const showTitle=s=>s?.title||s?.id||'正在读取视频';
const viewButton=(key,label,ico='',extra='')=>`<button type="button" class="btn sm" data-lv="${key}" ${extra}>${ico?svg(ico,15):''}${h(label)}</button>`;
const seekButton=(n,label)=>`<button class="lv-seek" type="button" data-lv-time="${+n||0}">${svg('play',12)}${h(label||time(n))}</button>`;
const copyButton=key=>viewButton('copy','复制','copy',`data-copy="${key}"`);
const empty=(text,extra='')=>`<div class="lv-empty">${svg('film',23)}<strong>${h(text)}</strong>${extra?`<span>${h(extra)}</span>`:''}</div>`;
function mark(id,row,first=false){
  if(!id)return;
  if(first){
    const current=list.get(id)||{};
    list.delete(id);
    const prior=[...list];
    list.clear();list.set(id,{...current,...row});
    for(const [k,v] of prior.slice(0,29))list.set(k,v);
  }else list.set(id,{...list.get(id),...row});
  historyList();
}
function historyList(){
  if(!active())return;
  const holder=$('#lv-history');
  if(!holder)return;
  const scroll=holder.scrollTop;
  holder.innerHTML=[...list.values()].slice(0,30).map(item=>
    `<a href="${routeTo(item.id)}" ${mounted.id===item.id?'aria-current="true"':''} title="${h(item.title)}">
      <div>${img(item.cover,'',true)}</div>
      <span><strong>${h(showTitle(item))}</strong><small class="${completed(item)?'ok':item.status==='error'?'failed':'running'}">${h(statusText(item))}</small></span>
    </a>`).join('')||'<p class="note">处理过的视频会保存在这里。</p>';
  holder.scrollTop=scroll;
}
async function recent(){
  const seq=++latestJobs;
  try{
    const result=await request('/api/live');
    if(seq!==latestJobs)return;
    const rows=array(result.items);
    for(const row of rows){
      if(!row.id)continue;
      const prior=list.get(row.id);
      if(!prior||(prior.job===row.job&&(+row.version>+prior.version||row.status!==prior.status&&+row.version>=+prior.version))||
        (prior.job!==row.job&&row.created>prior.created))list.set(row.id,row);
      if(row.job&&row.status==='running'&&list.get(row.id)?.job===row.job)watch(row);
    }
    historyList();return true;
  }catch(err){
    if(active()&&!list.size)$('#lv-history').innerHTML=msg('未能读取最近记录。'+err.message,true);
  }
}

// Keep a single stream per task while switching pages. Poll when EventSource is not available.
function watch(job){
  const {id}=job,token=job.job;
  if(!token||!id||watchers.has(token))return;
  const state={id,token,version:-1,retries:0,serial:0};
  watchers.set(token,state);badge();
  const finish=()=>{
    clearTimeout(state.timer);clearTimeout(state.idle);state.stream?.close();
    watchers.delete(token);badge();
  };
  const current=()=>watchers.get(token)===state && list.get(id)?.job===token;
  const poll=async()=>{
    if(!current()){finish();return}
    state.stream?.close();clearTimeout(state.idle);
    try{
      const next=await request('/api/job/'+encoded(token));
      state.retries=0;event(next);
    }catch(err){
      if(++state.retries>=5){
        finish();
        if(list.get(id)?.job===token){
          mark(id,{status:'error',stage:'error',message:'连接中断，请重新读取。'+err.message});
          if(active()&&mounted.id===id)renderSnapshot();
        }
        return;
      }
    }
    if(current())state.timer=setTimeout(poll,900);
  };
  function fallback(){
    if(!current()){finish();return}
    if(state.polling)return;
    state.polling=true;poll();
  }
  function event(next){
    if(!current()){finish();return}
    if(!next||next.id&&next.id!==id)return;
    const end=next.status==='done'||next.status==='error';
    const version=+next.version||0;
    if(!end&&version<state.version)return;
    mark(id,{...next,id,job:token});
    if(active()&&mounted.id===id)progress();
    if(end||version>state.version){
      state.version=version;
      const serial=++state.serial;
      snapshot(id,token,()=>serial===state.serial && list.get(id)?.job===token,end);
    }
    if(end)finish();
    else if(!state.polling){clearTimeout(state.idle);state.idle=setTimeout(fallback,16000)}
  }
  if(window.EventSource){
    try{
      state.stream=new EventSource('/api/events/'+encoded(token));
      state.stream.onmessage=e=>{try{event(JSON.parse(e.data))}catch{fallback()}};
      state.stream.onerror=fallback;
      state.idle=setTimeout(fallback,4500);
    }catch{fallback()}
  }else fallback();
}
async function snapshot(id,job,valid=()=>true,final=false) {
  try{
    const s=await request('/api/live/'+encoded(id));
    if(!valid()||s.id!==id||job&&s.job&&s.job!==job)return false;
    const prev=cache.get(id);
    if(prev?.job===s.job&&+s.version<+prev.version)return true;
    cache.set(id,s);
    if(cache.size>34){
      for(const k of cache.keys())if(!list.has(k)&&k!==mounted?.id)cache.delete(k);
    }
    const row=list.get(id)||{};
    const newer=+row.version>+s.version&&row.job===s.job;
    mark(id,{id,title:s.title||row.title,cover:s.cover||row.cover,deep:s.deep,created:s.created,job:s.job||job,
      ...(newer?{}:{stage:s.stage,status:s.status,message:s.message,progress:s.progress,version:s.version})});
    if(s.job&&s.status==='running')watch({id,job:s.job});
    if(s.in_library&&(final||!prev?.in_library))api.loadCases().catch(()=>{});
    if(active()&&mounted.id===id)renderSnapshot();
    return true;
  }catch(error){
    if(valid()&&final&&active()&&mounted.id===id)showFailure('未能读取最新分析。'+error.message);
    return false;
  }
}
function showFailure(message){
  if(!active())return;
  $('#lv-board').innerHTML=`<div class="lv-error">${msg(message,true)}${viewButton('reload','重新读取','repeat')}</div>`;
}
function setLink(value=''){
  setup.linkNotice=null;
  if(value){
    // A local file can default to GPT. Carry over only an explicit, active check.
    if(!setup.url)setup.deep=!!mounted.gpt&&setup.deep&&setup.preference===true;
    setup.file=null;setup.id='';
  }
  setup.url=value;
}
function choose(files){
  if(!active()||setup.sending)return;
  if(files.length!==1){toast('实时拆解一次选择一个视频。',true);return}
  const file=files[0];
  if(!/\.(mp4|mov|m4v|webm)$/i.test(file.name)||file.size<=0||file.size>500*1024*1024){
    toast('请选择非空且不超过 500 MB 的 MP4、MOV、M4V 或 WebM 视频。',true);return;
  }
  setLink();setup.file=file;setup.id='';setup.hint='';
  setup.deep=!!mounted.gpt&&(setup.preference??true);
  updateForm();
}
function upload(file,deep){
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.open('POST','/api/live/import?name='+encoded(file.name)+'&gpt='+(deep?'1':'0'));
    xhr.setRequestHeader('Content-Type','application/octet-stream');
    xhr.upload.onprogress=e=>{
      if(!e.lengthComputable)return;
      setup.hint='正在传给本地服务　'+percent(e.loaded/e.total*100)+'%';updateForm();
    };
    xhr.onerror=()=>reject(Error('连接本机服务失败'));
    xhr.onload=()=>{
      try{
        const data=JSON.parse(xhr.responseText);
        if(xhr.status>=400||data.error)reject(Error(data.error||'导入失败'));else resolve(data);
      }catch{reject(Error('无法读取导入结果'))}
    };
    xhr.send(file);
  });
}
async function downloadLink(url,deep){
  if(url.length>4096||url.indexOf('://')!==url.lastIndexOf('://')||
    !/^https:\/\/weixin\.qq\.com\/sph\/[A-Za-z0-9_-]{1,256}\/?(?:[?#][^\s\x00-\x1f\x7f]*)?$/.test(url)){
    throw Error('请粘贴完整的视频号分享链接，例如 https://weixin.qq.com/sph/…');
  }
  // JadeHost.request only forwards the error message. Keep the login code here.
  const response=await fetch('/api/live/wechat',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({url,gpt:!!deep})});
  let data;
  try{data=await response.json()}catch{throw Error('无法读取下载结果，请检查本机服务后重试。')}
  if(!response.ok||data?.error){
    const error=Error(data?.error||'下载失败，请稍后重试。');
    error.code=data?.code;
    throw error;
  }
  return data;
}
const linkError=err=>err instanceof TypeError?'无法连接本机服务，请检查后重试。':err.message;
async function login(){
  if(!active()||setup.sending||!setup.linkNotice?.login)return;
  setup.sending=true;setup.hint='等待元宝登录…';
  setup.linkNotice={message:'请在打开的窗口中登录元宝，最多等待 5 分钟。',ok:true};
  badge();updateForm();
  try{
    const result=await request('/api/live/wechat/login',{});
    if(!result?.ok)throw Error('未确认登录，请重新登录元宝。');
    setup.linkNotice={message:'已登录元宝，请再次点击下载并拆解。',ok:true};
  }catch(err){
    setup.linkNotice={message:linkError(err),login:true};
  }finally{setup.sending=false;setup.hint='';badge();updateForm()}
}
async function submit({id=setup.id,file=setup.file,deep=setup.deep,automatic=false}={}){
  const url=automatic?'':setup.url.trim();
  if(!active()||(!file&&!id&&!url))return;
  const page=mounted;
  if(setup.sending){
    if(automatic)showFailure('上一个视频尚在传输，请稍后重新读取。');
    return;
  }
  if(url)setup.linkNotice=null;
  setup.sending=true;setup.hint=url?'正在下载视频…':file?'准备导入…':'正在准备分析…';badge();updateForm();
  try{
    const answer=url?await downloadLink(url,deep):file?await upload(file,deep):await request('/api/live/analyze',{id,gpt:!!deep});
    const k=answer?.id;
    if(!k||!answer.job)throw Error('未收到有效任务编号');
    const row={id:k,title:answer.title||file?.name||page.cases.find(x=>x.id===k)?.title||k,cover:page.cases.find(x=>x.id===k)?.cover,
      job:answer.job,status:'running',progress:0,stage:'queued',deep:!!deep,message:'等待本机处理',version:-1};
    setup.sending=false;
    mark(k,row,true);watch(row);
    if(url)setLink();
    if(setup.file===file)setup.file=null;
    if(active()&&(page===mounted||(url&&mounted.id===page.id))){
      if(!automatic||(!setup.url&&!setup.file))setup.id=k;
      if(location.hash===routeTo(k)||automatic){
        mounted.id=k;previous=k;renderSnapshot();
      }else location.hash=routeTo(k);
    }
  }catch(err){
    if(url)setup.linkNotice={message:linkError(err),login:err.code==='login_required'};
    else if(page===mounted&&active()){
      if(automatic)showFailure(err.message);
      else toast(err.message,true);
    }
  }finally{setup.sending=false;setup.hint='';badge();updateForm()}
}

function catalogue(cases){
  if(!active())return;
  mounted.cases=cases;
  const select=$('#lv-choose');
  if(!select)return;
  const info=api.catalogueInfo();
  $('#lv-total').innerHTML=`<b>${h(info.label)}</b>${info.latest?`<a href="${routeTo(info.latest.id)}" title="${h(info.latest.title)}">最新入库 · ${h(info.latest.template_no)} ${h(info.latest.title)}</a>`:''}`;
  const scope=$('#lv-scope').value;
  const choices=cases.filter(c=>scope==='all'||scope==='new'&&c.source==='import'||scope==='featured'&&c.featured);
  const extra=setup.id&&!choices.some(x=>x.id===setup.id)?`<option value="${h(setup.id)}">${h(list.get(setup.id)?.title||setup.id)}</option>`:'';
  select.innerHTML=`<option value="">选已有片 · ${choices.length} 条</option>${extra}`+
    choices.map(c=>`<option value="${h(c.id)}">${h([c.source==='import'?'模板 '+c.template_no:c.id,c.version_label,c.featured?'已确认爆款':'',c.title].filter(Boolean).join(' · '))}</option>`).join('');
  select.value=setup.id;
  detailHeader();
}
function updateForm(){
  if(!active()||!$('#lv-start'))return;
  const {file,url,linkNotice}=setup;
  const link=$('#lv-wechat');
  if(link.value!==url)link.value=url;
  link.disabled=setup.sending;
  $('#lv-link-note').hidden=!linkNotice;
  $('#lv-link-note').classList.toggle('ok',!!linkNotice?.ok);
  $('#lv-link-message').textContent=linkNotice?.message||'';
  $('#lv-login').hidden=!linkNotice?.login;
  $('#lv-login').disabled=setup.sending;
  $('#lv-upload').disabled=setup.sending;
  $('#lv-file-label').textContent=file?file.name:'点击选择或拖入一个视频';
  $('#lv-file-note').textContent=file?(file.size/1048576).toFixed(1)+' MB · 点击替换':'MP4 / MOV / M4V / WebM · ≤500MB、5分钟';
  $('#lv-drop').classList.toggle('filled',!!file);
  $('#lv-choose').value=setup.id;
  $('#lv-choose').disabled=setup.sending;
  $('#lv-scope').disabled=setup.sending;
  $('#lv-deep').checked=!!setup.deep;
  $('#lv-deep').disabled=setup.sending||!mounted.gpt;
  $('#lv-other').hidden=!file&&!setup.id&&!url;
  $('#lv-other').disabled=setup.sending;
  $('#lv-mode-note').textContent=setup.deep?'先显示本地结果，再用 GPT 复核分镜和转化。关键帧、字幕和转写将发送给 OpenAI。长片会分批处理，消耗账号额度。':url?'通过元宝下载，在本机分析画面和口播。':'在本机识别画面与口播，对照 '+baselineLabel()+'，不向外部发送素材。'+(mounted.gpt?'':'本机暂未连接 GPT。');
  const running=setup.id&&list.get(setup.id)?.status==='running';
  const button=$('#lv-start');
  button.disabled=setup.sending||!file&&!setup.id&&!url||!!running;
  const action=url?'下载并拆解':running?'正在分析此片':setup.deep?'开始 GPT 深拆':'开始本地拆解';
  button.innerHTML=svg(url?'download':setup.deep?'sparkle':'pulse')+h(setup.hint||action);
}
function mount({main,id,cases,gpt}){
  const el=document.createElement('div');
  el.className='lv';
  main.replaceChildren(el);
  const key=id||previous||'';
  if(id&&setup.id!==id&&!setup.sending&&!(id===previous&&(setup.file||setup.url))){setLink();setup.file=null;setup.id=id;setup.deep=false}
  if(!gpt)setup.deep=false;
  mounted={el,cases,gpt,id:key,tab:memories.get(key)?.tab||'review',timelineSeq:0};
  el.innerHTML=`
    <aside class="lv-side">
      <div class="lv-form">
        <div class="row"><h1>${svg('pulse',20)}爆款实时拆解</h1><button type="button" id="lv-other" data-lv="clear" hidden>清空</button></div>
        <div id="lv-total"></div>
        <label class="lv-link">视频号分享链接
          <input id="lv-wechat" type="url" placeholder="https://weixin.qq.com/sph/…" spellcheck="false" autocomplete="off" autocapitalize="off" aria-describedby="lv-link-message">
        </label>
        <label id="lv-drop">
          ${svg('upload',22)}<strong id="lv-file-label"></strong><small id="lv-file-note"></small>
          <input type="file" accept=".mp4,.mov,.m4v,.webm" id="lv-upload" aria-label="导入单个本地视频">
        </label>
        <div class="lv-pick"><select id="lv-scope" aria-label="视频筛选"><option value="all">全部</option><option value="featured">已确认爆款</option><option value="new">新入库</option></select><select id="lv-choose" aria-label="选择视频库已有片"></select></div>
        <label class="lv-switch"><input id="lv-deep" type="checkbox"><i></i>GPT 深度分析</label>
        <p id="lv-mode-note"></p>
        <button type="button" class="btn primary" data-lv="start" id="lv-start"></button>
        <div id="lv-link-note" hidden><span id="lv-link-message" role="status"></span>
          <button type="button" class="btn sm" id="lv-login" data-lv="login" hidden>登录元宝</button>
        </div>
      </div>
      <div class="lv-recents"><div class="row"><h2>最近任务</h2><button class="icon" data-lv="refresh" title="刷新最近任务" aria-label="刷新最近任务">${svg('repeat',15)}</button></div><div id="lv-history"></div></div>
    </aside>
    <section id="lv-board"></section>
    <div class="lv-overlay" hidden>松开鼠标，选择这个视频</div>`;
  catalogue(cases);historyList();updateForm();
  $('#lv-wechat').oninput=e=>{setLink(e.target.value.trim());updateForm()};
  $('#lv-wechat').onkeydown=e=>{
    if(e.key==='Enter'&&!e.isComposing&&!e.repeat&&setup.url){e.preventDefault();submit()}
  };
  $('#lv-upload').onchange=e=>{choose(e.target.files);e.target.value=''};
  $('#lv-scope').onchange=()=>{setup.id='';catalogue(mounted.cases);updateForm()};
  $('#lv-choose').onchange=e=>{
    setup.id=e.target.value;
    if(setup.id){setLink();setup.file=null}
    updateForm();
  };
  $('#lv-deep').onchange=e=>{setup.deep=e.target.checked;setup.preference=setup.deep;updateForm()};
  el.addEventListener('click',onClick);
  if(key)open(key);
  else {showHome();recent()}
}
async function open(id){
  if(!active())return;
  const page=mounted;
  previous=id;page.id=id;
  if(cache.has(id)||list.has(id))renderSnapshot();
  else $('#lv-board').innerHTML='<div class="loading">正在读取视频…</div>';
  // Only fetch known snapshots. A new library clip has no live record yet.
  if(!list.has(id)&&!cache.has(id))await recent();
  if(page!==mounted||page.id!==id)return;
  const loaded=(list.has(id)||cache.has(id))&&await snapshot(id,'',()=>page===mounted&&page.id===id);
  if(loaded||page!==mounted||page.id!==id)return;
  if(list.get(id)?.status==='running'){renderSnapshot();return}
  if(!page.cases.some(c=>c.id===id)){showFailure('找不到这个视频，请从视频库重新选择。');return}
  // Auto-entry from a library case can only start local processing.
  await submit({id,file:null,deep:false,automatic:true});
}
function unmount(){
  if(!mounted)return;
  const {id,tab,el}=mounted;
  const player=$('#lv-video',el);
  if(player)player.pause();
  if(id)memories.set(id,{tab,time:player?.currentTime||0,scroll:$('#lv-pane',el)?.scrollTop||0});
  mounted=null;
}
function showHome(){
  if(!active())return;
  const cases=defaultSample();
  const focus=mounted.cases.filter(c=>c.featured);
  const samples=[...focus,...['Z05','N38','P01'].map(k=>cases.find(c=>c.id===k&&!c.featured)).filter(Boolean),...cases]
    .filter((c,i,rows)=>rows.findIndex(r=>r.id===c.id)===i).slice(0,3);
  $('#lv-board').innerHTML=`
    <div class="lv-home">
      <div class="lv-home-intro"><h2>选一条原片，看观众为什么停下来</h2>
        <p>导入视频后，分镜、字幕和口播会陆续出现。可以先用库内案例试拆，查看不同开头和行动引导。</p>
      </div>
      <div class="lv-examples">${samples.map(c=>`
        <a href="${routeTo(c.id)}" class="lv-example" title="本地拆解 ${h(c.title)}">
          ${img(c.cover,c.title)}
          <span class="lv-id">${h(c.source==='import'?'模板 '+c.template_no:c.id)}</span>
          <div><small>${h([c.author,c.region,c.hook].filter(Boolean).join(' · '))}</small><h3>${h(c.title)}</h3><span>${c.featured?'确认爆款 · 查看'+h(c.version_label||'分析'):'本地试拆'} ${svg('arrow',15)}</span></div>
        </a>`).join('')}
      </div>
      <p class="lv-caption">以 ${h(baselineLabel())} 为对照。内容分析用于选题与试拍，留存和转化效果需实测。</p>
    </div>`;
}

function statusRow(){
  const rec=list.get(mounted.id)||{}, s=selected()||{};
  return {...s,...rec};
}
function progress(){
  if(!active())return;
  updateForm();
  const status=$('#lv-status');if(!status)return;
  const row=statusRow(),done=completed(row),failed=row.status==='error';
  const stages=[['frames','提取画面'],['transcript','转写口播'],['compare','样本对照'],...(row.deep?[['gpt','GPT 拆解']]:[])];
  const activeIndex=done?stages.length:stages.findIndex(([k])=>k===row.stage);
  status.className=failed?'lv-fail':done?'lv-done':'lv-working';
  status.innerHTML=failed?`${msg(row.message||'未完成分析，请检查文件后重试。',true)}${viewButton('reload','重新读取','repeat')}`:
    `<div class="lv-phases">${stages.map(([k,text],i)=>`<span class="${i<activeIndex?'ok':i===activeIndex?'now':''}">${i<activeIndex?svg('check',13):`<i>${i+1}</i>`}${text}</span>`).join('')}</div>
    <div class="lv-state">${done?'已完成':`<b>${percent(row.progress)}%</b> <span>${h(row.message||stageNames[row.stage]||'等待本机处理')}</span>`}</div>
    ${done?'':`<progress value="${percent(row.progress)}" max="100"></progress>`}`;
}
function detailHeader(){
  if(!active()||!$('#lv-detail-head'))return;
  const id=mounted.id, raw=selected()||{},row=statusRow();
  const ref=mounted.cases.find(c=>c.id===id);
  const available=raw.in_library||!!ref;
  const info=[ref?.template_no?'模板 '+ref.template_no:null,ref&&ref.source!=='import'?id:'',ref?.version_label,raw.duration?seconds(raw.duration):'',
    raw.frames?.length?'抽样识字 '+raw.frames.length+' 帧':'',raw.shots?.length?'候选镜头 '+raw.shots.length+' 个':''].filter(Boolean);
  $('#lv-detail-head').innerHTML=`
    <div><h2 title="${h(showTitle(row))}">${h(showTitle(row))}</h2>
    <p class="lv-caption">${h(info.join(' · ')||'正在准备原片')}</p></div>
    <div class="actions">
      ${ref?api.featureButton(ref,true):''}
      ${raw.id?`<a class="btn sm" href="/api/live/export/${encoded(id)}" download title="导出分析报告">${svg('download',15)}导出</a>`:''}
      ${available?`<a class="btn sm" href="#library/${encoded(id)}">查看原片</a>${remixAction(id,true)}`:''}
    </div>`;
}
function renderSnapshot(){
  if(!active())return;
  const b=$('#lv-board'), s=selected()||{},id=mounted.id;
  if(b.dataset.id!==id||!$('#lv-detail-head')){
    b.dataset.id=id;
    b.innerHTML=`
      <div class="lv-detail">
        <header id="lv-detail-head"></header>
        <div id="lv-status" role="status"></div>
        <div class="lv-stage">
          <div id="lv-play"></div>
          <div class="lv-card">
            <div class="lv-tabs" role="tablist" aria-label="实时结果">
              ${Object.entries(titles).map(([name,title])=>`<button type="button" data-lv-tab="${name}" id="lv-tab-${name}" role="tab" aria-controls="lv-pane">${name==='draft'?svg('sparkle',14):''}${title}</button>`).join('')}
            </div>
            <div id="lv-pane" role="tabpanel" tabindex="0"></div>
          </div>
        </div>
        <section id="lv-frames"></section>
        <div id="lv-warnings"></div>
      </div>`;
    b.scrollTop=0;
  }
  detailHeader();progress();
  const source=local(s.video);
  const holder=$('#lv-play');
  const frames=array(s.frames).length?s.frames:array(s.shots).map(x=>({...x,time:x.frame??x.start}));
  if(source&&holder.dataset.source!==source){
    holder.dataset.source=source;
    holder.innerHTML=`<video id="lv-video" muted controls playsinline preload="metadata" poster="${local(s.cover||frames[0]?.image)}" src="${source}" aria-label="实时拆解原片"></video>`;
    const player=$('#lv-video');
    player.muted=true;
    player.onplay=player.onpause=player.onvolumechange=()=>{if(player.isConnected)syncListen()};
    player.ontimeupdate=()=>{if(player.isConnected)highlight(player.currentTime)};
    player.onloadedmetadata=()=>{
      if(!player.isConnected)return;
      const t=memories.get(id)?.time||0;
      if(t>0&&t<player.duration)player.currentTime=t;
      syncListen();
    };
    player.onerror=()=>{
      if(!player.isConnected)return;
      player.hidden=true;
      syncListen();
      holder.insertAdjacentHTML('beforeend','<div class="lv-still"></div><small>当前格式不能回放，请点选下方实帧。</small>');
      highlight(0,true);
    };
  }else if(!source&&!holder.dataset.source){
    holder.innerHTML=frames.length?'<div class="lv-still"></div>':'<div class="loading">正在提取首帧…</div>';
  }
  mounted.frames=frames;
  const track=$('#lv-frames');
  const prior=$('.lv-filmstrip',track)?.scrollLeft||0;
  const frameKey=frames.map(f=>f.image).join('|');
  if(track.dataset.total!==frameKey){
    track.innerHTML=frames.length?`
      <header class="row"><h3>${svg('film')}画面抽样 <small>${frames.length}</small></h3><div class="actions"><span class="lv-caption" id="lv-mark"></span>${viewButton('prev','上一张')}${viewButton('next','下一张')}</div></header>
      <div class="lv-filmstrip">${frames.map((f,i)=>`<button type="button" data-lv-frame="${i}" aria-label="定位 ${time(f.time)} 的画面">${img(f.image,'',i>15)}<time>${time(f.time)}</time></button>`).join('')}</div>`:'';
    track.dataset.total=frameKey;
    if(frames.length)$('.lv-filmstrip',track).scrollLeft=prior;
  }
  $$('[data-lv-frame]',track).forEach((el,i)=>el.title=frames[i]?.text||time(frames[i]?.time));
  $('#lv-warnings').innerHTML=array(s.warnings).filter(Boolean).map(w=>msg(w,true)).join('');
  if(!$('.metrics-form[data-dirty]',b))renderPane(true);
  highlight($('#lv-video')?.currentTime||mounted.position||0,true);
  historyList();
}
function highlight(t,force=false){
  if(!active())return;
  const a=mounted.frames||[];
  mounted.position=t;
  if(mounted.tab==='timeline')syncTimeline(t);
  if(!a.length)return;
  const current=a.reduce((at,f,i)=>Math.abs(+f.time-t)<Math.abs(+a[at].time-t)?i:at,0);
  const root=$('#lv-frames');
  if(!root)return;
  $$('[data-lv-range]').forEach(el=>{
    const [start,end]=el.dataset.lvRange.split(' ').map(Number);
    el.classList.toggle('is-now',t>=start&&t<end);
  });
  if(!force&&mounted.activeFrame===current)return;
  mounted.activeFrame=current;
  $$('[data-lv-frame]').forEach((el,i)=>el.setAttribute('aria-current',String(i===current)));
  const el=$('[data-lv-frame][aria-current=true]');
  const strip=$('.lv-filmstrip');
  if(el&&strip&&(el.offsetLeft<strip.scrollLeft||el.offsetLeft+el.offsetWidth>strip.scrollLeft+strip.clientWidth)){
    strip.scrollLeft=el.offsetLeft-(strip.clientWidth-el.offsetWidth)/2;
  }
  const frame=a[current];
  if($('.lv-still'))$('.lv-still').innerHTML=img(frame.image);
  if($('#lv-mark'))$('#lv-mark').textContent=time(frame.time)+' · '+(current+1)+' / '+a.length;
  const back=$('[data-lv=prev]'),next=$('[data-lv=next]');
  if(back)back.disabled=current===0;
  if(next)next.disabled=current>=a.length-1;
}
function seek(t,scroll=true){
  if(!active()||!Number.isFinite(+t))return;
  const player=$('#lv-video');
  if(player&&!player.hidden){
    player.pause();
    try{player.currentTime=+t}catch{}
  }
  highlight(+t,true);
  if(scroll&&window.innerWidth<700&&$('#lv-play')?.getBoundingClientRect().bottom<0)$('#lv-play').scrollIntoView({block:'center'});
}

// Keep a few recently viewed timelines, including in-flight reads when switching tabs.
const timelines=new Map();
function readTimeline(id,job){
  const key=id+'/'+job,prior=timelines.get(key);
  if(prior&&prior.until>Date.now())return prior.result;
  const result=request('/api/live/timeline/'+encoded(id)).then(data=>{
    const times=array(data?.times);
    if(!times.length||!Number.isFinite(data.duration)||data.duration<=times.at(-1)||
      times.some((t,i)=>!Number.isFinite(t)||t<0||(i>0&&t<=times[i-1])))throw Error('没有可用的逐帧时间戳。');
    return data;
  }).catch(err=>{
    if(timelines.get(key)?.result===result)timelines.delete(key);
    throw err;
  });
  timelines.set(key,{result,until:Date.now()+120000});
  if(timelines.size>3)timelines.delete(timelines.keys().next().value);
  return result;
}
function frameAt(times,t){
  let lo=0,hi=times.length;
  while(lo+1<hi){
    const mid=(lo+hi)>>1;
    if(times[mid]<=t)lo=mid;else hi=mid;
  }
  return lo;
}
const reading=(v,unit='')=>Number.isFinite(v)?v.toFixed(1)+unit:'—';
function drawLevels(canvas,data){
  const {times,duration}=data,{width,height}=canvas,ctx=canvas.getContext('2d');
  if(!ctx)return;
  for(const [values,color] of [[data.peak,'#9dcbb4'],[data.rms,'#18755c']]){
    ctx.fillStyle=color;
    times.forEach((t,i)=>{
      if(!Number.isFinite(values?.[i]))return;
      const x=t/duration*width,end=(times[i+1]??duration)/duration*width;
      const level=Math.max(0,Math.min(1,1+values[i]/60))*height;
      ctx.fillRect(x,height-level,Math.max(1,end-x),level);
    });
  }
}
function syncTimeline(t){
  const data=mounted.timeline;
  if(!data)return;
  const i=frameAt(data.times,t),field=$('#lv-frame-no');
  if(!field||mounted.index===i)return;
  mounted.index=i;
  const start=data.times[i],end=data.times[i+1]??data.duration;
  if(document.activeElement!==field)field.value=i;
  $('#lv-frame-time').textContent=start.toFixed(6)+' – '+end.toFixed(6)+' 秒';
  $('#lv-frame-range').value=(start+end)/2;
  $('#lv-frame-range').setAttribute('aria-valuetext','第 '+i+' 帧');
  $('#lv-frame-prev').disabled=i===0;
  $('#lv-frame-next').disabled=i===data.times.length-1;
  $('#lv-frame-diff').textContent=reading(data.diff?.[i]);
  $('#lv-frame-rms').textContent=reading(data.rms?.[i],' dBFS');
  $('#lv-frame-peak').textContent=reading(data.peak?.[i],' dBFS');
}
function syncListen(){
  const button=$('#lv-listen'),player=$('#lv-video');
  if(!button||!active())return;
  button.disabled=!player||player.hidden;
  button.textContent=button.disabled?'原片暂不可播放':!player.paused&&!player.muted?'暂停回听':'原声回听';
  cancelAnimationFrame(mounted.tick);
  if(!button.disabled&&!player.paused){
    const tick=()=>{
      if(!button.isConnected||player.paused||!active())return;
      syncTimeline(player.currentTime);
      mounted.tick=requestAnimationFrame(tick);
    };
    mounted.tick=requestAnimationFrame(tick);
  }
}
function stopListen(){
  const player=$('#lv-video');
  if(player&&mounted.listening){player.pause();player.muted=true}
  mounted.listening=false;
}
async function renderTimeline(p,row){
  const page=mounted,id=page.id,token=++page.timelineSeq;
  const current=()=>active()&&mounted===page&&page.id===id&&page.tab==='timeline'&&page.timelineSeq===token;
  page.timeline=null;page.index=-1;
  p.innerHTML='<div class="loading">正在读取逐帧画面和混音电平…</div>';
  try{
    const data=await readTimeline(id,row.job);
    if(!current())return;
    page.timeline=data;
    const {times,duration,audio}=data,last=times.length-1;
    const metrics=audio?[audio.codec,audio.rate?audio.rate+' Hz':'',audio.channels?audio.channels+' 声道':'',
      '响度 '+reading(audio.lufs,' LUFS'),'响度范围 '+reading(audio.lra,' LU'),'真峰值 '+reading(audio.true_peak,' dBTP')].filter(Boolean):[];
    p.innerHTML=`
      <div class="lv-frame-controls">
        <label>帧号 <input id="lv-frame-no" type="number" inputmode="numeric" min="0" max="${last}" step="1" aria-label="帧号，从 0 开始"> / ${last}</label>
        <div class="actions"><button class="btn sm" id="lv-frame-prev">上一帧</button><button class="btn sm" id="lv-frame-next">下一帧</button>
        ${audio?'<button class="btn sm primary" id="lv-listen">原声回听</button>':''}</div>
      </div>
      <p class="lv-caption" id="lv-frame-time"></p>
      <div class="lv-level-head"><b>${audio?'原片混音 · 全片电平':'画面时间轴'}</b><small>${audio?'浅色峰值 · 深色 RMS · −60 至 0 dBFS':'拖动定位'}</small></div>
      <div class="lv-levels">${audio?'<canvas width="1440" height="136" aria-hidden="true"></canvas>':''}
        <input id="lv-frame-range" type="range" min="0" max="${duration}" step="any" aria-label="拖动定位原片帧">
      </div>
      <div class="row"><small>0 秒</small><small>共 ${times.length} 帧</small><small>${duration.toFixed(3)} 秒</small></div>
      <div class="lv-readings">
        <div><small>帧间亮度差 · 0–255</small><b id="lv-frame-diff"></b></div>
        <div><small>本帧 RMS</small><b id="lv-frame-rms"></b></div>
        <div><small>本帧峰值</small><b id="lv-frame-peak"></b></div>
      </div>
      <p class="note">${audio?h(metrics.join(' · ')):data.warning?'音轨数值不可用，可逐帧查看画面。':'此视频没有音轨，可逐帧查看画面。'}</p>
      ${data.warning?msg(data.warning,true):''}`;
    const field=$('#lv-frame-no'),slider=$('#lv-frame-range');
    const go=value=>{
      const i=Number.isInteger(value)?Math.min(last,Math.max(0,value)):page.index;
      field.value=i;
      seek((times[i]+(times[i+1]??duration))/2,false);
    };
    field.onchange=()=>go(field.valueAsNumber);
    field.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();field.blur()}};
    field.onblur=()=>{field.value=page.index};
    slider.oninput=()=>go(frameAt(times,slider.valueAsNumber));
    slider.onkeydown=e=>{
      if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();go(page.index+(e.key==='ArrowLeft'?-1:1))}
    };
    $('#lv-frame-prev').onclick=()=>go(page.index-1);
    $('#lv-frame-next').onclick=()=>go(page.index+1);
    if(audio){
      drawLevels($('canvas',p),data);
      $('#lv-listen').onclick=async()=>{
        const player=$('#lv-video');
        if(!player||player.hidden)return;
        if(!player.paused&&!player.muted){player.pause();return}
        page.listening=true;player.muted=false;
        try{await player.play()}catch{player.muted=true;if(current())toast('原声暂时无法播放，请检查原片。',true)}
      };
      syncListen();
    }
    syncTimeline($('#lv-video')?.currentTime||page.position||0);
  }catch(err){
    if(current())p.innerHTML=msg(err.message,true)+viewButton('retry-timeline','重新读取','repeat');
  }
}
function renderPane(preserve=false){
  const p=$('#lv-pane'),s=selected()||{},row=statusRow(),tab=mounted.tab;
  if(!p)return;
  const scrollTop=preserve?(p.scrollTop||(!p.dataset.tab?memories.get(mounted.id)?.scroll:0)):0;
  if(tab==='diagnosis'&&!s.diagnosis||tab==='timeline'&&!completed(row)){mounted.tab='review';return renderPane()}
  if(tab!=='timeline'&&p.dataset.tab==='timeline')stopListen();
  $$('.lv-tabs button').forEach(el=>{
    el.hidden=el.dataset.lvTab==='diagnosis'&&!s.diagnosis||el.dataset.lvTab==='timeline'&&!completed(row);
    const active=el.dataset.lvTab===tab;
    el.setAttribute('aria-selected',String(active));el.tabIndex=active?0:-1;
  });
  p.dataset.tab=tab;
  p.setAttribute('aria-labelledby','lv-tab-'+tab);
  const running=row.status==='running',a=s.analysis||{},frames=array(s.frames),windows=array(s.windows),shots=array(s.shots);
  const text=s.corrected||s.transcript;
  const latest=[...frames].reverse().find(f=>f.text);
  if(tab==='timeline')renderTimeline(p,row);
  if(tab==='review'){
    const signals=array(s.signals);
    const notes=s.notes,beats=array(notes?.beats).filter(beat=>beat?.text||beat?.name);
    const points=[['hook','开场钩子'],['structure','叙事与证据'],['audience','目标观众'],['strength','值得保留'],['weakness','流失风险'],['upgrade','改进方向']].filter(([key])=>a[key]);
    p.innerHTML=`
      ${notes?.summary||beats.length?`<section class="lv-signals lv-notes"><h3>本片核听笔记</h3>
        ${notes.summary?`<p>${h(notes.summary)}</p>`:''}
        ${beats.map(beat=>`<section><header><b>${h(beat.name||'')}</b>${Number.isFinite(beat.start)?seekButton(beat.start):''}</header>
          <p>${h(beat.text||'')}</p></section>`).join('')}</section>`:''}
      ${a.verdict?`<div class="overview"><h3>${svg('sparkle')}${h(s.model||'已存分析')}${!s.deep&&s.model?' · 复用已有分析':''}</h3><p>${h(a.verdict)}</p></div>`:''}
      ${signals.length?`<div class="lv-signals">${signals.map(signal=>`
        <section><header><b>${h(signal.name)}</b>${Number.isFinite(signal.time)?seekButton(signal.time):''}</header>
          ${signal.text?`<p>${h(signal.text)}</p>`:''}${signal.note?`<small>${h(signal.note)}</small>`:''}</section>`).join('')}</div>`:''}
      ${!signals.length&&!points.length&&running?`
        <div class="lv-wait">
          <h3>${frames.length?'已提取 '+frames.length+' 个画面':'准备画面与口播'}</h3>
          <p>${h(row.message||'正在处理原片')}</p>
          ${latest?`<section><b>最近识别的画面文字</b>${seekButton(latest.time)}<p>${h(latest.text)}</p></section>`:''}
          ${text?`<section><b>原片口播</b><p>${h(text)}</p></section>`:''}
        </div>`:''}
      ${points.length?`<dl class="insights">${points.map(([k,label])=>`<div><dt>${label}</dt><dd>${h(a[k])}</dd></div>`).join('')}</dl>`:''}
      ${array(s.tips).length?`<section class="lv-tips"><h3>改拍建议</h3>${s.tips.map(t=>`<p>${h(t)}</p>`).join('')}</section>`:''}
      ${s.source_cta?`<p class="lv-source-action"><b>原片引导</b>　${h(s.source_cta)}</p>`:''}
      ${!notes?.summary&&!beats.length&&!signals.length&&!points.length&&!running&&!s.tips?.length?empty('暂无可核实的内容特征','可先从分镜和字幕核对实际内容。'):''}
      ${signals.length&&!a.verdict?'<p class="note">依据画面文字和口播定位，点击时间回看。内容判断需结合实际投放数据验证。</p>':''}`;
  }
  if(tab==='diagnosis'){
    const d=s.diagnosis;
    const rows=(data,fields)=>Object.entries(fields).filter(([k])=>data?.[k]).map(([k,label])=>`<div><dt>${h(label)}</dt><dd>${h(data[k])}</dd></div>`).join('');
    const section=(label,data,fields)=>data?`<h3 class="lv-section">${h(label)}</h3><dl class="insights">${rows(data,fields)}</dl>`:'';
    p.innerHTML=`<div class="row"><h3>逐段复盘</h3>${copyButton('diagnosis')}</div>
      <p class="note">点击时段定位原片。观看动机与流失风险是待验证的判断。</p>
      ${array(d.beats).map(b=>`<article class="lv-beat" data-lv-range="${+b.start} ${+b.end}">
        ${seekButton(b.start,range(b))}
        <dl>${rows(b,{evidence:'片中依据',intent:'观看动机',risk:'流失风险',edit:'改拍方法'})}</dl>
      </article>`).join('')}
      ${section('转化路径',d.conversion,{promise:'观众期待',proof:'说服依据',friction:'行动阻力',action:'行动引导'})}
      ${section('迁移到拾花集',d.transfer,{keep:'保留',change:'调整',avoid:'避免'})}
      ${section('试拍对照',d.test,{hypothesis:'假设',control:'原版',variant:'对照版',measure:'验证指标'})}`;
  }
  if(tab==='segments'){
    const renderSegment=(r,i,shot)=>`<button type="button" class="lv-segment" data-lv-time="${+r.start}" data-lv-range="${+r.start} ${+r.end}">
      ${shot?img(r.image,'',i>8):''}<span>
        <strong>${h(shot?'镜头 '+(i+1):r.name)} <time>${range(r)}</time></strong>
        ${r.description||r.observation?`<span>${h(r.description||r.observation)}</span>`:''}
        ${r.speech?`<small>口播　${h(r.speech)}</small>`:''}
        ${tx(r.screen)?`<small>画面文字　${h(tx(r.screen))}</small>`:''}
      </span></button>`;
    p.innerHTML=`
      ${s.source_prompt?`<details class="lv-prompt"><summary>反推原片拍摄提示词</summary><div class="row"><small>根据可见画面推演，原始输入未知。</small>${copyButton('prompt')}</div><p class="prose">${h(s.source_prompt)}</p></details>`:''}
      ${windows.length?`<h3>关键时段</h3>${windows.map((r,i)=>renderSegment(r,i,false)).join('')}`:''}
      ${shots.length?`<div class="row lv-section"><h3>候选分镜 · ${shots.length} 镜</h3>${copyButton('shots')}</div>${shots.map((r,i)=>renderSegment(r,i,true)).join('')}`:''}
      ${!windows.length&&!shots.length?empty(running?'等待分镜结果':'暂未检出分镜','下方实帧可点击定位。'):''}`;
  }
  if(tab==='text'){
    const recognized=frames.filter(f=>f.text);
    p.innerHTML=`
      <div class="row"><h3>${s.corrected?'原片口播参考校订稿':'原片口播'}</h3>${text?copyButton('text'):''}</div>
      ${text?`<small>${h(s.corrected?'结合字幕与画面校订，金额和专名请核听。':s.transcript_source)}</small><p class="prose">${h(text)}</p>`:
         `<p class="lv-caption">${h(s.has_audio===false?'原片无音轨':running?'本机正在识别口播…':'没有可用的语音转写。')}</p>`}
      ${s.corrected&&s.transcript?`<details><summary>查看原始机器转写</summary><p class="prose">${h(s.transcript)}</p></details>`:''}
      ${s.checks?.length?`<h3 class="lv-section">口播逐词核对 · ${s.checks.length} 处</h3>
        <p class="note">以下是机转与校订稿的文字差异。按原声词时间定位，可点回原片核听。</p>
        ${s.checks.map(r=>`<button class="lv-ocr" type="button" data-lv-time="${+r.time}">
          <span><time>${time(r.time)}</time></span><p>机转　${h(r.heard)}<br><b>校订　${h(r.corrected)}</b>${r.context?`<small>所在句　${h(r.context)}</small>`: ''}</p></button>`).join('')}`:''}
      <div class="row lv-section"><h3>画面文字 · OCR</h3>${recognized.length||s.ocr?.length?copyButton('ocr'):''}</div>
      <p class="note">含字幕、标识和画面中的其他文字。点击时间核对原片。</p>
      ${recognized.map(f=>`<button type="button" class="lv-ocr" data-lv-time="${+f.time}">
        <span><time>${time(f.time)}</time>${f.confidence?`<small>置信度 ${percent(f.confidence*100)}%</small>`:''}</span><p>${h(f.text)}</p></button>`).join('')}
      ${!recognized.length?`<p class="prose">${h(tx(s.ocr)||(running?'等待识别文字…':'未识别到可读文字。'))}</p>`:''}`;
  }
  if(tab==='compare'){
    const metrics=array(s.metrics),matches=array(s.matches);
    const value=(n,unit)=>n===null||n===undefined?'—':h(n)+h(unit);
    p.innerHTML=`
      ${metrics.length?`<div class="lv-compare">
       <div><b>衡量项</b><b>本片</b><b>${h(baselineLabel())}中位数</b></div>
       ${metrics.map(m=>`<div><span>${h(m.name)}</span><strong>${value(m.value,m.unit)}</strong><span>${value(m.baseline,m.unit)}</span>${m.note?`<small>${h(m.note)}</small>`:''}</div>`).join('')}
       </div><p class="note">基准反映参考片的常见节奏，数值高低不代表投放表现。</p>`:''}
      ${matches.length?`<h3 class="lv-section">对照案例</h3>${matches.map(m=>`<a class="lv-match" href="#library/${encoded(m.id)}">${img(m.cover)}<span><b>${h(m.id)} · ${h(m.title)}</b><small>${h([m.author,m.reason].filter(Boolean).join(' · '))}</small></span>${svg('arrow')}</a>`).join('')}`:''}
      ${!metrics.length&&!matches.length?empty(running?'等待参考库对照':'暂未找到可用对照'):''}`;
  }
  if(tab==='draft'){
    p.innerHTML=s.draft?.copy||s.draft?.prompt?
      `<div class="lv-caption">拾花集珠宝 · 花花 · ${seconds(s.draft.seconds)}</div>`+api.renderDraft(s.draft):
      `<div class="lv-empty">${svg('sparkle',24)}<strong>${running&&row.deep?'正在生成升级稿':'暂无升级稿'}</strong>
        <p>${mounted.gpt?'可开启 GPT 深度分析并开始拆解，生成花花版文案与逐镜提示词。':'本机未连接 GPT，可继续查看本地分镜和口播。'}</p>
        ${mounted.gpt&&!running?viewButton('prepare-gpt','选择 GPT 深度分析','sparkle'):''}</div>`;
    api.bindMetrics();
  }
  p.scrollTop=scrollTop||0;
  highlight(mounted.position||0,true);
}
function onClick(e){
  const el=e.target.closest('button,a[href]');if(!el||!active())return;
  const d=el.dataset,s=selected()||{};
  if(el.hash&&el.hash===location.hash&&el.hash.startsWith('#live/')){e.preventDefault();open(mounted.id);return}
  if(d.lvTime!==undefined){seek(+d.lvTime);return}
  if(d.lvFrame!==undefined){seek(+mounted.frames[+d.lvFrame]?.time);return}
  if(d.lvTab){if(mounted.tab!==d.lvTab){mounted.tab=d.lvTab;renderPane()}return}
  switch(d.lv){
    case 'start':submit();break;
    case 'login':login();break;
    case 'clear':setLink();setup.file=null;setup.id='';setup.hint='';catalogue(mounted.cases);updateForm();break;
    case 'refresh':recent();api.loadCases().catch(()=>{});break;
    case 'reload':open(mounted.id);break;
    case 'retry-timeline':renderPane();break;
    case 'prev':seek(mounted.frames[mounted.activeFrame-1]?.time);break;
    case 'next':seek(mounted.frames[mounted.activeFrame+1]?.time);break;
    case 'prepare-gpt':
      if(setup.sending)break;
      setLink();setup.file=null;setup.id=mounted.id;setup.deep=true;catalogue(mounted.cases);updateForm();
      $('#lv-deep').focus();
      break;
    case 'copy':{
      const snippets={
        text:s.corrected||s.transcript,
        diagnosis:$('#lv-pane').innerText.replace('复制',''),
        prompt:s.source_prompt,
        ocr:tx(s.ocr)||array(s.frames).filter(f=>f.text).map(f=>time(f.time)+'　'+f.text).join('\n'),
        shots:array(s.shots).map((shot,i)=>['镜头 '+(i+1)+' · '+range(shot),shot.description,shot.speech].filter(Boolean).join('\n')).join('\n\n'),
      };
      api.copyText(snippets[d.copy]);
      break;
    }
  }
}
document.addEventListener('keydown',e=>{
  if(!active()||!['ArrowRight','ArrowLeft'].includes(e.key)||e.metaKey||e.ctrlKey||e.altKey)return;
  const tabs=$$('.lv-tabs button:not([hidden])'),i=tabs.indexOf(e.target);
  if(i<0)return;
  e.preventDefault();
  const button=tabs[(i+tabs.length+(e.key==='ArrowLeft'?-1:1))%tabs.length];
  button.focus();button.click();
});
const isDrag=e=>active()&&!$('dialog[open]')&&[...(e.dataTransfer?.types||[])].includes('Files');
document.addEventListener('dragover',e=>{
  if(!isDrag(e))return;
  e.preventDefault();$('.lv-overlay').hidden=false;
});
document.addEventListener('dragleave',e=>{if(active()&&!e.relatedTarget)$('.lv-overlay').hidden=true});
document.addEventListener('drop',e=>{
  if(!isDrag(e))return;
  e.preventDefault();$('.lv-overlay').hidden=true;choose(e.dataTransfer.files);
});
window.JadeLive={mount,unmount,catalogue,resume:recent,draft:()=>selected()?.draft};
})();
