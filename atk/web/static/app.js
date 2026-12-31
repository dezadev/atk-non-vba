let state={video_files:[],audio_files:[],download_queue_items:[],downloaded_items:[],status:'',progress:0,log:[],mode:''};
const selected={videos:new Set(),audios:new Set(),queue:new Set()};
const selectedShortIds=new Set();
let renderedShortAnalysisId='';
async function api(path, data){const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data||{})}); const j=await r.json(); if(!r.ok||j.error){alert(j.error||'Permintaan gagal');} await refresh(); return j;}
async function refresh(){const r=await fetch('/api/state'); state=await r.json(); render();}
async function copyLog(){const notice=document.getElementById('copyLogNotice');const content=(state.log||[]).join('\n');try{if(!navigator.clipboard?.writeText)throw new Error('Clipboard API tidak tersedia');await navigator.clipboard.writeText(content);}catch{const field=document.createElement('textarea');field.value=content;field.style.position='fixed';field.style.opacity='0';document.body.appendChild(field);field.focus();field.select();const copied=document.execCommand('copy');field.remove();if(!copied){notice.textContent='Tidak dapat menyalin log.';return;}}notice.textContent='Log disalin. Tekan Ctrl+V untuk menempel.';setTimeout(()=>{notice.textContent='';},2500);}
function fileName(value){return String(value).split(/[\\/]/).pop();}
function renderList(id, values){const box=document.getElementById(id); box.innerHTML=''; values.forEach((v,i)=>{const d=document.createElement('div'); d.className='item '+(selected[id]?.has(i)?'selected':''); const text=(id==='videos'||id==='audios')?fileName(v):(v.title||v); d.textContent=(i+1)+'. '+text; d.title=(v.title||v); d.onclick=()=>{selected[id].has(i)?selected[id].delete(i):selected[id].add(i); render();}; box.appendChild(d);});}
function renderPairs(){if(document.activeElement?.matches('#pairs select')) return; const box=document.getElementById('pairs'); box.innerHTML=''; const audios=state.audio_files||[]; (state.media_pairs||[]).forEach((pair,index)=>{const row=document.createElement('div'); row.className='item'; const label=document.createElement('span'); label.textContent=(index+1)+'. '+fileName(pair.video)+' → '; const select=document.createElement('select'); const empty=document.createElement('option'); empty.value=''; empty.textContent='Pilih audio...'; select.appendChild(empty); audios.forEach(audio=>{const option=document.createElement('option'); option.value=audio; option.textContent=fileName(audio); option.selected=audio===pair.audio; select.appendChild(option);}); select.onchange=()=>api('set_pair',{index,audio:select.value||null}); row.append(label,select); box.appendChild(row);}); if(!state.media_pairs?.length) box.textContent='Tambahkan video pada tab Gabung Media untuk membuat daftar pasangan.';}

