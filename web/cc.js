// CC 영상 대시보드: 크리에이티브 커먼즈 영상을 조회수·구독자 대비 배수 순으로 보고, 누르면 쇼츠를 만든다.
let ccPicked=[],ccState=null,ccSort='views',ccDesc=true,ccKey='',ccBusy=false;
const ccJobNames={running:'만드는 중',done:'완료',error:'멈춤'};
function ccDuration(s){if(s==null)return '–';s=Math.round(s);const h=Math.floor(s/3600),m=Math.floor(s%3600/60),r=String(s%60).padStart(2,'0');return h?`${h}:${String(m).padStart(2,'0')}:${r}`:`${m}:${r}`;}
function ccRatioCell(v){if(v.ratio!=null)return `<td class="num cc-ratio${v.ratio>=10?' hot':''}" title="조회수 ÷ 구독자 수 (YouTube는 구독자 수를 앞 세 자리까지만 알려줘요)"><b>×${v.ratio>=100?fmt(Math.round(v.ratio)):v.ratio}</b><span class="muted">구독자 ${compact(v.subscribers)}</span></td>`;
 const why=v.subscribers_hidden?'채널이 구독자 수를 숨겼어요':v.subscribers===0?'구독자 0명':'구독자 수를 가져오지 못했어요. 새로 검색하면 다시 확인해요';return `<td class="num cc-ratio unknown" title="${esc(why)}">확인 불가${v.subscribers_hidden?'<span class="muted">비공개</span>':''}</td>`;}
