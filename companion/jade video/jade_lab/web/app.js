(()=>{
'use strict';
const $ = (query, within=document) => within.querySelector(query);
const $$ = (query, within=document) => [...within.querySelectorAll(query)];
const main = $('#main'), dialog = $('#modal'), body = $('#modal-body'), formKeys = ['source','author','region','theme'];
const png = {
  star:'M12 2.5l3.1 6.1 6.9 1-5 4.8 1.2 6.8-6.2-3.3-6.2 3.3L7 14.4l-5-4.8 6.9-1z',
  pulse:'M2 12h5l3-8 4 16 3-8h5',
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  chart:'M4 3v17h17M9 15V9m5 6V4m5 11v-4',
  pen:'M4 20l1-5L17 3a2 2 0 013 0l1 1a2 2 0 010 3L9 19l-5 1ZM14.5 5.5l4 4M13 20h8',
  list:'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
  plus:'M12 5v14M5 12h14', x:'M6 6l12 12M6 18L18 6',
  filter:'M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7zM13 15h4v4h-4z',
  search:'M18 10a7 7 0 11-14 0 7 7 0 0114 0Zm-2 5 5 5',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  copy:'M9 8h10a1 1 0 011 1v11a1 1 0 01-1 1H9a1 1 0 01-1-1V9a1 1 0 011-1ZM15 5V4a1 1 0 00-1-1H4a1 1 0 00-1 1v11a1 1 0 001 1h1',
  film:'M3 5h18v14H3zM8 5v14m8-14v14M3 10h5m8 0h5M3 14h5m8 0h5',
  sparkle:'M10 4Q9 12 2 13q7 1 8 9 1-8 8-9-7-1-8-9ZM18 2v6m-3-3h6',
  repeat:'M3 10a9 9 0 0115-5l3 3m0-6v6h-6M21 14a9 9 0 01-15 5l-3-3m0 6v-6h6',
  play:'M7 4l13 8-13 8Z', pause:'M8 5v14M16 5v14',
  volume:'M3 9h4l5-5v16l-5-5H3zM15 9a4 4 0 010 6M18 5a9 9 0 010 14',
  mute:'M3 9h4l5-5v16l-5-5H3zM16 10l5 5m0-5-5 5',
  expand:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
  left:'M15 6l-6 6 6 6', right:'M9 6l6 6-6 6', arrow:'M4 12h16m-6-6 6 6-6 6',
  upload:'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  info:'M22 12a10 10 0 11-20 0 10 10 0 0120 0ZM12 16v-4h-1m1-4v.3',
  check:'M4 12l5 5L20 6',
};
const svg = (name, size=17) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="${name==='play'?'currentColor':'none'}" stroke="currentColor" stroke-width="${name==='pause'?3:1.7}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${png[name]}"/></svg>`;
$$('[data-icon]').forEach(node => node.replaceWith(document.createRange().createContextualFragment(svg(node.dataset.icon))));
const h = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const enc = value => encodeURIComponent(String(value));
const local = value => {
  if(!value) return '';
  try { const path = new URL(value,location.origin); return path.origin===location.origin ? h(path.pathname+path.search) : ''; } catch { return ''; }
};
const img = (url,alt='',lazy=false) => local(url) ? `<img src="${local(url)}" alt="${h(alt)}" ${lazy?'loading="lazy"':''}>` : `<span class="no-img">${svg('film')}</span>`;
const seconds = value => Number(value)>0 ? +Number(value).toFixed(1)+' 秒' : '—';
const clock = (value, dec=false) => {
  let total = Math.max(0, (dec ? Math.round((+value||0)*10) : Math.floor(+value||0)*10));
  return [Math.floor(total/600),Math.floor(total%600/10)].map(n=>String(n).padStart(2,'0')).join(':')+(dec?'.'+total%10:'');
};
const range = x => `${clock(x.start,true)} – ${clock(x.end,true)}`;
const action = (kind, label, icon, css='btn sm', attrs='') => `<button type="button" class="${css}" data-action="${kind}" ${attrs}>${icon?svg(icon):''}${h(label)}</button>`;
const icon = (kind, label, name, attrs='') => action(kind,'',name,'icon',`aria-label="${h(label)}" title="${h(label)}" ${attrs}`);
const download = (id, label='导出') => `<a class="btn" href="/api/export/${enc(id)}" title="下载 Markdown 文档" download>${svg('download')}${label}</a>`;
const blank = (title, sub='', button='') => `<section class="blank">${svg('film',31)}<h3>${h(title)}</h3>${sub?`<p>${h(sub)}</p>`:''}${button}</section>`;
const upload = () => action('import','导入视频','plus','btn primary');
const busy = message => `<div class="loading">${h(message)}</div>`;
const msg = (text, warn=false) => text?`<div class="notice${warn?' warn':''}">${svg('info')}<span>${h(text)}</span></div>`:'';
let toastTimer;
function toast(text,warn=false) {
  const el=$('#toast'); el.classList.toggle('error',!!warn); el.textContent=text; el.hidden=false;
  // A native dialog uses the top layer, including its own toast.
  if(dialog.open)dialog.append(el);
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>{el.hidden=true;document.body.append(el)},3300);
}
dialog.addEventListener('close',()=>document.body.append($('#toast')));
async function request(url,payload=null) {
  const response = await fetch(url,payload ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)} : {cache:'no-store'});
  let data;
  try{data=await response.json()}catch{throw Error('服务未返回有效数据，请确认本机服务运行正常。')}
  if (!response.ok || data.error) throw Error(data.error || '请求失败 '+response.status);
  return data;
}
async function copyText(value) {
  if(!value) return toast('暂无可复制的内容');
  try{ await navigator.clipboard.writeText(value) }
  catch{
    const area=document.createElement('textarea');
    area.value=value; area.style.cssText='position:fixed;left:0;top:0;opacity:0';
    (dialog.open?dialog:document.body).append(area); area.select();
    const ok=document.execCommand('copy'); area.remove();
    if(!ok)return toast('自动复制受限，请手动选择文本复制');
  }
  toast('已复制到剪贴板');
}

let cases=[],gpt=false,selected='',detail=null,view='library',tab='analysis',routeSeq=0;
let shotIndex=0, liveTasks=0;
const lastLibrary = new Map(), measurements = new Map();
let catalogueVersion=0, lastPage='',lastReported=-1;
const bridge=()=>window.webkit?.messageHandlers;
function remixAction(id,small=false){
  const style='btn primary'+(small?' sm':'');
  return bridge()?.jadeRemix
    ? action('remix','用这条仿创','pen',style,`data-id="${h(id)}"`)
    : `<a class="${style}" href="#create/${enc(id)}">${svg('pen')}以此试写</a>`;
}

function notifyHost(channel,payload){
  const handler=bridge()?.[channel];
  if(!handler)return;
  try{handler.postMessage(payload)}catch(e){console.warn('FVideo 通信失败',channel,e.message)}
}
function activity(){
  const running=liveTasks+jobs.filter(j=>['waiting','running'].includes(j.status)).length;
  if(lastReported!==running){lastReported=running;notifyHost('jadeActivity',{running})}
}
function pauseMedia(){
  $$('video,audio',main).forEach(v=>v.pause());
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)pauseMedia()});
window.addEventListener('pagehide',pauseMedia);
function sendDraft(draft){
  if(!draft || (!draft.copy&&!draft.prompt))return toast('尚无可发送的稿件',true);
  try{
    native().postMessage({title:String(draft.title||''),copy:String(draft.copy||''),prompt:String(draft.prompt||'')});
    toast('已送到 FVideo');
  }catch{toast('未能送到 FVideo，可先复制全文。',true)}
}
let scope='all', indexFingerprint='';
const featuredPending=new Set();
function catalogueInfo(){
  const unique=new Set(cases.map(c=>c.template_id||c.id)).size;
  const baseline=new Set(cases.filter(c=>c.source==='library').map(c=>c.template_id||c.id)).size;
  const latest=cases.filter(c=>c.source==='import').sort((x,y)=>(+y.template_no||0)-(+x.template_no||0))[0];
  return {total:unique,versions:cases.length,baseline,latest,featured:cases.filter(c=>c.featured).length,
    label:unique+' 套模板 · '+cases.length+' 个版本'};
}
function featureButton(c,compact=false){
  if(!c)return '';
  const label=c.featured?'已确认爆款':'标记爆款';
  return action('featured',label,'star','btn featured-button'+(compact?' sm':''),`data-id="${h(c.id)}" title="${c.featured?'取消爆款标记':'将此版本标为爆款'}" aria-pressed="${!!c.featured}" ${featuredPending.has(c.id)?'disabled':''}`);
}
async function changeFeatured(id){
  const c=cases.find(r=>r.id===id);
  if(!c||featuredPending.has(id))return;
  featuredPending.add(id);
  $$('[data-action=featured]').forEach(b=>{if(b.dataset.id===id)b.disabled=true});
  try{
    const updated=await request('/api/featured',{id,featured:!c.featured});
    if(updated.id!==id||typeof updated.featured!=='boolean')throw Error('服务器没有确认标记状态');
    c.featured=updated.featured;
    const found=cases.find(r=>r.id===id);
    if(found)found.featured=updated.featured;
    if(detail?.id===id)detail.featured=updated.featured;
    toast(updated.featured?'此版本已标记为爆款':'已取消此版本的爆款标记');
  }catch(error){toast(error.message,true)}
  finally{
    featuredPending.delete(id);renderList();
    $$('[data-action=featured]').forEach(b=>{if(b.dataset.id===id)b.outerHTML=featureButton(c,b.classList.contains('sm'))});
    window.JadeLive?.catalogue?.(cases);
    loadCases().catch(()=>{});
  }
}
const current = () => cases.find(x=>x.id===selected);
const textMap = {source:'来源',author:'账号',region:'地区',theme:'母题'};
const caseLink = id => '#library/'+enc(id);
const resetFilter = () => {scope='all';$('#query').value=''; formKeys.forEach(k=>$('#'+k).value='')};
const filters = () => Object.fromEntries(formKeys.map(k=>[k,$('#'+k).value]).filter(([,v])=>v));
function renderList(focus=false) {
  const q=$('#query').value.trim().toLowerCase(), active=filters(), terms=q.split(/\s+/);
  const index=catalogueInfo();
  $('#template-summary').innerHTML=`<b>${h(index.label)}</b>${index.latest?`<a href="${caseLink(index.latest.id)}" title="${h(index.latest.title)}">最新入库 · ${h(index.latest.template_no||'')} ${h(index.latest.title)}</a>`:''}`;
  $$('.lib-scope button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.scope===scope)));
  const filtered=cases.filter(c=>(scope==='all'||scope==='featured'&&c.featured||scope==='new'&&c.source==='import')&&Object.entries(active).every(([k,v])=> c[k]===v) && terms.every(t=>[c.id,c.title,c.theme,c.hook,c.author,c.region,c.source_brand,c.filename,c.template_no,c.version_label].join(' ').toLowerCase().includes(t)));
  const used=Object.keys(active).length>0;
  $('#count').hidden=filtered.length===cases.length;
  $('#count').textContent='找到 '+filtered.length+' 个版本';
  $('#active-filters').hidden=!used;
  $('#filter').classList.toggle('hot',used);
  $('#active-filters').innerHTML=Object.keys(active).map(k=>`<button class="pill" data-clear="${k}">${h($('#'+k).selectedOptions[0].textContent)} ${svg('x',13)}</button>`).join('')+action('reset','重置','','btn sm plain');
  $('#items').innerHTML = filtered.map(c=>`
    <a class="entry" href="${caseLink(c.id)}" ${selected===c.id?'aria-current="true"':''}>
      <div class="cover">${img(c.cover,'',true)}${c.duration?`<time>${clock(c.duration)}</time>`:''}</div>
      <div class="entry-content">
        <strong>${h(c.title||c.id)}</strong>
        <span class="entry-meta">${h([c.source==='import'&&c.template_no?'模板 '+c.template_no:c.id,c.version_label,c.author,c.region].filter(Boolean).join(' · '))}</span>
        <small>${c.featured?'<b>已确认爆款</b> ':''}${c.id===index.latest?.id?'<b>最新入库</b> ':''}${h(c.status==='measured'?'本地初拆':c.theme || (c.source==='import'?'新导入':'原片'))}</small>
      </div>
    </a>`).join('') || (cases.length ? blank('没有匹配的视频','试试其他关键词或筛选条件。',action('reset','清除筛选','repeat')) : blank('暂无视频','',upload()));
  if(focus) revealEntry();
}
function revealEntry(){
  const container=$('#items'), target=$('.entry[aria-current]',container);
  if(!target)return;
  const a=target.getBoundingClientRect(), b=container.getBoundingClientRect();
  if(a.top<b.top || a.bottom>b.bottom)container.scrollTop += a.top-b.top-18;
}
async function loadCases(){
  const epoch=++catalogueVersion;
  const data=await request('/api/cases');
  if(epoch!==catalogueVersion)return;
  const fingerprint=JSON.stringify(data);
  if(indexFingerprint===fingerprint&&indexFingerprint)return;
  indexFingerprint=fingerprint;
  cases.splice(0,cases.length,...(data.cases||[]));gpt=!!data.gpt;
  if(!current())selected=cases.find(c=>c.featured)?.id||cases[0]?.id||'';
  formKeys.slice(1).forEach(key=>{
    const el=$('#'+key),prev=el.value;
    const values=Array.from(new Set(cases.map(x=>x[key]).filter(Boolean)));
    el.innerHTML=`<option value="">全部${textMap[key]}</option>`+values.map(v=>`<option>${h(v)}</option>`).join('');
    if(values.includes(prev))el.value=prev;
  });
  renderList(true);
  if(detail?.id===selected&&current()&&view==='library'){
    const c=current();
    if(c.featured!==detail.featured||c.version_label!==detail.version_label||c.template_no!==detail.template_no){
      detail.featured=c.featured;detail.version_label=c.version_label;detail.template_no=c.template_no;
      if($('#video'))renderDetail(true);
    }
  }
  window.JadeLive?.catalogue?.(cases);
}
$('#query').oninput=()=>renderList();
$('#filters').onchange=()=>renderList();
$('#filter').onclick=()=>{
  $('#filters').hidden=!$('#filters').hidden;
  $('#filter').setAttribute('aria-expanded',String(!$('#filters').hidden));
};
function hideSidebar(){document.body.classList.remove('show-library')}
$('#shade').onclick=hideSidebar;
function navigate(hash) {if(location.hash===hash)route();else location.hash=hash}
function saveLibrary(){
  const player=$('#video');
  if(!player||!detail)return;
  lastLibrary.set(detail.id,{time:player.currentTime,tab,y:$('#content')?.scrollTop||0,
    scroll:main.scrollTop,track:$('.strip')?.scrollLeft||0});
}
function restoreLibrary(){
  const saved=lastLibrary.get(detail.id);
  if(!saved)return;
  const video=$('#video');
  if(saved.time>0){
    const seek=()=>{if(video.isConnected){video.currentTime=saved.time;updateTime(saved.time,true)}};
    if(video.readyState>=1)seek();else video.addEventListener('loadedmetadata',seek,{once:true});
  }
  $('#content').scrollTop=saved.y;
  if($('.strip'))$('.strip').scrollLeft=saved.track;
  main.scrollTop=saved.scroll;
}
async function route(){
  const seq=++routeSeq;
  const [name,raw=''] = location.hash.slice(1).split('/');
  if(name==='create'&&bridge()?.jadeRemix){
    location.replace('#library'+(/^[A-Za-z0-9_-]{1,64}$/.test(raw)?'/'+raw:''));return;
  }
  const dest = ['library','summary','live','create'].includes(name)?name:'library';
  const id = /^[A-Za-z0-9_-]{1,64}$/.test(raw)?raw:'';
  const prior=view;
  if(prior==='library')saveLibrary();
  pauseMedia();
  if(dialog.open)dialog.close();
  $('#drop-overlay').hidden=true;
  if(prior==='create')storeCreator();
  if(prior==='live')window.JadeLive?.unmount?.();
  view=dest;
  hideSidebar();
  document.body.dataset.view=view;
  document.body.classList.toggle('embedded',!!bridge()?.jadeRoute);
  document.body.classList.toggle('remix',!!bridge()?.jadeRemix);
  $$('[data-view]', $('.topbar nav')).forEach(a=>{if(a.dataset.view===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});
  const hash=location.hash;
  if(hash!==lastPage||seq===1){lastPage=hash;notifyHost('jadeRoute',{page:view,hash})}
  activity();
  main.scrollTop=0;document.documentElement.scrollTop=0;
  try {
    if(seq>1){
      try{await loadCases()}catch(error){if(!cases.length)throw error}
      if(seq!==routeSeq)return;
    }
    if(view==='summary'){
      main.innerHTML=busy('正在统计全部视频…');
      const stats=await request('/api/summary');
      if(seq===routeSeq)renderSummary(stats);
    } else if(view==='create'){
      renderCreator(id||creator.id||selected);
    } else if(view==='live'){
      main.replaceChildren();
      if(!window.JadeLive?.mount)throw Error('实时拆解暂未加载，请刷新重试。');
      await window.JadeLive.mount({main,id,cases,gpt});
    } else {
      if(id&&!cases.some(c=>c.id===id))throw Error('没有找到对应视频，请从视频库重新选择。');
      if(id)selected=id;
      if(!selected){main.innerHTML=blank('导入第一条视频','本地提取分镜和口播，也可选择 GPT 深度拆解。',upload());return}
      if(id&&id!==detail?.id&&!$('.entry[href="'+caseLink(id)+'"]')){resetFilter();renderList()}
      $$('.entry').forEach(a=>{if(a.hash===caseLink(selected))a.setAttribute('aria-current','true');else a.removeAttribute('aria-current')});
      revealEntry();
      main.innerHTML=busy('读取原片与分析…');
      const data=await request('/api/case/'+enc(selected));
      if(seq!==routeSeq)return;
      tab=lastLibrary.get(data.id)?.tab||'analysis';
      detail=data;renderDetail();restoreLibrary();
    }
  }catch(error){
    if(seq===routeSeq)main.innerHTML=blank('加载失败',error.message,action('retry','重试','repeat'));
  }
}

const tabNames={analysis:'内容洞察',compare:'两版对照',shots:'原片分镜',transcript:'原片口播',archive:'原有方案',draft:'升级稿'};
const shortActions=() => action('show-library','视频库','list','btn mobile-library');
function renderDetail(preserve=false){
  const c=detail, shots=c.shots||[], dur=+c.duration||0;
  if(!preserve)shotIndex=0;
  const tabs=Object.keys(tabNames).filter(k=>(k!=='archive'||c.copy||c.prompt)&&(k!=='compare'||c.comparison));
  if(!tabs.includes(tab))tab='analysis';
  const metadata=[c.template_no?'模板 '+c.template_no:'',c.version_label,c.source_brand&&'原片 '+c.source_brand,c.author,c.region,c.theme,c.hook].filter(Boolean);
  const markup=`
  <div class="detail">
    <header class="case-head">
      <div class="case-title">
        <div class="eyebrow">${shortActions()}<b>${h(c.id)}</b>${metadata.map(t=>`<span>${h(t)}</span>`).join('')}</div>
        <div class="title-versions"><h1>${h(c.title || c.filename || c.id)}</h1>
          ${c.related_id?`<a href="${caseLink(c.related_id)}" class="btn sm">${svg('repeat',14)}切换${h(cases.find(x=>x.id===c.related_id)?.version_label||'版本')} · ${h(c.related_id)}</a>`:''}</div>
      </div>
      <div class="actions">${featureButton(c)}${download(c.id)}<a class="btn" href="#live/${enc(c.id)}">${svg('pulse')}实时分析</a>${remixAction(c.id)}</div>
    </header>
    <div id="active-progress" hidden></div>
    <div class="stage">
      <div class="player" id="player">
        <video id="video" preload="metadata" playsinline muted poster="${local(c.cover||shots[0]?.image)}" ${local(c.video)?`src="${local(c.video)}"`:''} aria-label="${h(c.title)}原片"></video>
        <div class="video-tag">原片 · ${seconds(dur)}</div>
        <button data-action="play" class="big-play" aria-label="播放原片">${svg('play',26)}</button>
        <div class="video-error" hidden>暂时无法播放此格式，可通过分镜逐段查看。</div>
        <div class="player-controls">
          <input id="seek" type="range" min="0" max="${dur||1}" step="0.01" value="0" aria-label="视频播放进度">
          <div class="row">
            ${icon('play','播放','play','id="play"')}
            <time id="playtime">00:00 / ${clock(dur)}</time>
            ${icon('mute','打开原声','mute','id="mute"')}${icon('expand','全屏','expand')}
          </div>
        </div>
      </div>
      <article class="sheet">
        <div class="tabs" role="tablist" aria-label="拆解内容">${tabs.map(k=>`<button id="t-${k}" role="tab" data-tab="${k}" aria-controls="content">${k==='draft'?svg('sparkle',15):''}${tabNames[k]}</button>`).join('')}</div>
        <div id="content" role="tabpanel" tabindex="0"></div>
      </article>
    </div>
    ${shots.length?`
    <section class="timeline">
      <header class="row">
        <h2>${svg('film',19)}镜头时间轴 <small>${shots.length} 镜</small></h2>
        <div class="actions"><span id="shot-time"></span>${action('frame','看大图','expand','btn sm')}${icon('prevShot','上一镜','left')}${icon('nextShot','下一镜','right')}</div>
      </header>
      <div class="strip">${shots.map((s,i)=>`<button data-shot="${i}" class="frame" aria-label="跳到第 ${i+1} 镜，${range(s)}" title="${h([range(s),s.description||s.speech].filter(Boolean).join(' · '))}"><div>${img(s.image,'',i>15)}<span>${String(i+1).padStart(2,'0')}</span></div><time>${clock(s.start,true)}</time></button>`).join('')}</div>
    </section>`:''}
    <footer class="source"><details><summary>来源与拆解记录</summary>
      ${c.filename?`<p>原片文件　${h(c.filename)}</p>`:''}
      <p>原片来源　${h([c.source_brand,c.author].filter(Boolean).join(' · ')||'本地导入')}</p>
      <p>实测时长　${seconds(c.duration)}${+c.target>0?'　·　原有方案时长　'+seconds(c.target):''}</p>
      <p>口播来源　${h(c.transcript_source||'未转写')}${c.model?'　·　分析　'+h(c.model):''}</p>
      <p>镜头由画面变化估计，口播时间以实听为准。</p>
    </details>${analyzeButton()}</footer>
  </div>`;
  if(preserve && $('#video')){
    const fresh=document.createElement('template');
    fresh.innerHTML=markup;
    const sourceOpen=$('.source details').open;
    for(const selector of ['.case-head','.source']){
      $(selector).replaceWith($(selector,fresh.content));
    }
    $('.source details').open=sourceOpen;
    $$('.frame').forEach((el,i)=>{
      const s=shots[i];
      if(s)el.title=[range(s),s.description||s.speech].filter(Boolean).join(' · ');
    });
    const panel=$('#content'), y=panel.scrollTop;
    if(!$('.metrics-form[data-dirty]') || !c.draft?.key || $('.metrics-form')?.dataset.key!==c.draft.key){
      setTab(tab); panel.scrollTop=y;
    }
    updateJobs();return;
  }
  main.innerHTML=markup;
  setTab(tab);updateJobs();
  const video=$('#video'), seek=$('#seek'), player=$('#player');
  video.muted=true;
  video.onclick=playVideo;
  video.onloadedmetadata=()=>{if(Number.isFinite(video.duration))seek.max=video.duration};
  video.ontimeupdate=()=>{if(video.isConnected)updateTime(video.currentTime)};
  video.onplay=video.onpause=()=>{
    if(!video.isConnected)return;
    player.classList.toggle('playing',!video.paused);
    setIcon($('#play'),video.paused?'播放':'暂停',video.paused?'play':'pause');
  };
  video.onvolumechange=()=>video.isConnected&&setIcon($('#mute'),video.muted?'打开原声':'静音',video.muted?'mute':'volume');
  video.onerror=()=>{
    if(!video.isConnected)return;
    $('.video-error').hidden=false;$('.big-play').hidden=true;
  };
  if(!local(c.video))video.onerror();
  seek.oninput=()=>{video.currentTime=+seek.value;updateTime(+seek.value)};
  updateTime(0,true);
}
async function refreshDetail(id) {
  if(view!=='library'||selected!==id||detail?.id!==id||!$('#video'))return;
  const seq=routeSeq;
  const updated=await request('/api/case/'+enc(id));
  if(seq!==routeSeq || detail?.id!==id || !$('#video'))return;
  detail=updated;renderDetail(true);
}
function setIcon(el,label,name){el.innerHTML=svg(name);el.title=label;el.setAttribute('aria-label',label)}
function playVideo(){
  const v=$('#video'); if(!v)return;
  if(v.paused)v.play().catch(()=>toast('当前环境无法播放此视频，请检查原片文件和格式。'));else v.pause();
}
function updateTime(time,force=false){
  const seek=$('#seek'); if(!seek)return;
  seek.value=time; seek.style.setProperty('--pos',(100*time/+seek.max||0)+'%');
  $('#playtime').textContent=clock(time)+' / '+clock(+seek.max);
  const shots=detail.shots||[];
  if(!shots.length)return;
  const pos=shots.findIndex(s=>s.end>time+.001);
  const i=pos===-1?shots.length-1:pos;
  if(!force&&shotIndex===i)return;
  shotIndex=i;
  $$('[data-shot]').forEach(node=>{if(+node.dataset.shot===i)node.setAttribute('aria-current','true');else node.removeAttribute('aria-current')});
  $('#shot-time').textContent=`第 ${i+1} 镜　${range(shots[i])}`;
  $('[data-action=prevShot]').disabled=i===0;
  $('[data-action=nextShot]').disabled=i===shots.length-1;
  const strip=$('.strip'), frame=$('.frame[aria-current]');
  if(frame.offsetLeft<strip.scrollLeft || frame.offsetLeft+frame.offsetWidth>strip.scrollLeft+strip.clientWidth)
    strip.scrollLeft=frame.offsetLeft-(strip.clientWidth-frame.offsetWidth)/2;
  if(tab==='shots'){
    const panel=$('#content'), segment=$('.segment[aria-current]');
    if(!segment)return;
    const p=panel.getBoundingClientRect(),s=segment.getBoundingClientRect();
    if(s.top<p.top||s.bottom>p.bottom)panel.scrollTop+=s.top-p.top-12;
  }
}
function jump(i,show=true){
  const shot=detail?.shots?.[i], video=$('#video');if(!shot||!video)return;
  const time=+shot.start+Math.min(.05,(shot.end-shot.start)/3);
  if(show && tab!=='shots')setTab('shots');
  video.currentTime=time; updateTime(time,true);
  if(window.innerWidth<=700&&$('#player').getBoundingClientRect().bottom<=0)$('#player').scrollIntoView({block:'center'});
}
function analyzeButton() {
  const existing=!!detail?.analysis?.verdict;
  const active=jobs.some(j=>j.id===detail?.id && j.kind!=='create' && j.status==='running');
  if(active)return action('jobs','查看拆解进度','list','btn');
  return action('analyze',existing?'重新拆解':'GPT 深度拆解',existing?'repeat':'sparkle','btn',gpt?'':'disabled title="本机尚未连接 Codex"');
}
function block(title,text,name,sub=''){
  if(!text)return '';
  return `<section class="text-block"><header class="row"><h3>${h(title)}</h3>${action('copy','复制','copy','btn plain sm',`data-key="${name}"`)}</header>${sub?`<small>${h(sub)}</small>`:''}<p class="prose">${h(text)}</p></section>`;
}
function insight(){
  const c=detail, a=c.analysis||{};
  const categories={hook:'开场钩子',audience:'目标受众',structure:'叙事结构',strength:'亮点',weakness:'流失风险',upgrade:'改进方向'};
  if(c.source_cta) categories.source_cta='原片引导';
  const fields=Object.keys(categories).filter(k=>a[k]||k==='source_cta');
  const warnings=(c.warnings||[]).filter(Boolean).map(w=>msg(w,true)).join('');
  const running=jobs.find(j=>j.id===c.id && j.kind!=='create' && j.status==='running');
  if(!fields.length && !a.verdict)return `
    ${warnings}
    <div class="overview"><h3>原片信息</h3>
      <p>实测 ${seconds(c.duration)}，识别出 ${c.shots?.length||0} 个镜头。${c.transcript?'可前往「原片口播」核对转写内容。':''}</p>
    </div>
    ${running?blank('正在拆解，可以先看分镜',running.message,analyzeButton()):blank('可继续深度拆解',gpt?'结合画面和口播，分析开场、受众、流失风险并生成升级稿。':'本机 GPT 尚未连接，可先查看分镜与口播。',analyzeButton())}`;
  return `
    ${a.verdict?`<section class="overview"><h3>${svg('sparkle')}${c.model?'拆解结论':'整体判断'}</h3><p>${h(a.verdict)}</p></section>`:''}
    <dl class="insights">${fields.map(k=>`<div><dt>${categories[k]}</dt><dd>${h(k==='source_cta'?c.source_cta:a[k])}</dd></div>`).join('')}</dl>
    ${typeof c.experiment==='string'?block('验证建议',c.experiment,'experiment'):''}
    ${warnings}
    <div class="row note"><small>${h(c.model||'内容分析')} · 未计入实际投放数据</small>${action('copy','复制洞察','copy','btn plain sm','data-key="analysis"')}</div>`;
}
function comparisonPane(c) {
  const p=c.comparison;
  const toCue=(id,time,description)=>'<button class="cut-point" data-cut="'+id+'" data-cue="'+time+'" aria-pressed="'+(c.id===id)+'"><b>'+svg('play',12)+id+' · '+Number(time).toFixed(2)+' 秒</b><span>'+h(description)+'</span></button>';
  const stats=p.measures.map(row=>'<tr>'+row.map(cell=>'<td>'+h(cell)+'</td>').join('')+'</tr>').join('');
  return '<section class="overview"><h3>同一句开场，两种剪法</h3><p>'+h(p.overview)+'</p></section>'+
    '<table class="cuts"><thead><tr><th>观察项</th><th>P04 长版</th><th>N04 短版</th></tr></thead><tbody>'+stats+'</tbody></table>'+
    '<p class="note">点击两版的时间，可切换原片并定位到对应画面。</p>'+
    p.cues.map(([title,at,a,bt,b,tip])=>'<section class="cut-group"><h3>'+h(title)+'</h3><div>'+toCue('P04',at,a)+toCue('N04',bt,b)+'</div><p>'+h(tip)+'</p></section>').join('')+
    '<section class="overview"><h3>给花花的试拍建议</h3><p>'+h(p.test)+'</p></section><p class="note">'+h(p.note)+'</p>'+
    metricForm(p.metric_key,true)+
    (p.examples?.length?'<h3 class="cut-title">花花 · 制作台试稿</h3><p class="note">台湾主理人视角。两份试稿的目标不同，拍摄前请对照实际商品与展厅。</p>':'')+
    (p.examples||[]).map(x=>'<details class="cut-example"><summary>'+h(x.skeleton_short_tag)+' · '+h(x.duration)+' 秒</summary><strong>'+h(x.title)+'</strong><p>'+h(x.copywriting)+'</p><details><summary>完整分镜提示词</summary><div class="prose">'+h(x.video_prompt)+'</div></details></details>').join('')+
    download('mixue','导出两版对照');
}
function viewCue(id,time){
  if(!detail?.comparison||![detail.id,detail.related_id].includes(id)||!Number.isFinite(time))return;
  if(id!==detail.id){
    lastLibrary.set(id,{tab:'compare',time,y:$('#content').scrollTop,track:0,scroll:main.scrollTop});
    navigate(caseLink(id));
  }else{
    const video=$('#video');
    video.pause();
    const seek=()=>{if(video.isConnected){video.currentTime=time; updateTime(time,true)}};
    if(video.readyState>=1)seek();else video.addEventListener('loadedmetadata',seek,{once:true});
  }
}
function setTab(name){
  const c=detail;
  tab=name;
  $$('.tabs button').forEach(el=>{const active=el.dataset.tab===tab;el.setAttribute('aria-selected',String(active));el.tabIndex=active?0:-1});
  const panel=$('#content');
  panel.setAttribute('aria-labelledby','t-'+tab); panel.scrollTop=0;
  if(tab==='analysis') panel.innerHTML=insight();
  if(tab==='compare'&&c.comparison){panel.innerHTML=comparisonPane(c);bindMetrics()}
  if(tab==='transcript'&&c.transcript_source==='等待转写'){panel.innerHTML=busy('等待本机语音转写…');return}
  if(tab==='transcript')panel.innerHTML=`
    ${c.corrected?block('原片口播参考',c.corrected,'corrected','GPT 对照字幕校订，逐字引用前请核听原声。')+(c.transcript?`<details><summary>展开原始机器转写</summary>${block('机器转写',c.transcript,'transcript',c.transcript_source||'')}</details>`:''):block('原片口播',c.transcript,'transcript',c.transcript_source||'') || blank('没有转写内容','可直接播放原片，或前往「原片分镜」对照画面。')}
    ${(c.warnings||[]).map(w=>msg(w,true)).join('')}
    ${c.filename?`<small class="filename">原片文件　${h(c.filename)}</small>`:''}`;
  if(tab==='archive')panel.innerHTML=`
    <div class="note">拾花集珠宝 · 资料库原有改写方案${c.target?' · 计划 '+seconds(c.target):''}${c.cta?' · 留言口令「'+h(c.cta)+'」':''}</div>
    ${c.audit?`<section class="overview"><h3>${svg('sparkle')}原稿复盘</h3><p>${h(c.audit)}</p></section>`:''}
    ${block('改写口播',c.copy,'copy')}${block('视频提示词',c.prompt,'prompt')}`;
  if(tab==='draft') panel.innerHTML=c.draft?.copy||c.draft?.prompt ? `<div class="note">拾花集珠宝 · 花花 · 新版创作方案${c.draft.seconds?' · '+seconds(c.draft.seconds):''}</div>`+renderDraft(c.draft) : blank('暂未生成升级稿','在 GPT 拆解后查看文案、分镜和提示词。',analyzeButton());
  if(tab==='draft')bindMetrics();
  if(tab==='shots') {
    const segments=(c.shots||[]).map((s,i)=>`
      <button class="segment" data-shot="${i}" ${i===shotIndex?'aria-current="true"':''}>
        ${img(s.image,'',i>5)}
        <span>
          <strong>镜头 ${i+1} <time>${range(s)}</time></strong>
          ${s.description?`<span>${h(s.description)}</span>`:''}
          ${s.speech?`<span class="speech">口播　${h(s.speech)}</span>`:''}
          ${!s.description&&!s.speech?'<small>暂无镜头描述</small>':''}
        </span>
      </button>`).join('');
    const reconstructed=c.source_prompt?`<details><summary>原片镜头提示词 · 画面反推</summary>${block('拍法与节奏',c.source_prompt,'source_prompt','依照可见画面和时间轴推演，无法获知原作者实际输入的提示词。')}</details>`:'';
    panel.innerHTML=segments?`<div class="row note">点击分镜定位原片${action('copy','复制分镜','copy','btn sm plain','data-key="shots"')}</div>${reconstructed}${segments}`:blank('暂无分镜');
    updateTime($('#video')?.currentTime||0,true);
  }
}
function shotText(shots=[]){
  return shots.map((x,i)=>[`镜头 ${i+1} · ${range(x)}`,x.visual||x.description,x.speech&&'口播　'+x.speech].filter(Boolean).join('\n')).join('\n\n');
}
const draftText = d => [d.title,d.reference,d.copy&&'## 口播文案\n\n'+d.copy,d.shots?.length&&'## 逐镜脚本\n\n'+shotText(d.shots),d.prompt&&'## 视频提示词\n\n'+d.prompt,d.test&&'## A/B 测试\n\n'+d.test].filter(Boolean).join('\n\n');
const native = () => window.webkit?.messageHandlers?.jadeDraft;
const activeDraft = () => (view==='live'?window.JadeLive?.draft?.():view==='create'?results[output]:detail?.draft)||{};
function renderDraft(d) {
  return `
    <div class="draft-top">
      <h3>${h(d.title||'创作方案')}</h3>
      <div class="actions">
        ${native() ? action('send','送到 FVideo','arrow','btn primary sm') : action('save','保存稿件','download','btn sm')}
        ${action('copy','复制全文','copy','btn sm','data-key="draft"')}
      </div>
    </div>
    ${d.reference?`<div class="note">参考　${h(d.reference)}</div>`:''}
    ${block('口播文案',d.copy,'draft-copy')}
    ${d.shots?.length?`<section class="text-block">
      <header class="row"><h3>逐镜脚本</h3>${action('copy','复制分镜','copy','btn plain sm','data-key="draft-shots"')}</header>
      ${d.shots.map((s,i)=>`<div class="script"><b>${String(i+1).padStart(2,'0')}　<time>${range(s)}</time></b><p>${h(s.visual)}</p>${s.speech?`<p class="speech">口播　${h(s.speech)}</p>`:''}</div>`).join('')}
    </section>`:''}
    ${block('视频提示词',d.prompt,'draft-prompt')}
    ${block('A/B 测试',d.test,'draft-test')}
    ${metricForm(d.key)}`;
}
function getText(key){
  const d=activeDraft();
  if(key==='draft')return draftText(d);
  if(key==='draft-shots')return shotText(d.shots);
  if(key.startsWith('draft-'))return d[key.slice(6)];
  if(key==='shots')return shotText(detail.shots);
  if(key==='analysis')return [detail.title,...$$('.overview,.insights>div').map(x=>x.innerText)].join('\n\n');
  return detail[key];
}
function saveDraft(){
  const d=activeDraft();
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([draftText(d)],{type:'text/markdown;charset=utf-8'}));
  link.download=(d.title||'创作稿').replace(/[\\/:*?"<>|]/g,'-').slice(0,60)+'.md'; link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}

function renderSummary(stats) {
  const count=Number(stats.count)||0;
  const metrics=[['收录视频',count,'条'],['实测时长中位数',+Number(stats.median||0).toFixed(1),'秒'],['识别镜头',stats.shots||0,'镜'],['覆盖地区',stats.regions?.length||0,'个']];
  const group=(k,title)=>{
    const values=[...(stats[k]||[])].sort((a,b)=>b.count-a.count), top=values[0]?.count||1;
    const rows=values.map(v=>`
      <button data-pick="${k.slice(0,-1)}" data-value="${h(v.name)}" title="查看${h(v.name)}的全部视频">
        <span>${h(v.name)}</span><span class="bar"><i style="width:${Math.max(1,v.count/top*100)}%"></i></span><b>${+v.count}</b>
      </button>`);
    return `<section class="bars"><h3>${h(title)}<small>${values.length}</small></h3>${rows.slice(0,5).join('')}${rows.length>5?`<details><summary>其余 ${rows.length-5} 项</summary>${rows.slice(5).join('')}</details>`:''}</section>`;
  };
  main.innerHTML=`
    <div class="wide">
      <header class="case-head"><div><h1>全库综合评价</h1><p class="note">${Number.isFinite(stats.ready)?catalogueInfo().label+' · GPT 已拆解 '+stats.ready+' / '+count+' 条。':''}留存与转化效果需要投放数据验证。</p></div>${download('all','导出报告')}</header>
      <div class="metrics">${metrics.map(([k,v,u])=>`<div><span>${k}</span><strong>${h(v)}<small>${u}</small></strong></div>`).join('')}</div>
      <section class="distributions">${group('themes','母题分布')}${group('regions','地区分布')}${group('authors','来源账号')}</section>
      <div class="reading">
        <section><h2>关键发现</h2>
          ${(stats.insights||[]).map((x,i)=>`<article><b>${String(i+1).padStart(2,'0')}</b><div><h3>${h(x.title)}</h3><p class="prose">${h(x.text)}</p></div></article>`).join('') || '<p>暂无分析结果</p>'}
        </section>
        <section class="suggestions"><h2>${svg('sparkle')}下一轮创作</h2>
          ${(stats.actions||[]).map(x=>`<p class="prose">${h(x)}</p>`).join('')}
          <a class="btn primary" href="#library">挑选参考片 ${svg('arrow')}</a>
        </section>
      </div>
    </div>`;
}

// The stand-alone browser can draft one script without entering the Studio queue.
let creator={},results=[],output=0;
const sameDraft=(x,y)=>x.key&&y.key?x.key===y.key:x.copy===y.copy&&x.prompt===y.prompt;
function storeCreator(){
  const form=$('#create-form');
  if(form)creator=Object.fromEntries(new FormData(form).entries());
}
function renderCreator(id){
  if(bridge()?.jadeRemix)return;
  const ref=cases.find(c=>c.id===id)||current();
  if(!ref){main.innerHTML=blank('请先添加一个参考视频','',upload());return}
  const c={goal:'留住观众，促成评论、询价或到店',region:ref.region||'',seconds:22,brief:'',...creator,id:ref.id};
  if(creator.id&&creator.id!==ref.id)c.region=ref.region||c.region;
  const label=(key,title,other='')=>`<label>${title}<input name="${key}" value="${h(c[key])}" ${other||'type="text" maxlength="100"'} required></label>`;
  main.innerHTML=`
    <div class="wide">
      <header class="case-head"><div><h1>文案试写</h1><p class="note">生成口播、分镜与视频提示词，保存在本机。网页试写不会加入 FVideo 制作队列。</p></div></header>
      <div class="creator">
        <form id="create-form">
          <label>参考视频<select name="id">${cases.map(t=>`<option value="${h(t.id)}" ${t.id===ref.id?'selected':''}>${h(t.id+' · '+t.title)}</option>`).join('')}</select></label>
          <a id="reference" href="${caseLink(ref.id)}"></a>
          <div class="fixed-profile"><strong>拾花集珠宝</strong>翡翠　·　主播花花</div>
          <div class="pair ratio">${label('region','目标地区')}${label('seconds','秒数','type="number" min="10" max="60" step="1"')}</div>
          ${label('goal','转化目标','type="text" maxlength="300"')}
          <label>选款与创作要求<textarea name="brief" maxlength="2500" rows="5" required placeholder="写明要拍的产品、观众关注的问题、可验证的卖点及拍摄限制。请只填写已确认的价格与活动。">${h(c.brief)}</textarea></label>
          <p class="note">${gpt?'使用本机 Codex 登录生成，向 GPT 发送参考内容与上述要求，消耗账号额度。':'本机 GPT 尚未连接，请确认 Codex 登录。'}</p>
          <button type="submit" class="btn primary" ${gpt?'':'disabled'}>${svg('sparkle')}生成新稿</button>
        </form>
        <section id="result"></section>
      </div>
    </div>`;
  const form=$('#create-form');
  function updateRef(){
    const item=cases.find(x=>x.id===form.elements.id.value);
    if(!item)return;
    const link=$('#reference');
    link.href=caseLink(item.id);
    link.innerHTML=`${img(item.cover)}<span><strong>${h(item.title)}</strong><small>${h([item.author,item.theme,item.hook,seconds(item.duration)].filter(Boolean).join(' · '))}</small></span>${svg('arrow')}`;
  }
  form.elements.id.onchange=updateRef;
  updateRef();
  form.onsubmit=e=>{
    e.preventDefault();storeCreator();
    if(Object.values(creator).some(t=>!t.trim()))return toast('请补充完整创作信息。');
    beginJob('create',{...creator,industry:'翡翠',brand:'拾花集珠宝',host:'花花',seconds:+creator.seconds});
  };
  renderResults();
  refreshDrafts(routeSeq);
}
async function refreshDrafts(seq){
  try{
    const saved=await request('/api/drafts');
    if(!saved.drafts?.length||seq!==routeSeq||view!=='create')return;
    const prior=results[output];
    results=results.filter(x=>!saved.drafts.some(d=>sameDraft(x,d))).concat(saved.drafts).slice(0,30);
    output=Math.max(0,prior?results.findIndex(x=>sameDraft(x,prior)):0);
    if(!$('.metrics-form[data-dirty]'))renderResults();
  }catch(e){if(seq===routeSeq)toast('历史稿件读取失败，'+e.message)}
}
function renderResults(){
  const area=$('#result');if(!area)return;
  const active=jobs.find(j=>j.kind==='create' && j.status==='running');
  const button=$('#create-form [type=submit]');
  button.disabled=!gpt||!!active;
  button.innerHTML=svg('sparkle')+(active?'正在生成…':'生成新稿');
  if(active){
    area.innerHTML=`<div class="centered">${busy('GPT 正在试写')}<div id="creating"></div></div>`;
    updateJobs();return;
  }
  const last=jobs.find(j=>j.kind==='create');
  const failure=last?.status==='error'?msg(last.message,true):'';
  if(!results.length)area.innerHTML=failure+blank('试写稿会显示在这里','生成后可复制口播与逐镜提示词，最近的稿件会保存在本机。');
  else area.innerHTML=failure+`
    <div class="history"><label>最近试写<select id="output">${results.map((d,i)=>`<option value="${i}" ${i===output?'selected':''}>${h([d.created,d.title||'试写稿'].filter(Boolean).join(' · '))}</option>`).join('')}</select></label></div>
    <article class="generated">${renderDraft(results[output])}</article>`;
  bindMetrics();
  if($('#output'))$('#output').onchange=e=>{output=Number(e.target.value);renderResults()};
}

let jobs=[], pending=[],processing=false,jobNumber=0;
function openDialog(title,html,kind){
  $('#modal-title').textContent=title;
  body.innerHTML=html;
  dialog.dataset.kind=kind;
  if(!dialog.open)dialog.showModal();
}
function importDialog(files=[]){
  openDialog('导入视频',`
    <label id="dropzone">
      ${svg('upload',30)}
      <strong>拖入视频或点此选择</strong>
      <small>MP4、MOV、M4V、WebM　·　单条最多 500 MB、5 分钟</small>
      <input type="file" multiple accept=".mp4,.mov,.m4v,.webm" aria-label="选择视频">
    </label>
    <div id="pending"></div>
    <fieldset><legend>拆解方式</legend>
      <label><input type="radio" name="mode" value="gpt" ${gpt?'checked':'disabled'}><span>GPT 深度拆解<small>${gpt?'使用本机 Codex 登录，向 GPT 发送抽帧和转写，消耗账号额度。分析开头、留存、转化并生成升级稿。':'请先在本机登录 Codex。'}</small></span></label>
      <label><input type="radio" name="mode" value="local" ${gpt?'':'checked'}><span>仅本地提取<small>提取分镜、口播和原片信息，稍后可单独进行深度拆解。</small></span></label>
    </fieldset>
    <div class="actions">${action('close','取消','','btn')}${action('start','开始拆解','arrow','btn primary','disabled')}</div>
  `,'import');
  pending=[];
  $('#dropzone input').onchange=e=>{addFiles(e.target.files);e.target.value=''};
  if(files.length)addFiles(files);
}
function addFiles(files){
  const errors=[];
  for(const f of files){
    if(!/\.(mp4|mov|m4v|webm)$/i.test(f.name)||!f.size || f.size>500*1024*1024)errors.push(f.name);
    else if(!pending.some(x=>x.name===f.name&&x.size===f.size&&x.lastModified===f.lastModified))pending.push(f);
  }
  $('#pending').innerHTML=(errors.length?msg('已跳过空文件、不支持的格式或超大文件　'+errors.join('、'),true):'')+
    pending.map((f,i)=>`<div class="row"><span>${h(f.name)}</span><small>${(f.size/1048576).toFixed(1)} MB</small>${icon('remove','移除','x',`data-index="${i}"`)}</div>`).join('');
  const button=$('[data-action=start]');
  button.disabled=!pending.length;button.innerHTML=svg('arrow')+'开始拆解'+(pending.length?`（${pending.length}）`:'');
}
function showJobs(){
  openDialog('任务进度','<div id="jobs-list"></div><p class="note">可收起此窗口继续浏览。排队导入期间请保持工作台打开。</p>','jobs');updateJobs();
}
function jobline(j){
  const label=j.status==='waiting'?'等待导入':j.status==='done'?'已完成':j.status==='error'?'未完成':Math.floor(j.progress)+'%';
  return `<section class="job ${j.status}"><header class="row"><strong>${h(j.name)}</strong><small>${label}</small></header>
    <progress value="${Math.min(100,Math.max(0,+j.progress||0))}" max="100"></progress>
    <p>${h(j.message)}</p>
    ${j.kind==='create'?action('writing','查看试写','arrow','btn sm',`data-index="${j.index}"`):j.id?action('preview',j.status==='done'?'查看拆解':'查看原片','arrow','btn sm',`data-id="${h(j.id)}"`):''}
  </section>`;
}
function updateJobs(){
  activity();
  const active=jobs.filter(j=>['waiting','running'].includes(j.status)).length;
  $('#jobs').hidden=!jobs.length;
  $('#jobs span').textContent=active?`进行中 ${active}`:'任务';
  if($('#jobs-list'))$('#jobs-list').innerHTML=jobs.map(jobline).join('');
  if($('#creating')){
    const current=jobs.find(j=>j.kind==='create'&&j.status==='running');
    if(current)$('#creating').innerHTML=jobline(current);
  }
  const line=$('#active-progress');
  if(line){
    const pending=jobs.find(j=>j.id===selected && j.kind!=='create' && j.status==='running');
    line.hidden=!pending;
    if(pending)line.innerHTML=`<strong>拆解进度　${Math.floor(pending.progress)}%</strong><span>${h(pending.message)}</span>${action('jobs','查看任务','list','btn sm plain')}`;
  }
}
$('#jobs').onclick=showJobs;
function uploadFile(j){
  return new Promise((resolve,reject)=>{
    const req=new XMLHttpRequest();
    req.open('POST','/api/import?name='+enc(j.file.name)+'&gpt='+(j.gpt?1:0));
    req.setRequestHeader('Content-Type','application/octet-stream');
    req.upload.onprogress=e=>{if(e.lengthComputable){j.message='传输到本地服务 '+Math.round(e.loaded/e.total*100)+'%';updateJobs()}};
    req.onerror=()=>reject(Error('连接本机服务失败'));
    req.onload=()=>{
      try{
        const data=JSON.parse(req.responseText);
        if(req.status>=400||data.error)reject(Error(data.error||'导入失败'));
        else resolve(data);
      }catch{reject(Error('无法读取导入结果'))}
    };
    req.send(j.file);
  });
}
function beginJob(kind,params){
  const item=cases.find(c=>c.id===params.id);
  const j={index:++jobNumber,kind,status:'running',progress:0,message:'正在提交…',id:params.id,
    name:(kind==='create'?'试写 · ':'拆解 · ')+(item?.title||params.id)};
  jobs.unshift(j); updateJobs();
  if(kind==='create')renderResults();else showJobs();
  run(j,params);
}
async function nextUpload(){
  if(processing)return;
  processing=true;
  try{
    for(;;){
      const j=jobs.find(x=>x.status==='waiting');if(!j)break;
      j.status='running';updateJobs(); await run(j);
    }
  }finally{processing=false}
}
async function run(j,params){
  let refreshing=false;
  try{
    const info=j.kind==='import'? await uploadFile(j) : await request('/api/'+j.kind,params);
    if(!info.job)throw Error('未收到有效任务编号');
    j.message='正在等待分析结果…'; updateJobs();
    let failures=0;
    for(;;){
      await new Promise(resolve=>setTimeout(resolve,850));
      let result;
      try{result=await request('/api/job/'+enc(info.job));failures=0}
      catch(err){
        if(++failures>=5)throw err;
        j.message='正在重新连接本机服务…';updateJobs();continue;
      }
      j.progress=Number(result.progress)||0;
      j.message=result.message||'处理中…';
      if(result.id)j.id=result.id;
      if(j.id&&j.kind!=='create'&&result.status==='running'){
        const step=j.progress>=62?2:j.progress>=30?1:0;
        if(step>(j.preview||0)){
          j.preview=step;
          if(j.kind==='import' && !cases.some(c=>c.id===j.id))loadCases().catch(()=>{});
          refreshDetail(j.id).catch(()=>{});
        }
      }
      updateJobs();
      if(result.status==='error')throw Error(result.message||'任务失败');
      if(result.status==='done'){
        if(j.kind==='create'){
          if(!result.draft)throw Error('没有收到新稿内容');
          j.draft=result.draft;results.unshift(j.draft);results=results.slice(0,30);output=0;
        }
        j.status='done';j.progress=100;
        j.message=result.message||(j.kind==='create'?'试写完成':'已完成拆解');
        break;
      }
    }
  }catch(error){j.status='error';j.message=error.message||'任务失败'}
  finally{
    delete j.file;updateJobs();
    if(j.kind==='create'){
      if(view==='create')renderResults();
    }else{
      try{
        await loadCases();
        if(view==='summary'){
          const seq=routeSeq,stats=await request('/api/summary');
          if(seq===routeSeq)renderSummary(stats);
        }else if(view==='library'&&!detail){
          refreshing=true;await route();
        }else if(view==='library'&&selected===j.id){
          refreshing=true;await refreshDetail(j.id);
          if(!dialog.open)toast(j.status==='done'?'已更新当前视频的拆解结果':j.message);
        }
      }catch{toast('列表刷新失败，请稍后重试')}
    }
    if(!dialog.open && !refreshing)toast(j.status==='error'?j.message:j.name+'已完成');
  }
}
function startUploads(){
  if(!pending.length)return;
  const deep=$('input[name=mode]:checked').value==='gpt';
  const queue=pending.map(f=>({file:f,name:f.name,index:++jobNumber,kind:'import',gpt:deep,status:'waiting',message:'',progress:0}));
  const firstWaiting=jobs.findIndex(x=>x.status==='waiting');
  if(firstWaiting<0)jobs.unshift(...queue);
  else jobs.splice(jobs.map(j=>j.status).lastIndexOf('waiting')+1,0,...queue);
  pending=[];showJobs();nextUpload();
}
function dragFiles(e){return Array.from(e.dataTransfer?.types||[]).includes('Files')}
document.addEventListener('dragover',e=>{
  if(!dragFiles(e))return;
  if(!dialog.open&&['live','create'].includes(view)){e.preventDefault();return}
  e.preventDefault();
  if(!dialog.open)$('#drop-overlay').hidden=false;
  else $('#dropzone')?.classList.add('hot');
});
document.addEventListener('dragleave',e=>{
  if(!e.relatedTarget){$('#drop-overlay').hidden=true;$('#dropzone')?.classList.remove('hot')}
});
document.addEventListener('drop',e=>{
  if(!dragFiles(e))return;
  if(!dialog.open&&['live','create'].includes(view)){e.preventDefault();return}
  e.preventDefault(); $('#drop-overlay').hidden=true;$('#dropzone')?.classList.remove('hot');
  if(dialog.open && dialog.dataset.kind==='import')addFiles(e.dataTransfer.files);
  else importDialog(e.dataTransfer.files);
});

document.addEventListener('click',async e=>{
  const el=e.target.closest('button,.entry');
  if(!el)return;
  const d=el.dataset;
  if(el.classList.contains('entry')){
    if(el.hash===location.hash)hideSidebar();
    return;
  }
  if(d.scope){scope=d.scope;renderList();return}
  if(d.action==='featured'){await changeFeatured(d.id);return}
  if(view==='library'&&d.cut){viewCue(d.cut,+d.cue);return}
  if(view==='library'&&d.tab){setTab(d.tab);return}
  if(view==='library'&&d.shot!==undefined){jump(+d.shot);return}
  if(d.clear){$('#'+d.clear).value='';renderList();return}
  if(d.pick){
    resetFilter();$('#'+d.pick).value=d.value;
    const found=cases.find(c=>c[d.pick]===d.value);
    renderList(); navigate(found?caseLink(found.id):'#library');
    if(window.innerWidth<950)document.body.classList.add('show-library');
    return;
  }
  switch(d.action){
    case 'remix':{
      if(!bridge()?.jadeRemix||!d.id)break;
      pauseMedia();
      try{bridge().jadeRemix.postMessage({id:d.id})}
      catch{toast('暂时无法回到制作台，请重试。',true)}
      break;
    }
    case 'import':importDialog();break;
    case 'close':dialog.close();pending=[];break;
    case 'remove':pending.splice(+d.index,1);addFiles([]);break;
    case 'start':startUploads();break;
    case 'jobs':showJobs();break;
    case 'writing':{
      const target=jobs.find(j=>j.index===+d.index)?.draft;
      if(target)output=Math.max(0,results.findIndex(x=>sameDraft(x,target)));
      dialog.close();navigate('#create');break;
    }
    case 'preview':
      dialog.close();resetFilter();
      try{await loadCases()}catch(err){toast(err.message)}
      if(cases.some(x=>x.id===d.id))navigate(caseLink(d.id));
      else toast('镜头尚在准备，请稍后查看。');
      break;
    case 'reset':resetFilter();renderList(true);break;
    case 'retry':start();break;
    case 'close-library':hideSidebar();break;
    case 'show-library':document.body.classList.add('show-library');revealEntry();break;
    case 'play':playVideo();break;
    case 'mute':$('#video').muted=!$('#video').muted;break;
    case 'expand':{
      try{
        if(document.fullscreenElement)await document.exitFullscreen();
        else if($('#player').requestFullscreen)await $('#player').requestFullscreen();
        else if($('#video').webkitEnterFullscreen)$('#video').webkitEnterFullscreen();
        else throw Error('全屏不可用');
      }catch{toast('当前窗口不支持全屏播放。')}
      break;
    }
    case 'frame':showFrame();break;
    case 'prevFrame':showFrame(shotIndex-1);break;
    case 'nextFrame':showFrame(shotIndex+1);break;
    case 'prevShot':jump(shotIndex-1);break;
    case 'nextShot':jump(shotIndex+1);break;
    case 'copy':copyText(getText(d.key));break;
    case 'save':saveDraft();break;
    case 'send':sendDraft(activeDraft());break;
    case 'analyze':
      openDialog('GPT 深度拆解',`<h3>${h(detail.title)}</h3>
        <p class="prose">通过本机 Codex 登录将代表帧、转写和参考资料发给 GPT，消耗账号额度。完成后更新该片的分析与升级稿，保留原片和原有资料。</p>
        <div class="actions">${action('close','取消','','btn')}${action('confirm','开始拆解','sparkle','btn primary')}</div>`,'analyze');
      break;
    case 'confirm':beginJob('analyze',{id:detail.id});break;
  }
});
document.addEventListener('keydown',e=>{
  if(dialog.open){
    if(dialog.dataset.kind==='frame'&&['ArrowLeft','ArrowRight'].includes(e.key)){
      e.preventDefault();showFrame(shotIndex+(e.key==='ArrowRight'?1:-1));
    }
    return;
  }
  if(view!=='library')return;
  if(e.key==='Escape')hideSidebar();
  if(e.target.closest('input,textarea,select,[contenteditable]')||e.metaKey||e.altKey||e.ctrlKey)return;
  if(e.target.closest('.tabs') && ['ArrowRight','ArrowLeft'].includes(e.key)){
    e.preventDefault();
    const tabs=$$('.tabs button'), pos=tabs.indexOf(e.target);
    const next=tabs[(pos+tabs.length+(e.key==='ArrowRight'?1:-1))%tabs.length];
    next.focus();setTab(next.dataset.tab);return;
  }
  if(!$('#video') || view!=='library'||document.body.classList.contains('show-library'))return;
  if(e.code==='Space'&&!e.target.closest('button,a,summary')){e.preventDefault();playVideo()}
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();jump(shotIndex+(e.key==='ArrowRight'?1:-1))}
});
async function start(){
  try{await loadCases();await route()}
  catch(e){main.innerHTML=blank('视频库暂时不可用',e.message,action('retry','重试','repeat'))}
}
window.JadeHost={
  copyText,sendDraft,toast,metricForm,bindMetrics,renderDraft,pause:pauseMedia,
  liveCount(value){liveTasks=Math.max(0,Math.floor(+value||0));activity()},
  loadCases,request,svg,img,h,clock,range,seconds,action,icon,local,msg,download,remixAction,featureButton,catalogueInfo,
};
document.addEventListener('DOMContentLoaded',()=>{
  window.addEventListener('hashchange',route);
  start();
  window.addEventListener('focus',()=>loadCases().catch(()=>{}));
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)loadCases().catch(()=>{})});
  window.JadeLive?.resume?.();
},{once:true});

function metricForm(key,pair=false){
  if(!key)return '';
  const keys=['播放量','看满 3 秒数','有效行动数'];
  return `<details class="measurement"><summary>${pair?"比较两版投放结果":"记录实测结果"}</summary>
    <form class="metrics-form" data-key="${h(key)}">
      <div class="row"><label>有效行动口径<select name="metric"><option>有效评论</option><option>有效询价</option><option>到店</option></select></label></div>
      <p class="note">${pair?'A 填 P04 长版，B 填 N04 短版。两版有多处差异，结果只说明总体表现。':'A 为原开场，B 为测试开场。'}请填入相同投放条件和时间范围内的累计次数。</p>
      <div class="test-grid">
        <span>组别</span>${keys.map(k=>`<span>${k}</span>`).join('')}
        ${['a','b'].map(x=>`<strong>${x.toUpperCase()}</strong>${keys.map((k,i)=>`<input type="number" name="${x+i}" min="0" step="1" inputmode="numeric" aria-label="${x.toUpperCase()+' 组'+k}" required>`).join('')}`).join('')}
      </div>
      <div class="row"><small>仅保存在本机</small><button type="submit" class="btn sm primary">保存并比较</button></div>
      <output aria-live="polite"></output>
    </form>
  </details>`;
}
function bindMetrics(){
  const form=$('.metrics-form');
  if(!form)return;
  const url='/api/results/'+enc(form.dataset.key),out=$('output',form),submit=$('button',form),fields=form.elements;
  let loaded=false;
  function display(data){
    if(!data.metric){out.textContent='';return}
    fields.metric.value=data.metric;
    for(const group of ['a','b'])data[group].forEach((n,i)=>fields[group+i].value=n);
    out.textContent=data.summary||'';delete form.dataset.dirty;
  }
  const prior=measurements.get(form.dataset.key);
  if(prior){
    fields.metric.value=prior.metric;
    for(const group of ['a','b'])prior[group].forEach((n,i)=>fields[group+i].value=n);
    form.dataset.dirty='yes';out.textContent='保留了上次未保存的修改。';
  }
  form.closest('details').ontoggle=async e=>{
    if(!e.target.open || loaded)return;
    loaded=true;submit.disabled=true;
    if(!form.dataset.dirty)out.textContent='正在读取本机记录…';
    try{
      const data=await request(url);
      if(!form.dataset.dirty)display(data);
      submit.disabled=false;
    }catch(err){
      loaded=false;out.textContent='读取失败，请收起重试。'+err.message;
    }
  };
  form.oninput=()=>{
    const values=group=>[0,1,2].map(i=>fields[group+i].value);
    measurements.set(form.dataset.key,{metric:fields.metric.value,a:values('a'),b:values('b')});
    form.dataset.dirty='yes';out.textContent='数值已修改，保存后查看新的比较结果。';
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const values=group=>[0,1,2].map(i=>Number(fields[group+i].value));
    const data={metric:fields.metric.value,a:values('a'),b:values('b')};
    if(![...data.a,...data.b].every(n=>Number.isSafeInteger(n)&&n>=0)){
      out.textContent='请填写非负整数。';return;
    }
    if([data.a,data.b].some(([plays,held,actions])=>!plays||held>plays||actions>plays)){
      out.textContent='播放量须大于零，看满 3 秒的次数和有效行动人数不能超过播放量。';return;
    }
    submit.disabled=true;out.textContent='正在保存…';
    try{
      const result=await request(url,data);
      if([...values('a'),...values('b')].join()!==[...data.a,...data.b].join()||fields.metric.value!==data.metric){
        out.textContent='上一次提交已保存，当前修改尚未保存。';
      }else{
        measurements.delete(form.dataset.key);display(result);toast('实测记录已保存在本机');
      }
    }catch(err){out.textContent='保存失败。'+err.message}
    finally{submit.disabled=false}
  };
}

function showFrame(i=shotIndex){
  const s=detail?.shots?.[i];
  if(!s || !$('#video'))return;
  $('#video').pause();
  if(i!==shotIndex)jump(i,false);
  openDialog(`镜头 ${i+1} / ${detail.shots.length}`,`
    <div class="full-frame">${img(s.image,'第 '+(i+1)+' 镜原画面')}</div>
    <div class="row">
      ${action('prevFrame','上一镜','left','btn sm',i?'':'disabled')}
      <time>${range(s)}</time>
      ${action('nextFrame','下一镜','right','btn sm',i===detail.shots.length-1?'disabled':'')}
    </div>
    ${s.description?`<p class="prose">${h(s.description)}</p>`:''}
    ${s.speech?`<p class="note">机器转写　${h(s.speech)}</p>`:''}`,'frame');
}

})();
