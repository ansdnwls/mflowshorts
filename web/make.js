// 링크 하나로 만들기: CC 영상이면 다듬기(cc_library), 아니면 구조만 빌려 새로 만들기(remake.py).
let makeRoute=null;
const makeNames={running:'만드는 중',rendering:'렌더링 중',done:'완료',error:'멈춤'};
const makeLengths=[[0,'원본과 같게'],[15,'15초'],[20,'20초'],[30,'30초'],[45,'45초'],[60,'60초']];
function makeChannel(){const channel=$('#cc-channel').value;if(!channel){message('채널 설정에서 제작 채널을 먼저 등록하세요.');switchView('channels');}return channel;}
function renderMakeResult(){
 const box=$('#make-result');box.hidden=!makeRoute;if(!makeRoute)return;
 const r=makeRoute;
 if(r.route==='cc'){box.innerHTML=`<div class="make-result"><p class="make-route"><b class="cc">Ⓒ CC 영상 · 다듬기</b> ${esc(r.reason)}</p><div class="make-actions"><button type="button" class="primary" data-make-cc="auto">⚡ 쇼츠 자동 생성</button><button type="button" class="outline" data-make-cc="editor">편집기에서 다듬기</button></div></div>`;return;}
 const picked=ccPicked.length;
 box.innerHTML=`<div class="make-result"><p class="make-route"><b class="remake">✦ ${esc(r.label)} · 새로 만들기</b> ${esc(r.reason)} 참고 영상은 분석에만 쓰고 바로 지워요.</p>
 <div class="make-grid"><label>내 주제 (무엇에 대한 영상인지)<textarea id="make-topic" maxlength="300" placeholder="예: 겨울철 자동차 배터리 방전 막는 법"></textarea></label><label>말투 (선택)<input id="make-tone" maxlength="200" placeholder="예: 친구한테 말하듯, 진지하게"></label><label>길이<select id="make-length">${makeLengths.map(([v,t])=>`<option value="${v}">${t}</option>`).join('')}</select></label></div>
 <div class="make-materials"><label class="check"><input type="radio" name="make-source" value="search" ${picked?'':'checked'}>주제로 CC 영상 자동 검색 (100유닛)</label><label>소재 검색어 (비우면 주제)<input id="make-query" maxlength="100" placeholder="예: car battery winter"></label><label class="check"><input type="radio" name="make-source" value="picked" ${picked?'checked':''} ${picked?'':'disabled'}>아래 표에서 체크한 CC 영상 ${picked}개 쓰기</label></div>
 <div class="make-actions"><button type="button" class="primary" data-make-remake="auto">⚡ 새로 만들기 자동 생성</button><button type="button" class="outline" data-make-remake="editor">만들어서 편집기로</button></div>
 <p class="hint">Gemini가 참고 영상의 훅·구간·편집 리듬을 읽고, 같은 구조로 새 한국어 대본을 써요. 화면은 CC BY 소재 영상에서 골라 붙이고, 원작자 표시는 자동으로 넣어요. 확인이 필요한 사실은 작업 상자에 따로 적어 둬요.</p></div>`;
}
function renderMakeJobs(){
 const jobs=ccState?.remakes||[];const opened=new Set([...document.querySelectorAll('#make-jobs details[open]')].map(d=>d.dataset.key));
 $('#make-jobs').innerHTML=jobs.slice(0,5).map(j=>{const b=j.blueprint,s=j.script;
  return `<div class="make-job"><span class="cc-job ${esc(j.status)}">${makeNames[j.status]||esc(j.status)} · ${esc(j.message)}</span><span class="muted">${esc(j.topic)} · 참고 ${esc(j.platform)} <a href="${esc(j.reference)}" target="_blank" rel="noopener noreferrer">원본 보기 ↗</a></span>
  ${j.project_id?`<span><button type="button" class="text-button" data-cc-open="${esc(j.project_id)}">편집기 열기</button>${j.status==='done'&&j.mode==='auto'?` <a class="text-button" href="/api/production/asset?id=${encodeURIComponent(j.project_id)}&kind=output&download=1">MP4 받기</a>`:''}</span>`:''}
  ${b?`<details data-key="${esc(j.id)}-b"><summary>참고 영상 구조 (${b.beats.length}구간 · ${b.duration}초)</summary><p>${esc(b.summary)}</p><p><b>훅</b> ${esc(b.hook)}</p>${b.why.length?`<ul class="why">${b.why.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`:''}<ol>${b.beats.map(x=>`<li><b>${esc(x.role)}</b> ${x.start}~${x.end}초 · ${esc(x.shot)} <span class="muted">${esc(x.technique)}</span></li>`).join('')}</ol></details>`:''}
  ${s?`<details data-key="${esc(j.id)}-s"><summary>새 대본 · ${esc(s.headline)}</summary><ol>${s.beats.map(x=>`<li><b>${esc(x.role)}</b> ${esc(x.narration)}</li>`).join('')}</ol>${s.facts_to_check.length?`<p class="cc-job error">확인할 사실: ${s.facts_to_check.map(esc).join(' / ')}</p>`:''}</details>`:''}
  ${j.popost_prompt?`<details data-key="${esc(j.id)}-p"><summary>AI 영상으로 만들고 싶다면: Popost 요청문</summary><p class="hint">CC 소재 대신 AI가 화면을 새로 만들게 하려면 Popost를 설치한 Claude Code나 Codex에 아래 글을 붙여 넣으세요. Popost 생성은 유료일 수 있어요.</p><textarea readonly>${esc(j.popost_prompt)}</textarea><button type="button" class="text-button" data-make-copy="${esc(j.id)}">요청문 복사</button></details>`:''}</div>`;}).join('');
 document.querySelectorAll('#make-jobs details').forEach(d=>{if(opened.has(d.dataset.key))d.open=true;});
}
const makeRenderBase=renderCC;
renderCC=function(){makeRenderBase();renderMakeJobs();if(makeRoute?.route==='remake'){const radio=document.querySelector('input[name=make-source][value=picked]');if(radio){radio.disabled=!ccPicked.length;radio.parentElement.lastChild.textContent=`아래 표에서 체크한 CC 영상 ${ccPicked.length}개 쓰기`;if(!ccPicked.length&&radio.checked)document.querySelector('input[name=make-source][value=search]').checked=true;}}};
$('#make-form').addEventListener('submit',async e=>{e.preventDefault();const button=$('#make-route');button.disabled=true;
 try{makeRoute={...await request('/api/make/route',{link:$('#make-link').value}),link:$('#make-link').value};renderMakeResult();}
 catch(error){makeRoute=null;renderMakeResult();message(error.message);}finally{button.disabled=false;}});