function ccLatestJobs(){const jobs={};for(const job of ccState?.jobs||[])if(!jobs[job.video_id])jobs[job.video_id]=job;return jobs;}
function ccSorted(){const query=$('#cc-filter').value.trim().toLocaleLowerCase();const items=(ccState?.videos||[]).filter(v=>!query||(v.title+' '+v.channel).toLocaleLowerCase().includes(query));const value=v=>ccSort==='title'?v.title.toLocaleLowerCase():v[ccSort]??-1;return items.sort((a,b)=>{const x=value(a),y=value(b);return (x<y?-1:x>y?1:0)*(ccDesc?-1:1);});}
function renderCC(){
 if(!ccState)return;
 const items=ccSorted(),jobs=ccLatestJobs();
 $('#cc-count').textContent=items.length;$('#cc-units').textContent=`${fmt(ccState.units_24h)} / 10,000`;
 const channels=productionState?.channels||[];const select=$('#cc-channel');const kept=select.value;
 select.innerHTML=channels.length?channels.map(c=>`<option value="${esc(c.id)}">${esc(c.name)}</option>`).join(''):'<option value="">채널 설정에서 제작 채널을 먼저 등록하세요</option>';
 if(kept&&channels.some(c=>c.id===kept))select.value=kept;
 const history=$('#cc-history');history.innerHTML='<option value="">저장된 CC 영상 전체</option>'+ccState.searches.map(s=>`<option value="${esc(s.key)}">${esc(s.query.q||'키워드 없음')} · ${s.query.days?`최근 ${s.query.days}일`:'전체 기간'} · ${s.count}개 · ${new Date(s.fetched_at).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})}</option>`).join('');history.value=ccKey;
 $('#cc-rows').innerHTML=items.length?items.map(v=>{const job=jobs[v.id];const thumb=/^https:\/\/i\.ytimg\.com\//.test(v.thumbnail||'')?`<img src="${esc(v.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">`:'';const running=job?.status==='running';
  const jobLine=job?`<span class="cc-job ${esc(job.status)}">${ccJobNames[job.status]||esc(job.status)} · ${esc(job.message)}</span><span><button type="button" class="text-button" data-cc-open="${esc(job.project_id)}">편집기 열기</button>${job.status==='done'&&job.mode==='auto'?` <a class="text-button" href="/api/production/asset?id=${encodeURIComponent(job.project_id)}&kind=output&download=1">MP4 받기</a>`:''}</span>`:'';
  const picked=ccPicked.indexOf(v.id);
  return `<tr class="${picked>=0?'cc-picked':''}"><td class="cc-pick"><label title="하이라이트 합치기에 넣기"><input type="checkbox" data-cc-pick="${esc(v.id)}" ${picked>=0?'checked':''}>${picked>=0?`<b>${picked+1}</b>`:''}</label></td><td><a href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">${thumb||'▶'}</a></td><td><a class="cc-title" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">${esc(v.title)}</a><span class="muted">${esc(v.channel)}${v.language?` · ${esc(v.language)}`:''}</span></td><td class="num"><b>${fmt(v.views)}</b></td>${ccRatioCell(v)}<td class="num">${compact(v.views_per_day)}</td><td class="num">${compact(v.likes)}</td><td class="num">${v.published?esc(v.published.slice(0,10)):'–'}</td><td class="num">${ccDuration(v.duration)}</td><td><span class="cc-license" title="${esc(v.attribution)}">CC BY ✓</span></td><td><div class="cc-actions"><button type="button" class="primary" data-cc-start="${esc(v.id)}" data-mode="auto" ${running?'disabled':''}>⚡ 쇼츠 자동 생성</button><button type="button" class="outline" data-cc-start="${esc(v.id)}" data-mode="editor" ${running?'disabled':''}>편집기에서 직접 만들기</button>${jobLine}</div></td></tr>`;}).join(''):`<tr><td colspan="11"><div class="empty"><div class="empty-icon">Ⓒ</div><h3>아직 CC 영상이 없어요</h3><p>${ccState.api_ready?'위에서 조건을 고르고 CC 영상 찾기를 누르세요.':'YOUTUBE_API_KEY를 설정한 뒤 서버를 다시 켜세요.'}</p></div></td></tr>`;
}
async function refreshCC(){
 if(!productionState&&window.refreshProduction)await window.refreshProduction().catch(()=>{});
 ccState=await request('/api/cc/state'+(ccKey?'?key='+encodeURIComponent(ccKey):''));const ai=$('#cc-ai');ai.disabled=!ccState.gemini_ready;if(!ccState.gemini_ready){ai.checked=false;ai.parentElement.title='GEMINI_API_KEY를 설정하면 쓸 수 있어요';}else if(!ai.dataset.touched){ai.checked=true;}renderCC();
}
window.refreshCC=refreshCC;
function ccStatus(text){const box=$('#cc-status');box.hidden=!text;box.textContent=text||'';}
$('#cc-form').addEventListener('submit',async e=>{e.preventDefault();if(ccBusy)return;ccBusy=true;const button=e.target.querySelector('button.primary');button.disabled=true;ccStatus('YouTube에서 CC 영상을 찾고 라이선스를 확인하는 중이에요…');
 try{const data=Object.fromEntries(new FormData(e.target));data.force=e.target.elements.force.checked;const result=await request('/api/cc/search',data);ccKey=result.key;e.target.elements.force.checked=false;await refreshCC();
  ccStatus(result.cached?`6시간 안에 같은 조건으로 찾은 결과 ${result.video_ids.length}개를 다시 보여줘요. API를 쓰지 않았어요.`:`CC 영상 ${result.video_ids.length}개를 찾았어요. API ${result.units}유닛 사용${result.dropped?` · 라이선스가 CC가 아닌 ${result.dropped}개 제외`:''}.`);}
 catch(error){ccStatus(error.message);}finally{ccBusy=false;button.disabled=false;}});
$('#cc-history').addEventListener('change',e=>{ccKey=e.target.value;refreshCC().catch(error=>message(error.message));});
$('#cc-filter').addEventListener('input',renderCC);
document.querySelector('#cc-table thead').addEventListener('click',e=>{const b=e.target.closest('[data-cc-sort]');if(!b)return;const next=b.dataset.ccSort;ccDesc=ccSort===next?!ccDesc:next!=='title';ccSort=next;document.querySelectorAll('[data-cc-sort]').forEach(x=>{x.classList.toggle('selected',x===b);x.textContent=x.textContent.replace(/ [↑↓]$/,'');});b.textContent+=ccDesc?' ↓':' ↑';renderCC();});
async function ccOpenEditor(id){switchView('projects');await window.refreshProduction();openProduction(id);}
$('#cc-rows').addEventListener('click',async e=>{const start=e.target.closest('[data-cc-start]'),open=e.target.closest('[data-cc-open]');
 try{
  if(open)return await ccOpenEditor(open.dataset.ccOpen);
  if(!start)return;
  const channel=$('#cc-channel').value;if(!channel){message('채널 설정에서 제작 채널을 먼저 등록하세요.');return switchView('channels');}
  start.disabled=true;const mode=start.dataset.mode;
  const result=await request('/api/cc/start',{video_id:start.dataset.ccStart,channel_id:channel,mode,ai:mode==='auto'&&$('#cc-ai').checked});
  if(mode==='editor')return await ccOpenEditor(result.project_id);
  message('쇼츠 자동 생성을 시작했어요. 진행 상황은 이 표에 나와요.');await refreshCC();
 }catch(error){message(error.message);if(start)start.disabled=false;}});
