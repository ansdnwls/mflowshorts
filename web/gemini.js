// Gemini: analyze the edited range -> Korean captions / narration draft -> timeline -> timed voice.
let geminiState=null,geminiProject=null,geminiKind='captions',geminiRows=null,geminiTimer=null,geminiStamp=null;
const geminiEngineNames={gemini:'Gemini 음성',fishaudio:'Fish Audio',openai:'OpenAI 음성',onecore:'Windows 음성 (OneCore)',sapi:'Windows 음성 (SAPI)',mock:'모의 (무음, 시험용)'};
const geminiKindNames={captions:'한국어 더빙 자막 (원본 대사)',narration:'한국어 해설 대본'};
const geminiVolumes={captions:0,narration:25};
function geminiSetVolume(){$('#gemini-source-volume').value=geminiVolumes[geminiKind];}
function geminiDraft(){return geminiState?.result?.draft||null;}
function geminiLineRows(){const draft=geminiDraft();return draft?(draft[geminiKind]||[]).map(r=>({...r})):[];}
async function loadGemini(id){
  if(geminiProject!==id){geminiProject=id;geminiRows=null;geminiStamp=null;geminiKind='captions';}
  geminiState=await request('/api/gemini/state?id='+encodeURIComponent(id));
  if(geminiProject!==id)return;
  const stamp=geminiState.result?.created_at||null;
  if(stamp!==geminiStamp){geminiStamp=stamp;geminiRows=null;const d=geminiState.result?.draft;if(d){geminiKind=d.captions?.length?'captions':'narration';geminiSetVolume();}}
  else if(document.querySelector('[data-gemini-row]'))readGeminiRows();
  renderGemini();
  clearTimeout(geminiTimer);
  if(geminiState.job?.status==='running')geminiTimer=setTimeout(()=>{if($('#production-dialog').open&&geminiProject===id)loadGemini(id).catch(e=>message(e.message));},2500);
}
window.loadGemini=loadGemini;
function renderGemini(){
  const s=geminiState,job=s.job,draft=geminiDraft(),running=job?.status==='running';
  $('#gemini-analyze').disabled=running||!s.configured;
  $('#gemini-voice-start').disabled=running;
  $('#gemini-status').textContent=!s.configured?'GEMINI_API_KEY가 서버에 없어요. 서버를 켜기 전에 set GEMINI_API_KEY=키 를 입력하세요. (음성만 만들려면 다른 엔진을 고를 수 있어요)':(job?.message||(draft?`${s.result.model} 초안 · ${new Date(s.result.created_at).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})}`:`모델 ${s.model} · 아직 분석 전이에요.`));
  const engine=$('#gemini-engine'),kept=engine.value;
  engine.innerHTML=s.engines.map(k=>`<option value="${k}">${geminiEngineNames[k]||k}</option>`).join('');
  engine.value=kept&&s.engines.includes(kept)?kept:s.default_engine;
  $('#gemini-voice').hidden=false;
  if(!draft){$('#gemini-result').innerHTML='';return;}
  if(!geminiRows)geminiRows=geminiLineRows();
  const voiceInfo=s.result.voice?`<p class="hint">마지막 음성: ${esc(s.result.voice.engine)} · ${s.result.voice.lines.length}줄${s.result.voice.tempo>1?` · ${s.result.voice.tempo}배속`:''}${s.result.voice.mock?' · 무음(모의)':''}</p>`:'';
  $('#gemini-result').innerHTML=`<div class="gemini-summary"><b>영상 요약</b><p>${esc(draft.summary)}</p>${draft.uncertain?.length?`<p class="hint">확인 필요: ${draft.uncertain.map(esc).join(' · ')}</p>`:''}</div>
  <label>제목 초안<input id="gemini-headline" maxlength="60" value="${esc(draft.headline)}"></label>
  <label>게시 설명 초안 (기존 CC 출처 문구 위에 붙어요)<textarea id="gemini-post" rows="3" maxlength="1500">${esc(draft.post_caption||'')}</textarea></label>
  <div class="gemini-tabs">${Object.entries(geminiKindNames).map(([k,v])=>`<button type="button" class="outline ${k===geminiKind?'active':''}" data-gemini-kind="${k}">${v} ${(draft[k]||[]).length}</button>`).join('')}</div>
  <p class="hint">${geminiKind==='narration'?'해설은 원본 위에 덧입히는 한국어 설명이에요. 줄마다 시작 시간에 맞춰 음성이 나와요. 시간은 완성 영상 기준 초예요.':'원본 대사를 한국식으로 옮긴 자막이에요. ②로 적용한 뒤 ③을 누르면 원본 목소리를 빼고(원본 소리 0%) 줄마다 원래 말하던 시간에 한국어 음성을 넣어요. 자막만 넣으려면 ③ 없이 승인하세요. 작은 글씨는 원문이에요.'}</p>
  <div class="gemini-lines">${geminiRows.map((r,i)=>`<div class="gemini-line" data-gemini-row="${i}"><input type="number" min="0" max="60" step="0.1" data-k="start" value="${r.start}" aria-label="시작 초"><input type="number" min="0" max="60" step="0.1" data-k="end" value="${r.end}" aria-label="끝 초"><input maxlength="60" data-k="text" value="${esc(r.text)}"><button type="button" class="outline" data-gemini-remove="${i}" title="이 줄 삭제">✕</button>${r.original?`<small>${esc(r.original)}</small>`:''}</div>`).join('')}</div>
  <div class="workflow-actions"><button type="button" class="outline" id="gemini-add">+ 줄 추가</button>${geminiKind==='captions'?'<label class="check"><input type="checkbox" id="gemini-show-original">원문도 작은 글씨로</label>':''}<label class="check"><input type="checkbox" id="gemini-use-title" checked>제목·게시 설명도 적용</label><button type="button" class="primary" id="gemini-apply">② 자막 타임라인에 적용</button></div>${voiceInfo}`;
}
function readGeminiRows(){geminiRows=[...document.querySelectorAll('[data-gemini-row]')].map(row=>{const i=Number(row.dataset.geminiRow);const r={...geminiRows[i]};row.querySelectorAll('[data-k]').forEach(input=>r[input.dataset.k]=input.dataset.k==='text'?input.value:Number(input.value));return r;});}
async function geminiPrepare(){if(typeof productionDirty!=='undefined'&&productionDirty)await saveProduction();}
$('#gemini-panel').addEventListener('input',e=>e.stopPropagation());
$('#gemini-panel').addEventListener('change',e=>e.stopPropagation());
$('#gemini-analyze').onclick=async()=>{const id=geminiProject;if(!id)return;try{await geminiPrepare();geminiRows=null;await request('/api/gemini/analyze',{id,tone:$('#gemini-tone').value});await loadGemini(id);}catch(e){message(e.message);}};
$('#gemini-result').addEventListener('click',async e=>{
  const kind=e.target.closest('[data-gemini-kind]'),remove=e.target.closest('[data-gemini-remove]');
  if(kind){readGeminiRows();geminiKind=kind.dataset.geminiKind;geminiRows=geminiLineRows();geminiSetVolume();return renderGemini();}
  if(remove){readGeminiRows();geminiRows.splice(Number(remove.dataset.geminiRemove),1);return renderGemini();}
  if(e.target.id==='gemini-add'){readGeminiRows();const last=geminiRows[geminiRows.length-1];const start=last?last.end:0;geminiRows.push({start,end:Math.min(start+2,60),text:''});return renderGemini();}
  if(e.target.id!=='gemini-apply')return;
  const id=geminiProject;readGeminiRows();
  if(cueItems?.length&&!confirm('지금 자막 타임라인을 Gemini 초안으로 바꿀까요?'))return;
  e.target.disabled=true;
  try{await geminiPrepare();const useTitle=$('#gemini-use-title').checked;
    const result=await request('/api/gemini/apply',{id,kind:geminiKind,lines:geminiRows.filter(r=>r.text.trim()),headline:useTitle?$('#gemini-headline').value:null,post_caption:useTitle?$('#gemini-post').value:null,show_original:!!$('#gemini-show-original')?.checked});
    await refreshProduction();if(id===activeProject&&$('#production-dialog').open)fillProduction(id,true);await loadGemini(id);message(result.message);
  }catch(error){message(error.message);}finally{e.target.disabled=false;}
});
$('#gemini-voice-start').onclick=async()=>{const id=geminiProject;if(!id)return;try{await geminiPrepare();await request('/api/gemini/voice',{id,engine:$('#gemini-engine').value,source_volume:Number($('#gemini-source-volume').value),background:$('#gemini-keep-background').checked});await geminiWaitVoice(id);loadBackground(id).catch(()=>{});}catch(e){message(e.message);}};
async function geminiWaitVoice(id){
  for(let i=0;i<240;i++){await loadGemini(id);const job=geminiState.job;if(job?.status!=='running'){if(job?.status==='done'){await refreshProduction();if(id===activeProject&&$('#production-dialog').open)fillProduction(id,true);}message(job?.message||'');return;}await new Promise(r=>setTimeout(r,2500));}
}