function renderShortCandidates(){
 const data=state.short_video||{}; const box=document.getElementById('shortCandidates'); const candidates=data.candidates||[];
 if(data.analysis_id!==renderedShortAnalysisId){selectedShortIds.clear();renderedShortAnalysisId=data.analysis_id||'';}
 box.innerHTML='';
 if(!candidates.length){box.textContent='Belum ada hasil analisis.';return;}
 candidates.forEach(item=>{
  const row=document.createElement('div');row.className='short-candidate';
  const check=document.createElement('input');check.type='checkbox';check.checked=selectedShortIds.has(item.id);
  check.onchange=()=>check.checked?selectedShortIds.add(item.id):selectedShortIds.delete(item.id);
  const body=document.createElement('div');const title=document.createElement('h4');title.textContent=item.title+' · '+formatShortTime(item.start_seconds)+'–'+formatShortTime(item.end_seconds)+' · skor '+item.score+'/100';
  const reason=document.createElement('p');reason.textContent=item.reason||'Alasan tidak tersedia.';
  const keywords=document.createElement('p');keywords.className='muted';keywords.textContent=(item.keywords_matched||[]).length?'Kata kunci: '+item.keywords_matched.join(', '):'Kata kunci tidak terdeteksi';
  const preview=document.createElement('button');preview.type='button';preview.textContent='Pratinjau';preview.onclick=()=>previewShortClip(item.start_seconds,item.end_seconds);
  body.append(title,reason,keywords);row.append(check,body,preview);box.appendChild(row);
 });
}
function formatShortTime(seconds){seconds=Math.max(0,Math.floor(Number(seconds)||0));const h=Math.floor(seconds/3600),m=Math.floor(seconds%3600/60),s=seconds%60;return h?String(h).padStart(2,'0')+':'+String(m).padStart(2,'0')+':'+String(s).padStart(2,'0'):String(m).padStart(2,'0')+':'+String(s).padStart(2,'0');}
function render(){document.getElementById('mode').textContent='Mode: '+state.mode; renderList('videos',state.video_files); renderList('audios',state.audio_files); renderList('queue',state.download_queue_items); renderList('done',state.downloaded_items); renderPairs(); document.getElementById('downloadDir').value=state.download_dir||''; const pairOut=document.getElementById('pairOutputDir'); if(document.activeElement!==pairOut) pairOut.value=state.pair_output_dir||pairOut.value; const out=document.getElementById('output'); if(document.activeElement!==out) out.value=state.output_path||out.value; document.getElementById('status').textContent=state.status||''; document.getElementById('progress').style.width=(state.progress||0)+'%'; document.getElementById('log').textContent=(state.log||[]).join('\n'); document.getElementById('log').scrollTop=document.getElementById('log').scrollHeight; const shorts=state.short_video||{}; renderShortKeyStatus(); const shortStatus=document.getElementById('shortStatus');if(shortStatus)shortStatus.textContent=shorts.message||'';const shortOutput=document.getElementById('shortOutputDir');if(shortOutput&&document.activeElement!==shortOutput)shortOutput.value=shorts.output_dir||shortOutput.value;renderShortCandidates();}
async function chooseVideos(){const paths=await window.pywebview.api.choose_videos(); if(paths?.length) await api('add_media',{kind:'video',paths});}
async function chooseAudios(){const paths=await window.pywebview.api.choose_audios(); if(paths?.length) await api('add_media',{kind:'audio',paths});}
async function chooseOutput(){const path=await window.pywebview.api.choose_output(); if(path) document.getElementById('output').value=path;}
async function chooseDownloadDir(){const path=await window.pywebview.api.choose_download_dir(); if(path) await api('set_download_dir',{path});}
async function choosePairOutputDir(){const path=await window.pywebview.api.choose_output_dir(); if(path) await api('set_pair_output_dir',{path});}
function removeSelected(kind){api('remove',{kind,indices:[...selected[kind]]}); selected[kind].clear();}
function shuffleList(kind){api('shuffle',{kind});} function shuffleAll(){api('shuffle',{kind:'all'});} function val(n){return document.querySelector('input[name='+n+']:checked').value;}
function startMerge(){api('merge',{output:document.getElementById('output').value,duration_mode:val('duration'),video_volume:+document.getElementById('videoVolume').value,audio_volume:+document.getElementById('audioVolume').value,overwrite:document.getElementById('overwrite').checked});}
function pairByOrder(){api('pair_by_order');} function clearPairs(){api('clear_pairs');}
function startPairMerge(){api('pair_merge',{output_dir:document.getElementById('pairOutputDir').value,duration_mode:val('pairDuration'),video_volume:+document.getElementById('pairVideoVolume').value,audio_volume:+document.getElementById('pairAudioVolume').value,overwrite:document.getElementById('pairOverwrite').checked});}
function addUrl(){api('add_url',{url:document.getElementById('playlistUrl').value}); document.getElementById('playlistUrl').value='';}
function loadPlaylist(){api('load_playlist',{url:document.getElementById('playlistUrl').value});}
function startDownload(){api('download',{url:document.getElementById('playlistUrl').value,media_format:val('format')});}
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tab,.panel').forEach(x=>x.classList.remove('active')); b.classList.add('active'); document.getElementById(b.dataset.tab).classList.add('active');});
refresh(); setInterval(refresh,1000);

function renderShortKeyStatus(){const provider=document.getElementById('shortProvider')?.value||'gemini';const data=state.short_video||{};const configured=provider==='gemini'?data.gemini_api_key_configured:data.api_key_configured;document.getElementById('providerKeyLabel').textContent=(provider==='gemini'?'Gemini':'OpenAI')+' API Key';document.getElementById('providerKeyStatus').textContent=configured?'API key tersimpan aman di Windows Credential Manager.':'API key belum disimpan.';const modelRow=document.getElementById('geminiModelRow');if(modelRow)modelRow.hidden=provider!=='gemini';}
async function saveProviderKey(){const provider=document.getElementById('shortProvider').value;const result=await api(provider==='gemini'?'save_gemini_key':'save_openai_key',{key:document.getElementById('providerKey').value});if(result.ok)document.getElementById('providerKey').value='';}
async function clearProviderKey(){const provider=document.getElementById('shortProvider').value;await api(provider==='gemini'?'clear_gemini_key':'clear_openai_key');document.getElementById('providerKey').value='';selectedShortIds.clear();}
async function chooseShortOutputDir(){const path=await window.pywebview.api.choose_download_dir();if(path)document.getElementById('shortOutputDir').value=path;}
async function analyzeShortVideo(){await api('analyze_shorts',{url:document.getElementById('shortUrl').value,clip_count:Number(document.getElementById('shortCount').value),keywords:document.getElementById('shortKeywords').value,provider:document.getElementById('shortProvider').value,model:document.getElementById('geminiModel').value});}
async function exportShortClips(){await api('export_shorts',{ids:[...selectedShortIds],output_dir:document.getElementById('shortOutputDir').value});}

function previewShortClip(start,end){const video=document.getElementById('shortPreview');video.style.display='block';video.dataset.end=String(end);video.onloadedmetadata=()=>{video.currentTime=start;video.play().catch(()=>{});};video.ontimeupdate=()=>{if(video.currentTime>=Number(video.dataset.end)){video.pause();}};video.src='/short-source';video.load();}
