// Integrated timeline: live playback with the narration/music tracks, drag-to-scrub, wide layout.
(()=>{
const section=$('#output-timeline'),grid=$('#output-timeline-grid'),video=$('#production-source-preview');
const bar=document.createElement('div');
bar.className='timeline-live-bar workflow-actions';
bar.innerHTML=`<button type="button" class="primary" id="timeline-live-play">▶ 재생 (한국어 음성 포함)</button><button type="button" id="timeline-live-stop">■ 정지</button><button type="button" class="outline" id="timeline-wide">⤢ 넓게 보기</button><span id="timeline-live-note" class="hint"></span>`;
section.querySelector('h3').after(bar);
bar.querySelector('#timeline-wide').after(section.querySelector('.timeline-zoom'));
const slot=document.createElement('div');
slot.id='timeline-wide-slot';
// Dock under the editing column so the phone preview (and its captions) stays uncovered.
document.querySelector('.production-workspace>div:not(.preview-pane)').append(slot);
const home=document.createComment('timeline-home');
section.before(home);
function setWide(wide){
  (wide?slot:home.parentNode).insertBefore(section,wide?null:home.nextSibling);
  section.classList.toggle('wide',wide);
  $('#timeline-wide').textContent=wide?'⤡ 원래 크기':'⤢ 넓게 보기';
  localStorage.setItem('mflow-timeline-wide',wide?'1':'0');
}
$('#timeline-wide').onclick=()=>setWide(!section.classList.contains('wide'));
setWide(localStorage.getItem('mflow-timeline-wide')!=='0');

// ---- live playback: source video in edit order + narration/music clips at their timeline place
const players={narration:new Audio(),music:new Audio()};
// Background stem (voices out) runs in source time, so it follows the source video, not the output clock.
const backgroundPlayer=new Audio();backgroundPlayer.preload='auto';
for(const audio of Object.values(players))audio.preload='auto';
let live=false,frame=0,savedVolume=null,lastPaint=0;
function mix(){return typeof audioMix!=='undefined'&&audioMix?audioMix:null;}
function trackSource(key){
  const track=mix()?.[key],clip=track?.clip;
  if(!clip||track.muted||!track.volume)return null;
  return {clip,volume:Math.min(1,track.volume/100),url:`/api/production/asset?id=${encodeURIComponent(activeProject)}&kind=clip:${clip.id}`};
}
function note(){
  const voice=trackSource('narration');
  const bg=mix()?.background_volume;
  $('#timeline-live-note').textContent=!voice&&bg?`원본 목소리 없이 배경음 ${bg}%만 나와요.`:voice?`나레이션 “${voice.clip.name||'음성'}” 포함 · 원본 소리 ${mix().source_volume}%${mix().background_volume?` · 배경음 ${mix().background_volume}%`:''}`:'나레이션 트랙이 없으면 원본 소리만 나와요.';
}
function sync(){
  if(!live)return;
  const time=cueTime();
  for(const [key,audio] of Object.entries(players)){
    const source=trackSource(key);
    if(!source){audio.pause();continue;}
    if(!audio.src.endsWith(source.url))audio.src=source.url;
    audio.volume=source.volume;
    const local=time-source.clip.at+source.clip.in;
    if(local<source.clip.in||local>=source.clip.out||video.paused){audio.pause();continue;}
    if(audio.paused||Math.abs(audio.currentTime-local)>0.25)audio.currentTime=local;
    if(audio.paused)audio.play().catch(()=>{});
  }
  const bg=mix()?.background_volume,muted=$('#production-form').elements.mute.checked;
  if(bg&&!muted&&!video.paused){
    const url=`/api/production/asset?id=${encodeURIComponent(activeProject)}&kind=background`;
    if(!backgroundPlayer.src.endsWith(url))backgroundPlayer.src=url;
    backgroundPlayer.volume=Math.min(1,bg/100);
    if(backgroundPlayer.paused||Math.abs(backgroundPlayer.currentTime-video.currentTime)>0.25)backgroundPlayer.currentTime=video.currentTime;
    if(backgroundPlayer.paused)backgroundPlayer.play().catch(()=>{});
  }else backgroundPlayer.pause();
  const end=typeof mixerDuration==='function'?mixerDuration():0;
  if(!clipItems.length&&end&&time>=end-0.03){stop();return;}
  if(clipItems.length&&!clipPlaying&&video.paused){stop();return;}
  if($('#production-form').elements.karaoke?.checked&&performance.now()-lastPaint>80){lastPaint=performance.now();stylePreview();}
  frame=requestAnimationFrame(sync);
}
function start(){
  try{if(clipItems.length)validateClipTimeline();}catch(error){message(error.message);return;}
  stop();
  if(!mixVideo.hidden)mixVideo.pause();
  const current=mix();
  savedVolume={volume:video.volume,muted:video.muted};
  video.volume=current?Math.min(1,current.source_volume/100):1;
  video.muted=$('#production-form').elements.mute.checked||(current&&!current.source_volume);
  const at=Math.min(cueTime(),Math.max(0,mixerDuration()-0.2));
  seekOutputTime(at>=mixerDuration()-0.3?0:at);
  live=true;
  if(clipItems.length)clipPlaying=true;
  note();
  video.play().then(()=>{frame=requestAnimationFrame(sync);}).catch(error=>{stop();message(error.message);});
}
function stop(){
  if(!live&&!savedVolume)return;
  live=false;cancelAnimationFrame(frame);
  for(const audio of Object.values(players))audio.pause();
  backgroundPlayer.pause();
  if(clipItems.length)stopClipPreview();else video.pause();
  if(savedVolume){video.volume=savedVolume.volume;video.muted=savedVolume.muted;savedVolume=null;}
}
window.timelineLiveStop=stop;window.timelinePlayers=players;
$('#timeline-live-play').onclick=start;
$('#timeline-live-stop').onclick=stop;
// "편집 순서로 재생" uses the same live player; the mixer's own button still renders the exact mix.
$('#clip-play').onclick=start;
video.addEventListener('pause',()=>{if(live&&!clipPlaying)setTimeout(()=>{if(video.paused&&!clipPlaying)stop();},50);});
$('#production-dialog').addEventListener('close',stop);

// ---- scrub: press on the ruler or an empty spot of any lane and drag
let scrub=null;
function timeAt(event){
  const ruler=grid.querySelector('.timeline-ruler')||grid;
  const rect=ruler.getBoundingClientRect();
  return Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width))*mixerDuration();
}
grid.addEventListener('pointerdown',event=>{
  if(event.button!==0||event.target.closest('.timeline-bar,[data-trim-edge]'))return;
  if(!event.target.closest('.timeline-ruler,.timeline-lane,.timeline-playhead'))return;
  stop();
  scrub={id:event.pointerId};
  grid.setPointerCapture(event.pointerId);
  seekTimeline(timeAt(event));
  event.preventDefault();
});
grid.addEventListener('pointermove',event=>{
  if(!scrub||scrub.id!==event.pointerId)return;
  seekTimeline(timeAt(event));
});
for(const type of ['pointerup','pointercancel'])grid.addEventListener(type,event=>{if(scrub?.id===event.pointerId)scrub=null;});

// ---- keyboard: ←/→ 0.1 s (Shift = 1 s), Space play/stop, while the pointer is over the timeline
let hover=false;
section.addEventListener('pointerenter',()=>hover=true);
section.addEventListener('pointerleave',()=>hover=false);
document.addEventListener('keydown',event=>{
  if(!hover||!$('#production-dialog').open||event.target.closest('input,textarea,select'))return;
  if(event.key===' '){event.preventDefault();live?stop():start();return;}
  if(event.key!=='ArrowLeft'&&event.key!=='ArrowRight')return;
  event.preventDefault();stop();
  seekTimeline(cueTime()+(event.key==='ArrowLeft'?-1:1)*(event.shiftKey?1:0.1));
});
})();