// Background stem: voices out, street/crowd/music kept under the Korean dub (separate.py).
let bgState=null,bgProject=null,bgTimer=null;
async function loadBackground(id){
  bgProject=id;bgState=await request('/api/separate/state?id='+encodeURIComponent(id));
  if(bgProject!==id)return;
  const s=bgState,job=s.job,running=job?.status==='running',ready=s.ready;
  $('#background-run').disabled=running;$('#background-off').disabled=running||!s.background_volume;
  if(s.background_volume)$('#background-volume').value=s.background_volume;
  $('#background-status').textContent=running?job.message:job?.status==='error'?job.message:
    ready?`배경음 준비됨 (${ready.engine==='demucs'?'AI 분리':'간이 분리'})${s.background_volume?` · 원본 대신 배경음 ${s.background_volume}%가 깔려요 (원본 목소리 0%)`:' · 지금은 꺼져 있어요'}`:
    `배경음 분리 방식: ${s.engine_name}${s.ai?'':' · AI 분리는 scripts\\install_voice_separator.cmd 로 설치해요'}`;
  clearTimeout(bgTimer);
  if(running)bgTimer=setTimeout(()=>{if($('#production-dialog').open&&bgProject===id)loadBackground(id).then(()=>{if(bgState.job?.status!=='running')backgroundChanged(id);}).catch(e=>message(e.message));},2500);
}
window.loadBackground=loadBackground;
async function backgroundChanged(id){await refreshProduction();if(id===activeProject&&$('#production-dialog').open)fillProduction(id,true);if(bgState?.job?.message)message(bgState.job.message);}
$('#background-run').onclick=async()=>{const id=geminiProject;if(!id)return;try{await geminiPrepare();await request('/api/separate',{id,volume:Number($('#background-volume').value)||100});await loadBackground(id);}catch(e){message(e.message);}};
$('#background-off').onclick=async()=>{const id=geminiProject;if(!id)return;try{await geminiPrepare();await request('/api/separate/use',{id,volume:0});await loadBackground(id);await refreshProduction();if(id===activeProject)fillProduction(id,true);}catch(e){message(e.message);}};
$('#background-volume').onchange=async()=>{const id=geminiProject;if(!id||!bgState?.ready||!bgState.background_volume)return;try{await geminiPrepare();await request('/api/separate/use',{id,volume:Number($('#background-volume').value)});await loadBackground(id);await refreshProduction();if(id===activeProject)fillProduction(id,true);}catch(e){message(e.message);}};