setInterval(()=>{if(!$('#cc-view').hidden&&ccState?.jobs?.some(j=>j.status==='running'))refreshCC().catch(()=>{});},3000);
$('#cc-rows').addEventListener('error',e=>{if(e.target.tagName==='IMG')e.target.remove();},true);

$('#cc-ai').addEventListener('change',e=>{e.target.dataset.touched='1';});

// ---- several videos -> one Short of their best moments (combo.py)
const ccComboNames={running:'만드는 중',rendering:'렌더링 중',done:'완료',error:'멈춤'};
function renderCombo(){
 const n=ccPicked.length,busy=(ccState?.combos||[]).some(j=>j.status==='running');
 $('#cc-combo-count').textContent=n?`${n}개 선택 · 고른 순서대로 이어 붙여요 (번호 순). 장면은 모두 3개${n>3?' (앞에서부터 3개 영상)':n<3?' (한 영상에서 여러 장면)':''}.`:'표에서 영상을 체크하세요 (1~5개). 영상마다 가장 센 장면을 골라 3장면짜리 쇼츠 하나로 이어 붙여요.';
 $('#cc-combo-auto').disabled=$('#cc-combo-editor').disabled=!n||busy;$('#cc-combo-clear').hidden=!n;
 $('#cc-combo-jobs').innerHTML=(ccState?.combos||[]).slice(0,5).map(j=>`<div class="cc-combo-job"><span class="cc-job ${esc(j.status)}">${ccComboNames[j.status]||esc(j.status)} · ${esc(j.message)}</span><span class="muted">${j.titles.map(esc).join(' + ')}</span>${j.project_id?`<span><button type="button" class="text-button" data-cc-open="${esc(j.project_id)}">편집기 열기</button>${j.status==='done'&&j.mode==='auto'?` <a class="text-button" href="/api/production/asset?id=${encodeURIComponent(j.project_id)}&kind=output&download=1">MP4 받기</a>`:''}</span>`:''}</div>`).join('');
}
const ccRenderBase=renderCC;
renderCC=function(){ccRenderBase();renderCombo();};
$('#cc-rows').addEventListener('change',e=>{const box=e.target.closest('[data-cc-pick]');if(!box)return;const id=box.dataset.ccPick;
 if(box.checked){if(ccPicked.length>=5){box.checked=false;return message('한 번에 5개까지 합칠 수 있어요.');}ccPicked.push(id);}else ccPicked=ccPicked.filter(x=>x!==id);renderCC();});
$('#cc-combo-clear').onclick=()=>{ccPicked=[];renderCC();};
$('#cc-combo-jobs').addEventListener('click',e=>{const open=e.target.closest('[data-cc-open]');if(open)ccOpenEditor(open.dataset.ccOpen).catch(error=>message(error.message));});
async function ccCombo(mode,button){
 const channel=$('#cc-channel').value;if(!channel){message('채널 설정에서 제작 채널을 먼저 등록하세요.');return switchView('channels');}
 button.disabled=true;
 try{await request('/api/cc/combo',{video_ids:ccPicked,channel_id:channel,mode,piece:Number($('#cc-combo-piece').value),ai:mode==='auto'&&$('#cc-ai').checked});
  ccPicked=[];message(mode==='auto'?'하이라이트 합치기를 시작했어요. 진행 상황은 위 상자에 나와요.':'원본을 받아 장면을 합치는 중이에요. 끝나면 위 상자에서 편집기를 여세요.');await refreshCC();}
 catch(error){message(error.message);button.disabled=false;}
}
$('#cc-combo-auto').onclick=e=>ccCombo('auto',e.currentTarget);
$('#cc-combo-editor').onclick=e=>ccCombo('editor',e.currentTarget);
setInterval(()=>{if(!$('#cc-view').hidden&&ccState?.combos?.some(j=>j.status==='running'||j.status==='rendering'))refreshCC().catch(()=>{});},3000);
