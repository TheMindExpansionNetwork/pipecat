const $ = (id) => document.getElementById(id);
const out = $('console');
function log(x){
  const text = typeof x === 'string' ? x : JSON.stringify(x, null, 2);
  out.textContent = `[${new Date().toLocaleTimeString()}] ${text}\n\n` + out.textContent;
}
async function api(path, opts={}){
  const r = await fetch(path, {headers:{'content-type':'application/json'}, ...opts});
  const data = await r.json();
  if(!r.ok) throw data;
  return data;
}
function pill(name, value, ok=true){
  return `<div class="pill"><b>${name}</b><span class="${ok?'ok':'bad'}">${value}</span></div>`;
}
async function refresh(){
  try{
    const h = await api('/api/health');
    const cfg = h.config;
    $('status').innerHTML = [
      pill('Server', h.ok ? 'ONLINE' : 'DOWN', h.ok),
      pill('ASR', `${cfg.asr_model} @ ${cfg.asr_base_url || 'unset'}`, !!cfg.asr_base_url),
      pill('TTS', `${cfg.tts_model} / ${cfg.tts_voice} @ ${cfg.tts_base_url || 'unset'}`, !!cfg.tts_base_url),
      pill('LLM', `${cfg.llm_model} @ ${cfg.llm_base_url || 'unset'}`, !!cfg.llm_base_url),
      pill('VAD', `${h.state.vad?.active_provider || cfg.vad_provider} conf=${cfg.vad_confidence}`, true),
      pill('Calls', `${h.state.calls_started} started, ${h.state.active_peer_connections} active`, true)
    ].join('');
    $('vadProvider').value = cfg.vad_provider;
    $('vadConfidence').value = cfg.vad_confidence;
    $('vadStart').value = cfg.vad_start_secs;
    $('vadStop').value = cfg.vad_stop_secs;
    $('vadMin').value = cfg.vad_min_volume;
  }catch(e){ log(e); }
}
async function warm(target){
  log(`warming ${target}...`);
  try{ log(await api('/api/warm-up', {method:'POST', body:JSON.stringify({target})})); }
  catch(e){ log(e); }
  refresh();
}
document.querySelectorAll('[data-warm]').forEach(btn=>btn.onclick=()=>warm(btn.dataset.warm));
$('warmAll').onclick=()=>warm('all');
$('cool').onclick=async()=>{ log('cooling down local sessions...'); try{ log(await api('/api/cool-down',{method:'POST'})); }catch(e){ log(e); } refresh(); };
$('saveVad').onclick=async()=>{
  const body = {
    provider: $('vadProvider').value,
    confidence: Number($('vadConfidence').value),
    start_secs: Number($('vadStart').value),
    stop_secs: Number($('vadStop').value),
    min_volume: Number($('vadMin').value)
  };
  try{ log(await api('/api/vad',{method:'POST', body:JSON.stringify(body)})); }catch(e){ log(e); }
  refresh();
};
refresh();
setInterval(refresh, 7000);