$('#make-link').addEventListener('input',()=>{if(makeRoute){makeRoute=null;renderMakeResult();}});
$('#make-result').addEventListener('click',async e=>{const cc=e.target.closest('[data-make-cc]'),re=e.target.closest('[data-make-remake]');if(!cc&&!re)return;
 const channel=makeChannel();if(!channel)return;const button=cc||re;button.disabled=true;
 try{
  if(cc){const mode=cc.dataset.makeCc;const result=await request('/api/cc/start',{video_id:makeRoute.video_id,channel_id:channel,mode,ai:mode==='auto'&&$('#cc-ai').checked});
   if(mode==='editor')return await ccOpenEditor(result.project_id);message('쇼츠 자동 생성을 시작했어요. 진행 상황은 아래 표에 나와요.');await refreshCC();return;}
  const picked=document.querySelector('input[name=make-source]:checked')?.value==='picked';
  await request('/api/make/remake',{link:makeRoute.link,topic:$('#make-topic').value,tone:$('#make-tone').value,length:Number($('#make-length').value),
   query:$('#make-query').value,video_ids:picked?ccPicked:[],channel_id:channel,mode:re.dataset.makeRemake});
  if(picked){ccPicked=[];}
  message('새로 만들기를 시작했어요. 진행 상황은 이 상자 아래에 나와요. 2~5분 걸려요.');await refreshCC();
 }catch(error){message(error.message);}finally{button.disabled=false;}});
$('#make-jobs').addEventListener('click',async e=>{const open=e.target.closest('[data-cc-open]'),copy=e.target.closest('[data-make-copy]');
 if(open)return ccOpenEditor(open.dataset.ccOpen).catch(error=>message(error.message));
 if(copy){const job=(ccState?.remakes||[]).find(j=>j.id===copy.dataset.makeCopy);if(!job)return;try{await navigator.clipboard.writeText(job.popost_prompt);message('Popost 요청문을 복사했어요.');}catch{copy.previousElementSibling.select();message('글을 선택했어요. Ctrl+C로 복사하세요.');}}});
setInterval(()=>{if(!$('#cc-view').hidden&&ccState?.remakes?.some(j=>j.status==='running'||j.status==='rendering'))refreshCC().catch(()=>{});},3000);
