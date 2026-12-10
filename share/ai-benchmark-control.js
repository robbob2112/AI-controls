'use strict';
const el=id=>document.getElementById(id);
const labels={context:'Context tokens',threads:'CPU threads',batch:'Batch tokens',microbatch:'SYCL microbatch',
 flash:'Flash attention',kv:'KV cache',sycl_graph:'SYCL graphs',sycl_xmx:'SYCL XMX',radeon_compute:'Radeon Vulkan compute queues',
 temperature:'Temperature',seed:'Seed',cpu_threads:'CPU threads',cpu_quota:'CPU quota (cores)',cpu_affinity:'CPU affinity'};
const helpText={
 cpu_threads:'Sets how many PyTorch worker threads can do model math in parallel. Higher counts may improve speed and increase CPU heat.',
 cpu_quota:'Caps CPU time in units equivalent to one fully busy logical CPU each. A quota of four lets threads together use up to four CPUs’ worth of compute.',
 cpu_affinity:'Restricts the benchmark to specific logical CPUs. With none selected, Linux can schedule it on any available CPU. Use Ctrl-click or Cmd-click to select or clear individual CPUs.',
 context:'Sets the maximum number of tokens kept in context. Longer context uses more memory.',
 threads:'Sets the number of CPU worker threads used by the backend. It can affect prompt processing and CPU overhead.',
 batch:'Sets how many prompt tokens the backend can process in a batch. Larger batches can improve throughput and use more memory.',
 microbatch:'Sets how many tokens SYCL processes in each smaller chunk of a batch. It cannot exceed the batch size.',
 flash:'Selects whether to use optimized attention kernels. Support and performance depend on the model and backend.',
 kv:'Selects the format for the cached attention state. Lower precision can save memory and change generation quality.',
 sycl_graph:'Lets SYCL capture and reuse a sequence of GPU operations. This can reduce dispatch overhead on supported models.',
 sycl_xmx:'Controls use of Intel matrix accelerators in SYCL. Changing it can affect speed and kernel compatibility.',
 radeon_compute:'Selects the Vulkan compute queue configuration for Radeon. Safe uses HAL’s compatibility configuration, while Default lets the driver choose.',
 temperature:'Controls randomness in token sampling. Lower values favor more predictable output.',
 seed:'Sets the initial random seed used for sampling. Reusing it helps repeat a test under the same backend and settings.',
 duration:'Sets how long a timed workload measures performance. For fixed work, this is the maximum time allowed to complete the cases.',
 schedule:'Sets the earliest start in Mountain time. Other eligible tests can run while a scheduled test waits.',
 placement:'NOW makes the test eligible immediately at the front of the queue. START and END set its position and honor the earliest start.',
 cooldown:'Adds a separate queue entry that cools the GPU toward its starting temperature. The selected time limits how long that entry waits.',
 rearPercent:'Sets the rear fan duty during a timed Radeon Vulkan test. Leave it blank for automatic control.',
 gpu:'Compare queues a separate timed or fixed-work Vulkan run on each GPU. Split runs one timed Vulkan workload with model weights on both GPUs.',
 model:'The size shown estimates memory for the model files. Actual RAM or VRAM use can be higher because of context, caches and runtime buffers.',
 suite:'Timed workloads measure performance for the chosen duration. Fixed work runs a set of cases until they finish or the duration limit expires.'
};
function appendHelp(header,key){
 const text=helpText[key];
 if(!text)return;
 const badge=document.createElement('button');
 badge.type='button';badge.className='helpBadge';badge.textContent='?';
 badge.setAttribute('aria-label','About '+(labels[key]||key));
 const tip=document.createElement('span');
 tip.className='helpTip';tip.id='help-'+key;tip.textContent=text;
 tip.setAttribute('role','tooltip');badge.setAttribute('aria-describedby',tip.id);
 header.append(badge,tip);
}
for(const key of ['model','gpu','duration','schedule','placement','cooldown','rearPercent','suite']){
 const control=el(key),label=control.parentElement;
 const field=document.createElement('div'),header=document.createElement('div');
 field.className='settingField';header.className='settingLabel';
 if(label.id){field.id=label.id;field.hidden=label.hidden;label.removeAttribute('id');}
 label.replaceWith(field);
 label.htmlFor=key;
 header.append(label);appendHelp(header,key);
 field.append(header,control);
}
const zone='America/Denver';
const display=new Intl.DateTimeFormat(undefined,{timeZone:zone,dateStyle:'short',timeStyle:'short'});
const parts=new Intl.DateTimeFormat('en-CA',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
let state=null,reading=false,writing=false,lastModels='';
function wallValue(date){
 const p=Object.fromEntries(parts.formatToParts(date).map(x=>[x.type,x.value]));
 return p.year+'-'+p.month+'-'+p.day+'T'+p.hour+':'+p.minute;
}
function scheduled(value){
 if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value))throw Error('Choose a Mountain time.');
 const wall=Date.parse(value+'Z');let guess=wall;
 for(let i=0;i<3;i++)guess+=wall-Date.parse(wallValue(new Date(guess))+'Z');
 if(wallValue(new Date(guess))!==value)throw Error('This Mountain time does not exist.');
 return new Date(guess).toISOString();
}
function cell(row,value){
 const td=row.insertCell();
 td.textContent=value;
 return td;
}
function action(label,click,disabled=false){
 const button=document.createElement('button');
 button.type='button';button.textContent=label;button.onclick=click;button.disabled=disabled;
 return button;
}
function message(value,error=false){
 el('announcement').className=error?'warning':'';
 el('announcement').textContent=value;
}
function when(seconds){return Number.isFinite(seconds)?display.format(new Date(seconds*1000)):'—'}
function durationClock(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  return [Math.floor(total/3600), Math.floor(total/60)%60, total%60]
    .map(value => String(value).padStart(2,"0")).join(":");
}
function tickRunClocks() {
  const now = Date.now()/1000;
  for (const field of document.querySelectorAll("[data-run-clock]")) {
    const stamp = Number(field.dataset.stamp);
    field.textContent = field.dataset.runClock === "elapsed" ? durationClock(now-stamp)
      : stamp > now ? durationClock(Math.ceil(stamp-now)) : "Estimating…";
  }
}
function runClock(mode, stamp) {
  const field = document.createElement("span");
  field.dataset.runClock = mode;
  field.dataset.stamp = stamp || 0;
  return field;
}
setInterval(tickRunClocks,1000);
function elapsed(start){
 const seconds=Math.max(0,Math.floor(Date.now()/1000-start));
 return Math.floor(seconds/60)+'m '+seconds%60+'s';
}
async function api(data){
 const response=await fetch('/llama/benchmark-control/api',data?
  {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{cache:'no-store'});
 const result=await response.json();
 if(!response.ok||result.ok===false)throw Error(result.error||'Request failed');
 return result;
}
async function mutate(data){
 if(writing)return;
 writing=true;
 try{message((await api(data)).message);await refresh()}
 catch(error){message(error.message,true)}
 finally{writing=false}
}
let durationSuite;
function configureDuration(fixed){
 const select=el('duration'),minutes=el('minutes');
 let units=el('aiperf-units');
 if (units) units.hidden=fixed!=='aiperf';
 if (fixed === 'aiperf') {
  if (!units) {
   units=document.createElement('select'); units.id='aiperf-units'; units.setAttribute('aria-label','Duration unit');
   units.replaceChildren(...[['seconds',1],['minutes',60],['hours',3600]].map(([t,v])=>new Option(t,v)));
   minutes.after(units);
  }
  const caption=el('customDuration').firstChild;
  if (caption.nodeType===Node.TEXT_NODE) caption.textContent='Custom duration ';

  if (durationSuite !== fixed) {
   durationSuite = fixed;
   select.replaceChildren(...[['0','No time limit'],['10','10 seconds'],['60','1 minute'],['300','5 minutes'],['3600','1 hour'],['custom','Custom…']].map(([v,t])=>new Option(t,v)));
   minutes.min='0'; units.value='60'; minutes.removeAttribute('max'); minutes.value=1;
  }
  el('timeLabel').textContent='Time limit';
  el('customDuration').hidden=select.value!=='custom'; minutes.disabled=select.value!=='custom';
  return;
 }
 if (units && el('customDuration').firstChild.nodeType===Node.TEXT_NODE) el('customDuration').firstChild.textContent='Custom duration (minutes)';
 if(durationSuite!==fixed){
  durationSuite=fixed;
  const choices=fixed?[[600,'10 minutes'],[1800,'30 minutes'],[3600,'1 hour'],[7200,'2 hours'],[14400,'4 hours'],[28800,'8 hours']]:
   [[10,'10 seconds'],[60,'1 minute'],[300,'5 minutes'],[600,'10 minutes'],[900,'15 minutes'],[1800,'30 minutes'],[2700,'45 minutes'],[3600,'1 hour']];
  select.replaceChildren(...choices.map(([seconds,label])=>new Option(label,seconds)),new Option('Custom…','custom'));
  select.value=fixed?'14400':'3600';
  minutes.min=fixed?10:10/60;
  minutes.max=fixed?480:60;
  minutes.value=fixed?240:60;
 }
 const custom=select.value==='custom';
 el('timeLabel').textContent=fixed?'Duration limit':'Duration';
 el('customDuration').hidden=!custom;
 minutes.disabled=!custom;
}
el('duration').onchange=()=>configureDuration(durationSuite);
function readTuning(){
 const tuning={};
 for(const item of el('advanced').querySelectorAll('select')){
  if(item.multiple){
   const cpus=Array.from(item.selectedOptions,option=>Number(option.value));
   if(cpus.length)tuning[item.name]=cpus;
  }else if(item.value)tuning[item.name]=JSON.parse(item.value);
 }
 return tuning;
}
function setTuning(select,value){
 if(select.multiple){
  for(const option of select.options)option.selected=(value||[]).includes(Number(option.value));
 }else select.value=value===undefined?'':JSON.stringify(value);
}
function configure(){
 const model=el('model').value;
 const littlebit=model==='littlebit-qwen3:8b-0.55bpw';
 const native=model.startsWith('llama.cpp/');
 const gpu=el('gpu'),backend=el('backend'),suite=el('suite');
 gpu.options[2].disabled=!littlebit;backend.options[2].disabled=!littlebit;
 gpu.disabled=littlebit||native;backend.disabled=littlebit||native;suite.disabled=littlebit||native;
 el('cooldown').disabled=littlebit;
 if(littlebit){gpu.value='cpu';backend.value='littlebit';suite.value='fixed';el('cooldown').value='0';}
 else if(native){gpu.value='b65';backend.value='sycl';suite.value='hourly';}
 else if(gpu.value==='cpu'){gpu.value='b65';backend.value='vulkan';}
 const supportsSycl=gpu.value==='b65';
 const compare=gpu.value==='compare';
 const split=gpu.value==='both';
 if(split){suite.value='hourly';suite.disabled=true;}
 el('parallel').disabled=littlebit||split||compare;
 const fixed=el('suite').value==='fixed';
 el('backend').options[1].disabled=!supportsSycl||fixed;
 if(el('backend').selectedOptions[0].disabled)el('backend').value='vulkan';
 configureDuration(fixed);
 el('schedule').disabled=el('placement').value==='now';
 el('rearSetting').hidden=true;el('rearPercent').disabled=el('rearSetting').hidden;
 const sycl=el('backend').value==='sycl';
 const old=readTuning();
 el('advanced').replaceChildren();
 const options=littlebit?state?.cpu_options:state?.options;
 for(const [key,values] of Object.entries(options||{})){
  if((['microbatch','sycl_graph','sycl_xmx'].includes(key)&&!sycl)||key==='radeon_compute')continue;
  const field=document.createElement('div');field.className='settingField';
  const header=document.createElement('div');header.className='settingLabel';
  const label=document.createElement('label');
  const select=document.createElement('select');select.name=key;select.id='tuning-'+key;
  label.htmlFor=select.id;label.textContent=labels[key]||key;
  if(key==='cpu_affinity'){select.multiple=true;select.size=6;}
  else select.add(new Option(littlebit?'Default (8)':'Backend default',''));
  for(const value of values)select.add(new Option(String(value),JSON.stringify(value)));
  setTuning(select,old[key]);
  header.append(label);appendHelp(header,key);
  field.append(header,select);el('advanced').append(field);
 }
}
function modelOptionLabel(model){
 const label=model.label||model.name;
 if(!model.size)return label;
 const size=(model.size/2**30).toFixed(1);
 return label+' · ~'+size+' GiB '+(model.source==='LittleBit'?'checkpoint':'model');
}
function render(data){
 const first=state===null;
 state=data;
 el('availability').textContent=data.editable?'Queue controls ready.':'Viewing the queue while the running worker finishes. Queue changes unlock after its upgrade.';
 el('pullButton').disabled=!data.editable||!['idle','failed','success'].includes(data.pull.status);
 const runnable=data.models.filter(model=>model.benchmark);
 const models=runnable.map(model=>model.name);
 el('createButton').disabled=!data.editable||!runnable.length;
 const signature=JSON.stringify(data.models);
 const signatureChanged=signature!==lastModels;
 if(signatureChanged){
  const previous=el('model').value;
  el('model').replaceChildren(...runnable.map(model=>new Option(modelOptionLabel(model),model.name)));
  if(models.includes(previous))el('model').value=previous;
  el('installed').replaceChildren(...data.models.map(model=>{
   const li=document.createElement('li');
   li.textContent=(model.label||model.name)+(model.size?' · '+(model.size/1e9).toFixed(1)+' GB':'')+(model.benchmark?'':' · chat only');
   return li;
  }));
  lastModels=signature;
 }
 if(first||signatureChanged)configure();
 el('loaded').textContent=data.loaded.length?'Loaded in memory: '+data.loaded.map(model=>model.name+' · '+model.backend+
  (model.vram?' · '+(model.vram/1073741824).toFixed(1)+' GiB VRAM':'')).join('; '):'No models reported loaded in memory.';
 const pull=data.pull;
 el('pullStatus').textContent=pull.model?pull.model+' · '+(pull.error||pull.status)+
  (pull.total&&pull.completed?' · '+Math.round(100*pull.completed/pull.total)+'% of current layer':''):'';
 const running=el('running');running.replaceChildren();
 if(!data.running.length)cell(running.insertRow(),'No tests running.');
 for(const item of data.running){
  const row=running.insertRow();
  cell(row,'').append(parameterButton([item.job.model||item.job.kind,item.job.gpu,item.job.parallel?'Overlap enabled':''].filter(Boolean).join(' · '),item.job));
  cell(row,item.status);cell(row,'').append(runClock('elapsed',item.started));
  const remaining=cell(row,''); remaining.append(runClock('remaining', item.eta));
  remaining.title=item.eta_mode || 'Waiting for measurable progress'; tickRunClocks();
  const stop=action(item.terminating?'Stopping…':'Terminate',()=>{
   if(window.confirm('Terminate '+(item.job.model||item.job.kind)+' and archive partial results?')){
    mutate({op:'terminate',id:item.id,confirmed:true});
   }
  },item.terminating||(!data.editable&&!item.id.startsWith('legacy-')));
  stop.className='danger';cell(row,'').append(stop);
 }
 const pending=el('pending');pending.replaceChildren();
 if(!data.pending.length)cell(pending.insertRow(),'No pending tests.');
 for(const [index,item] of data.pending.entries()){
  const row=pending.insertRow();
  const {file,token,...parameters}=item;
  cell(row,file);cell(row,'').append(parameterButton([item.model||item.kind,item.profile,item.gpu,item.parallel?'Overlap enabled':''].filter(Boolean).join(' · '),parameters));
  cell(row,item.not_before?when(Date.parse(item.not_before)/1000):'Eligible now');
  const controls=cell(row,'');controls.className='actions';
  controls.append(action('Up',()=>mutate({op:'reorder',file:item.file,direction:'up'}),!data.editable||index===0),
   action('Down',()=>mutate({op:'reorder',file:item.file,direction:'down'}),!data.editable||index===data.pending.length-1),
   action('Terminate',()=>mutate({op:'terminate-pending',file:item.file,token:item.token}),!data.editable));
 }
}
function parameterButton(name, parameters) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = name;
  button.title = "View test parameters as JSON";
  button.onclick = () => {
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", "Test parameters");
    dialog.style.maxWidth = "min(90vw, 75ch)";
    const heading = document.createElement("h2");
    heading.textContent = name;
    const json = document.createElement("pre");
    json.style.cssText = "max-height:60vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere";
    json.textContent = JSON.stringify(parameters, null, 2);
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "Close";
    close.onclick = () => dialog.close();
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    dialog.append(heading, json, close);
    document.body.append(dialog);
    dialog.showModal();
  };
  return button;
}

async function refresh(){
 if(reading)return;
 reading=true;
 try{render(await api())}catch(error){message(error.message,true)}
 finally{reading=false}
}
el('schedule').value=wallValue(new Date());
for(const id of ['model','gpu','backend','suite','placement'])el(id).onchange=configure;
el('create').onsubmit=event=>{
 event.preventDefault();
 try{
  const tuning=readTuning();
  const placement=el('placement').value;
  const cooldown=Number(el('cooldown').value);
  mutate({op:'create',model:el('model').value,gpu:el('gpu').value,backend:el('backend').value,suite:el('suite').value,
   seconds:el('duration').value==='custom'?Math.round(Number(el('minutes').value)*60):Number(el('duration').value),placement,not_before:placement==='now'?null:scheduled(el('schedule').value),
   cooldown:cooldown>0,cooldown_seconds:cooldown*60,tuning,
   parallel:!el('parallel').disabled&&el('parallel').checked,rear_percent:el('rearPercent').disabled||!el('rearPercent').value?null:Number(el('rearPercent').value)});
 }catch(error){message(error.message,true)}
};
el('pull').onsubmit=event=>{event.preventDefault();mutate({op:'pull',model:el('pullName').value.trim()})};
let aiReplay = null;
function fillBenchmark(job,label){
 if (job.profile === 'aiperf') {
   aiReplay = job;
   el('suite').value = 'aiperf';
   el('model').value = job.model;
   configure();
   message(label + ' settings loaded. Review and choose Queue AIPerf test.');
   return;
 }
 const profiles={
  'radeon-vulkan':['r9700','vulkan','hourly'],
  'b65-vulkan-hours':[job.gpu,'vulkan','hourly'],
  'b65-sycl-hours':['b65','sycl','hourly'],
  'dual-vulkan-hours':['both','vulkan','hourly'],
  'fixed-work-v1':[job.gpu,'vulkan','fixed'],
  'littlebit-cpu':['cpu','littlebit','fixed']
 };
 const profile=profiles[job.profile];
 if(!profile)throw Error('This archived benchmark profile cannot be edited on this form.');
 const [gpu,backend,suite]=profile;
 const installed=Array.from(el('model').options).some(item=>item.value===job.model);
 el('model').value=installed?job.model:'';
 el('gpu').value=gpu;el('suite').value=suite;el('backend').value=backend;
 el('placement').value='now';
 el('cooldown').value='0';
 configure();
 const seconds=suite==='fixed'?job.timeout_seconds||14400:job.duration_seconds||3600;
 el('duration').value=Array.from(el('duration').options).some(option=>option.value===String(seconds))?String(seconds):'custom';
 el('minutes').value=seconds/60;
 configureDuration(suite==='fixed');
 el('parallel').checked=job.parallel===true;
 el('rearPercent').value=job.rear_percent??'';
 for(const item of el('advanced').querySelectorAll('select')){
  setTuning(item,job.tuning?.[item.name]);
 }
 message(installed?label+' settings loaded. Review and choose Queue test.':
  'The archived model '+job.model+' is unavailable. Choose an installed model before queueing.',!installed);
 document.querySelector('#create').scrollIntoView({block:'start'});
}
async function showReplay(){
 const id=new URLSearchParams(location.search).get('replay');
 if(!id)return;
 try{
  const result=await api({op:'replay-preview',id});
  const job=result.job;
  if(job.kind==='benchmark'){fillBenchmark(job,result.label);return;}
  const details=[job.model||'Cooldown',job.profile,job.gpu,
   job.duration_seconds?job.duration_seconds/60+' min':null,
   Object.keys(job.tuning||{}).length?JSON.stringify(job.tuning):null].filter(Boolean);
  el('replayTitle').textContent=result.label+' archived test';
  el('replayDetails').textContent=details.join(' · ');
  el('replayPanel').hidden=false;
  el('replayConfirm').disabled=!result.editable;
  el('replayConfirm').onclick=()=>mutate({op:'replay',id,placement:el('replayPlacement').value});
 }catch(error){message(error.message,true)}
}
refresh().then(showReplay);setInterval(refresh,7000);

/* Convert recognized benchmark settings to data for the shared operator form. */
"use strict";
function benchmarkJsonSettings(input) {
  if (Array.isArray(input) && input.length === 1) input = input[0];
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    throw new Error("Choose one benchmark configuration or result object.");
  }
  const recognized = new Map();
  const ignored = [];
  const containers = new Set(["config","configuration","settings","parameters","options","tuning","execution","hardware","plan"]);
  const aliases = {
    suite:["suite","benchmark","benchmark_name","test_suite","benchmark_suite"],
    model:["model","model_name","model_id","model_tag"],
    backend:["backend","engine_backend","compute_backend","gpu_backend"],
    gpus:["gpu","gpus","device","devices","requested_devices","gpu_name","gpu_names"],
    split:["split","tensor_split","split_weights"],
    split_mode:["split_mode","distribution_mode"],
    flags:["flags","custom_flags","extra_flags"],
    threads:["threads","num_thread","n_threads","t"],
    batch:["batch","batch_size","n_batch","b"],
    microbatch:["microbatch","micro_batch","micro_batch_size","n_ubatch","ub"],
    flash:["flash","flash_attn","flash_attention","fa"],
    kv:["kv","kv_type","kv_cache_type","type_k","ctk"],
    sycl_graph:["sycl_graph","ggml_sycl_enable_graph"],
    sycl_xmx:["sycl_xmx","ggml_sycl_enable_xmx"],
    duration:["duration","duration_seconds","seconds"],
    context:["context","context_length","n_ctx","num_ctx"],
    temperature:["temperature","temp"],
    seed:["seed","rng_seed"],
    max_tokens:["max_tokens","max_new_tokens","generation_token_limit"],
    gpu_layers:["gpu_layers","n_gpu_layers","n_gpu_layers_offload","ngl"],
    load_mode:["load_mode","model_load_mode"],
  };
  const lookup = new Map(Object.entries(aliases).flatMap(([field,names]) => names.map(name=>[name,field])));
  const normalize = key => key.replace(/([a-z])([A-Z])/g,"$1_$2").toLowerCase().replace(/^[\s-]+/,"").replace(/[\s-]+/g,"_");
  function visit(object, prefix, depth) {
    for (const [key,value] of Object.entries(object)) {
      const word=normalize(key);
      const path=prefix+key;
      if (depth<2 && value && typeof value==="object" && !Array.isArray(value) && containers.has(word)) {
        visit(value,path+".",depth+1);
      } else if (lookup.has(word)) {
        const field=lookup.get(word);
        if (recognized.has(field)) {
          if (JSON.stringify(recognized.get(field).value)!==JSON.stringify(value)) ignored.push(path+" (conflicts with an earlier field)");
        } else {
          recognized.set(field,{path,value});
        }
      } else {
        ignored.push(path);
      }
    }
  }
  visit(input,"",0);
  return {recognized,ignored};
}
if (typeof module !== "undefined" && module.exports) module.exports = {benchmarkJsonSettings};

(() => {
"use strict";
const by = id => document.getElementById(id);
const suite = by("suite");
if (!suite || !by("normie-extra")) return;
const originalConfigure = configure;
const originalSubmit = by("create").onsubmit;
const known = [
  ["humaneval", "HumanEval+ v0.1.10", "164 tasks"],
  ["mbpp", "MBPP+ v0.2.0", "378 tasks"],
  ["bigcodebench", "BigCodeBench Instruct v0.1.4", "Instruct split"],
  ["livecodebench", "LiveCodeBench release_v6", "1,055 code-generation tasks"]
];
const standard = new Map(known.map(item => [item[0], item]));
for (const [key,label] of known) suite.add(new Option(label, key));
suite.add(new Option("AIPerf · chat", "aiperf"));
suite.add(new Option("NormieBench · five workloads", "normiebench"));
const backend = by("backend");
backend.add(new Option("CPU", "cpu"));
const gpu = by("gpu");
const model = by("model");
const form = by("create");
by("createButton").parentElement.after(by("normie-status"),by("normie-plan"));
const fanOverride = by("benchmark-fan-override");
const fanPercent = by("benchmark-fan-percent");
fanOverride.onchange = () => {
  fanPercent.disabled = !fanOverride.checked;
  if (fanOverride.checked) by("parallel").checked = false;
};

function fanTuning() {
  return fanOverride.checked ? {fan_percent:Number.parseInt(fanPercent.value,10)} : {};
}

const originalMutate = mutate;
mutate = details => originalMutate(details.op === "create" && fanOverride.checked ?
  {...details,...fanTuning(),parallel:false} : details);
const knobs = ["threads","batch","microbatch","flash","kv","gpu_layers","load_mode","sycl_graph","sycl_xmx"];
const evalKnobs = ["threads","batch","microbatch","flash","kv","context","temperature","seed","max_tokens"];
const numericChoices = {
  threads: [[1,2,4,6,8,12,16,20,24,32,48,64,96,128], 1, 128],
  batch: [[32,64,128,256,512,768,1024,1536,2048,4096], 1, 2048],
  microbatch: [[32,64,128,256,512,768,1024,1536,2048], 1, 1024],
  context: [[2048,4096,8192,12288,16384,24576,32768], 2048, 32768],
  temperature: [[0,0.1,0.2,0.4,0.6,0.7,0.8,1], 0, 1],
  seed: [[0,1,42,123,1234,12345], 0, 2147483647],
  max_tokens: [[128,256,512,1024,2048,4096,8192,16384], 1, 16384],
  gpu_layers: [[1,8,16,24,32,48,64,99], 1, 65536],
};
const pci = {"b65":"0000:04:00.0", "b65-1":"0000:09:00.0"};
const gpuAddress = value => pci[value] || (value?.startsWith("normie-pci:") ? value.slice(11) : null);
const gpuOption = address => Object.keys(pci).find(key=>pci[key]===address) || "normie-pci:"+address;
const extra = by("normie-extra");
const hiddenFields = ["duration","minutes","parallel","rearPercent"];
let catalog = null;
let requestFingerprint = null;
let previewModel = null;
let previewKind = null;
let previewRevision = 0;
let busy = false;
const isEval = () => (catalog?.runnable_standard_suites||[]).includes(suite.value);
const savedDefaults = () => catalog?.model_defaults?.[JSON.stringify([suite.value,model.value,backend.value])];

function numericBounds(key, coding) {
  const [, minimum, maximum] = numericChoices[key];
  return [minimum, !coding && knobs.includes(key) ? 65536 : maximum];
}

function numericValue(key, raw, coding) {
  const [minimum, maximum] = numericBounds(key, coding);
  const value = Number(raw);
  return /^\d+(?:\.\d+)?$/.test(String(raw)) && value >= minimum && value <= maximum &&
    (key === "temperature" || Number.isInteger(value)) ? value : null;
}

function showTuningChoices(coding) {
  const saved = savedDefaults();
  const inherited = Object.fromEntries((saved?.flags ?? []).map(flag=>flag.split("=",2)));
  const map = {threads:"-t",batch:"-b",microbatch:"-ub",flash:"-fa",kv:"-ctk",gpu_layers:"-ngl",load_mode:"-lm",
    sycl_graph:"GGML_SYCL_ENABLE_GRAPH",sycl_xmx:"GGML_SYCL_ENABLE_XMX"};
  const overrides = coding ? saved?.tuning ?? {} : Object.fromEntries(Object.entries(map)
    .filter(([,flag])=>Object.hasOwn(inherited,flag))
    .map(([key,flag])=>[key,key.startsWith("sycl_") ? inherited[flag]==="1"?"on":"off" : inherited[flag]]));
  const defaults = {...(coding ? catalog?.coding_defaults : catalog?.normiebench_defaults), ...overrides};
  defaults.gpu_layers ??= backend.value==="cpu" ? 0 : 99;
  function label(key) {
    return defaults[key] === undefined ? "Backend default" : defaults[key]+" (default)";
  }
  for (const [key, [choices]] of Object.entries(numericChoices)) {
    const field = by("normie-knob-"+key);
    const current = numericValue(key, field.value, coding);
    const values = new Set(choices.filter(value => numericValue(key, value, coding) !== null));
    if (current !== null) values.add(current);
    field.replaceChildren(new Option(label(key), ""),
      ...Array.from(values).sort((a,b)=>a-b).map(value=>new Option(String(value),String(value))));
    if (current !== null) field.value = String(current);
  }
  for (const key of ["kv", "flash", "load_mode", "sycl_graph", "sycl_xmx"]) {
    const field = by("normie-knob-"+key);
    field.options[0].text = label(key);
  }
}

function showDefaultControls() {
  const saved = savedDefaults();
  by("normie-model-default-note").textContent = saved ? "Using saved defaults for this model, suite and backend."+
    ((saved.flags ?? []).length ? " Saved engine flags: "+saved.flags.join(", ")+".":"") :
    "Save current tuning as the default for this model, suite and backend.";
  by("normie-save-defaults").disabled = !catalog || !model.value || !backend.value;
  by("normie-reset-defaults").disabled = !saved;
}

function showDefaultsTable() {
  const table = by("normie-default-list");
  const rows = Object.entries(catalog?.model_defaults ?? {}).sort(([a],[b])=>a.localeCompare(b))
    .map(([key,settings])=>{
      const [suiteId, name, engine] = JSON.parse(key);
      const label = Array.from(suite.options).find(option=>option.value===suiteId)?.text ?? suiteId;
      const flags = settings.flags ?? Object.entries(settings.tuning ?? {}).map(([option,value])=>option+"="+value);
      const row = document.createElement("tr");
      for (const text of [name,label,engine,flags.join(", ")||"Suite defaults"]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      return row;
    });
  table.tBodies[0].replaceChildren(...rows);
  table.hidden = !rows.length;
  by("normie-default-empty").hidden = !!rows.length;
}

function applyLegacyDefaults() {
  const stored = savedDefaults()?.tuning ?? {};
  for (const field of by("advanced").querySelectorAll("select")) {
    if (field.value === "" && Object.hasOwn(stored,field.name)) setTuning(field,stored[field.name]);
  }
}

async function request(data) {
  const response = await fetch("/llama/benchmark-control/api", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok || !result.ok) throw new Error(result.error || "Benchmark request failed");
  return result;
}
function describe(message) { by("normie-status").textContent = message; }
function clearPlan() {
  previewRevision += 1;
  requestFingerprint = null;
  previewModel = null;
  by("normie-plan").hidden = true;
  if (suite.value==="normiebench" || isEval()) updateQueueButton();
}
function updateQueueButton() {
  const button = by("createButton");
  button.textContent = requestFingerprint ? "Queue reviewed benchmark" : "Preview benchmark run";
  button.disabled = busy || !catalog || !model.value || !gpu.value || !backend.value;
}
function currentTuning() {
  return Object.fromEntries(knobs.flatMap(key => {
    const value = by("normie-knob-"+key).value;
    return value ? [[key, value]] : [];
  }));
}
function applyTuning(selection) {
  for (const key of knobs) by("normie-knob-"+key).value = String(selection[key] ?? "");
}
function preferences() {
  const tune = currentTuning();
  const flags = [["threads","-t"],["batch","-b"],["microbatch","-ub"],["flash","-fa"],
    ["gpu_layers","-ngl"],["load_mode","-lm"]]
    .filter(([key]) => tune[key]).map(([key, flag]) => flag+"="+tune[key]);
  if (tune.kv) flags.push("-ctk="+tune.kv,"-ctv="+tune.kv);
  for (const [key,name] of [["sycl_graph","GGML_SYCL_ENABLE_GRAPH"],["sycl_xmx","GGML_SYCL_ENABLE_XMX"]]) {
    if (tune[key]) flags.push(name+"="+(tune[key]==="on"?"1":"0"));
  }
  flags.push(...by("normie-flags").value.split(/\r?\n/).map(row=>row.trim()).filter(Boolean));
  return flags;
}
function selection() {
  const value = gpu.value;
  const address=gpuAddress(value);
  const selected = value==="both"||value==="compare" ? Object.values(pci) : (address ? [address] : []);
  const data = {
    model:model.value, backend:backend.value, gpus:selected, compare:value==="compare",
    engine_build:by("normie-engine-build").value || "default",
    ...fanTuning(),
    placement:by("placement").value, cooldown_seconds: Number(by("cooldown").value)*60,
    not_before: by("placement").value!=="now" ? scheduled(by("schedule").value) : null,
    split:value==="both"?by("normie-split").value.trim():"",
    split_mode:by("normie-mode").value, flags:preferences()
  };
  if (isEval()) {
    const pairs=evalKnobs.flatMap(key=>{
      const value=by("normie-knob-"+key).value;
      return value ? [[key,Object.hasOwn(numericChoices,key)?Number(value):value]] : [];
    });
    return {...data,suite:suite.value,flags:[],tuning:Object.fromEntries(pairs)};
  }
  return data;
}
function refreshModels() {
  for (const name of Object.keys(catalog?.model_files || {})) {
    if (!Array.from(model.options).some(option => option.value===name)) {
      const option = new Option(name,name);
      option.dataset.normieOnly="true";
      model.add(option);
    }
  }
  for (const option of model.options) {
    const unavailable = (suite.value==="normiebench" || isEval()) &&
      catalog && !Object.hasOwn(catalog.model_files,option.value);
    const reason = unavailable ?
      catalog.unavailable_models?.[option.value] || "Unavailable for this suite" : "";
    option.dataset.baseLabel ??= option.text;
    option.disabled = Boolean(unavailable);
    option.title = reason;
    option.text = reason ? option.dataset.baseLabel + " · " + reason : option.dataset.baseLabel;
  }
  if (model.selectedOptions[0]?.disabled) model.value=Array.from(model.options).find(item=>!item.disabled)?.value || "";
}
let aiModels, aiPending, aiCurrentModel = "", aiInfo;
let aiActive = false;
const aiFields = {
  concurrency:["Concurrent requests",1,1],
  warmup:["Warmup requests",0,0],
  max_tokens:["Maximum output tokens","",1]
};
function requestControls(active) {
  const advanced=by("advanced");
  let group=by("request-controls");
  if (!group) {
    group=document.createElement("div"); group.id="request-controls"; group.className="grid";
    advanced.after(group);
    for (const [key,[name,defaultValue,min]] of Object.entries(aiFields)) {
      const field=document.createElement("div"), header=document.createElement("div");
      field.className="settingField"; header.className="settingLabel";
      const label=document.createElement("label"), input=document.createElement("input");
      input.type="number"; input.step="1"; input.min=min; input.value=defaultValue;
      input.id="aiperf-"+key; label.htmlFor=input.id; label.textContent=name;
      const choices=document.createElement("datalist"); choices.id=input.id+"-choices";
      const presets={concurrency:[1,2,4,8,16],warmup:[0,1,2,3,5],max_tokens:[32,64,128,256,512]};
      for (const value of presets[key]) choices.append(new Option(String(value),String(value)));
      input.setAttribute("list",choices.id);
      const help=document.createElement("span"); help.textContent="ⓘ"; help.tabIndex=0;
      help.title="AIPerf uses this setting for streaming requests. Its default is "+(defaultValue===""?"model-defined":defaultValue)+". Other test suites use their own workload settings.";
      header.append(label,help); field.append(header,input,choices); group.append(field);
    }
  }
  if (!by("aiperf-streaming")) {
    const label=document.createElement("label"), input=document.createElement("input");
    input.type="checkbox"; input.id="aiperf-streaming"; label.append(input," Stream responses");
    const quick=document.createElement("button"); quick.type="button"; quick.id="aiperf-short";
    quick.textContent="Use 1 request and 10 seconds";
    quick.onclick=()=>{by("measurementRequests").value="1"; by("duration").value="10"; configureDuration("aiperf");updateRuntime();};
    for (const [key,title,options,help] of [
      ["workload","Input workload",[["synthetic","AIPerf generated inputs"],["fixed","HAL fixed prompt"]],"Generated inputs reproduce the upstream workload. The fixed prompt reuses HAL’s short question and server token counts."],
      ["tokenizer","Tokenizer",[["granite4","ibm-granite/granite-4.0-micro"],["auto","HAL model mapping"]],"The upstream example specifies IBM’s Granite tokenizer. HAL model mapping selects the locally configured tokenizer for the chosen model."]]) {
      const field=document.createElement("label"),select=document.createElement("select"),hint=document.createElement("span");
      hint.textContent=" ⓘ"; hint.title=help; hint.tabIndex=0; select.id="aiperf-"+key;
      for (const [value,text] of options) select.add(new Option(text,value));
      field.append(title,hint,select); group.append(field);
    }
    group.append(label,quick); by("aiperf-max_tokens").placeholder="Model default";
  }
  for (const key of ["workload","tokenizer","short"]) by("aiperf-"+key).disabled=!active;
  by("aiperf-streaming").disabled=!active;
  for (const key of Object.keys(aiFields)) {
    by("aiperf-"+key).disabled=!active;
    if (!active) by("aiperf-"+key).parentElement.querySelector("button")?.remove();
  }
  if (!active) return;
  const saved=catalog?.model_defaults?.[JSON.stringify(["aiperf",model.value,"ollama"])];
  for (const [key,[,defaultValue,min]] of Object.entries(aiFields)) {
    const input=by("aiperf-"+key), label=input.parentElement;
    label.querySelector("button")?.remove();
    const value=saved?.tuning?.[key];
    if (!Number.isSafeInteger(value) || value<min || value===defaultValue) continue;
    const button=document.createElement("button"); button.type="button";
    button.textContent="Use "+value+" · saved AIPerf / Ollama";
    button.onclick=()=>{input.value=value;}; label.append(button);
  }
}
function showAiSettings() {
  let note = by("aiperf-settings");
  if (!note) {
    note = document.createElement("p"); note.id = "aiperf-settings";
    by("createButton").parentElement.before(note);
  }
  note.hidden = false;
  const name = model.value;
  const supported = !aiInfo?.capabilities?.length || aiInfo.capabilities.includes("completion");
  const references = Object.entries(catalog?.model_defaults || {}).flatMap(([key,preset])=>{
    const [source, savedModel, engine] = JSON.parse(key);
    if (savedModel !== name) return [];
    const values = preset.flags?.join(" ") || Object.entries(preset.tuning || {}).map(([k,v])=>k+"="+v).join(", ");
    return values ? [source+" / "+engine+": "+values] : [];
  });
  note.textContent = ""+
    (!supported ? "This model does not support chat completions. " : "")+

    (references.length ? "Saved settings from other benchmarks (reference only): "+references.join("; ")+". " : "")+
    (gpu.value==="server" ? "Ollama selects the GPU and engine settings." : "AIPerf measures the dedicated runner on the selected GPU.");
  by("createButton").disabled = !state?.editable || !name || !supported || !aiInfo;
}
function updateRuntime() {
  const field=by("queue-runtime"), custom=by("queue-runtime-seconds");
  if (!field) return;
  const selected=by("duration").value;
  const seconds=selected==="custom" ? Number(by("minutes").value)*Number(by("aiperf-units")?.value || 1) : Number(selected);
  field.options[0].text="Automatic · "+durationClock(1040+(Number.isFinite(seconds)?seconds:0));
  custom.hidden=field.value!=="custom" || field.disabled;
  custom.disabled=custom.hidden;
  custom.required=!custom.hidden;
}
function sharedChoices() {
  const normie = suite.value==="normiebench";
  const evalRun=isEval();
  const standardSuite = standard.get(suite.value);
  const aiperf = suite.value === "aiperf";
  let count=by("measurementRequests");
  if (!count) {
    const field=document.createElement("label");
    field.textContent="Number of requests";
    field.title="Maximum measured requests. Warmup requests are counted separately. Leave blank for a time-only AIPerf run.";
    count=document.createElement("input"); count.id="measurementRequests"; count.type="number";
    count.min="1"; count.step="1"; count.placeholder="Automatic"; field.append(count);
    by("duration").closest(".settingField, label").before(field);
  }
  let runtime=by("queue-runtime");
  if (!runtime) {
    const field=document.createElement("label");
    const hint=document.createElement("span"); hint.textContent=" ⓘ"; hint.tabIndex=0;
    hint.title="Limits total runtime after the queue starts this AIPerf job. Disable it to let the benchmark finish or use Terminate to stop it yourself.";
    runtime=document.createElement("select"); runtime.id="queue-runtime";
    for (const [name,value] of [["Automatic","auto"],["Custom · seconds","custom"],["Disabled","off"]]) runtime.add(new Option(name,value));
    const custom=document.createElement("input"); custom.id="queue-runtime-seconds"; custom.type="number";
    custom.setAttribute("aria-label","Custom queue runtime in seconds"); custom.min="1"; custom.step="1"; custom.value="1040";
    const title=document.createElement("span"); title.append("Queue runtime limit",hint);
    field.append(title,runtime,custom); count.closest("label").after(field);
    runtime.onchange=updateRuntime;
    for (const id of ["duration","minutes"]) by(id).addEventListener("input",updateRuntime);
    form.addEventListener("change",updateRuntime);
  }
  runtime.disabled=!aiperf; updateRuntime();
  count.disabled=!aiperf;
  const special = normie || !!standardSuite || aiperf;
  by("normie-status").hidden = !special;
  by("normie-default-controls").hidden = special && !normie && !evalRun;
  extra.hidden = !special;
  by("normie-fields").hidden = !normie && !evalRun;
  by("normie-eval-grid").hidden = !evalRun;
  by("normie-flag-row").hidden = !normie;
  by("normie-standard").hidden = !standardSuite;
  for (const id of hiddenFields) {
    const control = by(id);
    const label = control.closest("label");
    if (label) label.hidden = special;
    if (special) control.disabled = true;
    else if (id !== "minutes") control.disabled = false;
  }
  const advanced=by("advanced").closest("details");
  if (advanced) advanced.hidden=false;
  by("advanced").hidden=special && !aiperf;
  requestControls(aiperf);
  if (aiperf) {
    if (!aiActive && !aiReplay) {
      for (const [key,[,value]] of Object.entries(aiFields)) by("aiperf-"+key).value=value;
      runtime.value="auto";
      by("aiperf-streaming").checked=true; count.value="10";
      by("aiperf-workload").value="synthetic"; by("aiperf-tokenizer").value="granite4";
      by("cooldown").value="0";
    }
    if (!gpu.querySelector('option[value="server"]')) gpu.add(new Option("Ollama auto","server"));
    if (!backend.querySelector('option[value="ollama"]')) backend.add(new Option("Ollama endpoint","ollama"));
    if (aiReplay && aiModels) gpu.value=aiReplay.gpu || "server";
    if (!aiActive && !aiReplay) gpu.value="server";
    const auto=gpu.value==="server";
    if (auto) backend.value="ollama";
    else if (aiReplay?.backend) backend.value=aiReplay.backend;
    for (const option of gpu.options) option.disabled=!["b65","b65-1","compare","server"].includes(option.value);
    if (!gpu.value || gpu.selectedOptions[0].disabled) gpu.value="b65";
    for (const option of backend.options) option.disabled=auto ? option.value!=="ollama" : !["vulkan","sycl"].includes(option.value);
    if (!backend.value || backend.selectedOptions[0].disabled) backend.value="vulkan";
    gpu.disabled=false; backend.disabled=false; suite.disabled=false;
    by("parallel").closest("label").hidden=false;
    by("parallel").disabled=fanOverride.checked;
    by("cooldown").disabled=false;
    const old=readTuning();
    const signature=backend.value;
    if (!aiActive || by("advanced").dataset.aiEngine!==signature) {
      by("advanced").replaceChildren();
      for (const [key,values] of Object.entries(state?.options||{})) {
        if (key==="radeon_compute" || (backend.value!=="sycl" && ["microbatch","sycl_xmx","sycl_graph"].includes(key))) continue;
        const field=document.createElement("div"),header=document.createElement("div"),label=document.createElement("label");
        field.className="settingField"; header.className="settingLabel";
        const select=document.createElement("select"); select.name=key; select.id="tuning-"+key;
        label.htmlFor=select.id; label.textContent=labels[key]||key;
        const defaults={context:8192,threads:8,batch:512,flash:"auto",kv:"f16",microbatch:512};
        select.add(new Option(key in defaults ? defaults[key]+" (default)" : "Runner default",""));
        for (const value of values) select.add(new Option(String(value),JSON.stringify(value)));
        setTuning(select,old[key]); header.append(label); appendHelp(header,key);
        field.append(header,select); by("advanced").append(field);
      }
      by("advanced").dataset.aiEngine=signature;
    }
    for (const select of by("advanced").querySelectorAll("select")) select.disabled=auto;
    by("parallel").disabled=auto || fanOverride.checked;
    by("cooldown").disabled=auto;
    fanOverride.disabled=auto;
    if (auto) fanOverride.checked=false;
    by("optimize-model").disabled=auto || !state?.editable;
    aiActive = true;
    if (!aiModels && !aiPending) {
      aiPending = api({op:"aiperf-models"}).then(data=>{
        aiModels=data.models; if (suite.value==="aiperf") sharedChoices();
      }).catch(error=>message(error.message,true)).finally(()=>{aiPending=null;});
    }
    if (aiModels && JSON.stringify(Array.from(model.options,o=>o.value))!==JSON.stringify(["",...aiModels])) {
      const previous=aiReplay?.model || "granite4:350m";
      model.replaceChildren(new Option(aiModels.includes("granite4:350m") ? "Select a model" : "Install granite4:350m or select a model",""),...aiModels.map(name=>new Option(name,name)));
      if (aiModels.includes(previous)) model.value=previous;
    }
    extra.hidden=true;
    by("duration").closest(".settingField, label").hidden=false;
    by("duration").disabled=false;
    configureDuration("aiperf");
    by("placement").disabled=false;
    by("schedule").disabled=by("placement").value==="now";
    by("cooldown").closest(".settingField, label").hidden=false;
    if (model.value !== aiCurrentModel) {
      aiCurrentModel=model.value; aiInfo=null;
      const requested=model.value;
      if (requested) api({op:"aiperf-capabilities", model:requested}).then(data=>{
        if (requested===aiCurrentModel && suite.value==="aiperf") {aiInfo=data;showAiSettings();}
      }).catch(error=>{if(requested===aiCurrentModel) message(error.message,true);});
    }
    requestControls(true);
    if (aiReplay && aiModels) {
      if (aiModels.includes(aiReplay.model)) model.value=aiReplay.model;
      const seconds=aiReplay.measurement_seconds || 0;
      runtime.value=aiReplay.queue_runtime_seconds===undefined ? "auto" : aiReplay.queue_runtime_seconds===0 ? "off" : "custom";
      if (runtime.value==="custom") by("queue-runtime-seconds").value=aiReplay.queue_runtime_seconds;
      by("aiperf-workload").value=aiReplay.settings?.workload ?? "fixed";
      by("aiperf-tokenizer").value=aiReplay.settings?.tokenizer ?? "auto";
      const legacy=aiReplay.settings?.streaming===undefined;
      by("aiperf-streaming").checked=aiReplay.settings?.streaming ?? true;
      count.value=aiReplay.settings?.request_count ?? (legacy && !seconds ? 3 : "");
      const duration=by("duration");
      duration.value=Array.from(duration.options,o=>o.value).includes(String(seconds)) ? String(seconds) : "custom";
      configureDuration("aiperf");
      if (duration.value==="custom") { by("minutes").value=seconds; by("aiperf-units").value="1"; }
      for (const [key,[,defaultValue]] of Object.entries(aiFields)) by("aiperf-"+key).value=aiReplay.settings?.[key] ?? (legacy && key==="max_tokens" ? 64 : legacy && key==="warmup" ? 1 : defaultValue);
      for (const field of by("advanced").querySelectorAll("select")) setTuning(field,aiReplay.tuning?.[field.name]);
      by("parallel").checked=!!aiReplay.parallel;
      fanOverride.checked=!!aiReplay.fan_percent;
      if (fanOverride.checked) fanPercent.value=String(aiReplay.fan_percent);
      aiReplay=null;
    }
    updateRuntime();
    showAiSettings();
    by("createButton").textContent = "Queue AIPerf test";
    return;
  }
  if (aiActive) {
    gpu.querySelector('option[value="server"]')?.remove();
    backend.querySelector('option[value="ollama"]')?.remove();
    fanOverride.disabled=false;
    aiActive=false; aiModels=null; aiCurrentModel=""; aiInfo=null;
    if (by("aiperf-settings")) by("aiperf-settings").hidden=true;
    const previous=model.value;
    model.replaceChildren(...(state?.models||[]).filter(item=>item.benchmark).map(item=>new Option(modelOptionLabel(item),item.name)));
    if (Array.from(model.options,o=>o.value).includes(previous)) model.value=previous;
  }
  for (const id of ["placement","schedule","cooldown"]) by(id).closest(".settingField, label").hidden = false;
  if (!special) {
    for (const option of Array.from(model.options)) if (option.dataset.normieOnly) option.remove();
    for (const option of Array.from(gpu.options)) if (option.dataset.normieOnly) option.remove();
    for (const option of gpu.options) option.disabled=false;
    for (const option of backend.options) option.disabled=option.value==="cpu";
    for (const row of model.options) {
      row.disabled=false;
      row.title="";
      if (row.dataset.baseLabel) row.text=row.dataset.baseLabel;
    }
    if (backend.value==="cpu") backend.value="vulkan";
    by("createButton").textContent="Queue test";
    originalConfigure();
    for (const field of by("advanced").querySelectorAll("select:not([multiple])")) {
      if (field.options[0].value === "") {
        const stored = savedDefaults()?.tuning?.[field.name];
        if (stored !== undefined) field.options[0].text = stored+" (default)";
      }
    }
    showDefaultControls();
    return;
  }
  gpu.disabled=false;backend.disabled=false;suite.disabled=false;
  by("placement").disabled=false;
  by("schedule").disabled=by("placement").value==="now";
  by("cooldown").disabled=gpu.value==="cpu";
  const discovered = new Map((catalog?.gpus ?? []).map(device=>[device.id,device]));
  for (const device of discovered.values()) {
    const value=gpuOption(device.id);
    if((normie||evalRun) && !Array.from(gpu.options).some(option=>option.value===value) &&
       (evalRun ? device.engine_ids?.sycl : Object.keys(device.engine_ids||{}).length)) {
      const option=new Option(device.display_name||device.model,value);
      option.dataset.normieOnly="true";
      gpu.add(option);
    }
  }
  const listed = Array.from(gpu.options);
  for (const option of listed) {
    const address=gpuAddress(option.value);
    const device=discovered.get(address);
    if (address) {
      option.disabled=!device || (evalRun ? !device.engine_ids?.sycl : !Object.keys(device.engine_ids||{}).length);
      if (device) option.text=[device.display_name||device.model,device.id].join(" · ");
    } else if (option.value==="cpu") option.disabled=!normie&&!evalRun;
    else option.disabled=(evalRun&&option.value==="both")||
      Object.values(pci).some(address=>evalRun ? !discovered.get(address)?.engine_ids?.sycl :
        !Object.keys(discovered.get(address)?.engine_ids||{}).length);
  }
  if (!gpu.value || gpu.selectedOptions[0]?.disabled) gpu.value=listed.find(option=>!option.disabled)?.value||"";
  for (const option of backend.options) {
    const addresses = gpu.value==="both"||gpu.value==="compare" ? Object.values(pci) : [gpuAddress(gpu.value)];
    option.disabled=option.value==="littlebit" || (evalRun&&option.value==="vulkan") || (gpu.value==="cpu" ? option.value!=="cpu" :
      !((catalog?.backends ?? ["sycl"]).includes(option.value) && addresses.every(address =>
        !!discovered.get(address)?.engine_ids?.[option.value])));
  }
  if (!backend.value || backend.selectedOptions[0]?.disabled) {
    backend.value=Array.from(backend.options).find(option=>!option.disabled)?.value||"";
  }
  const buildOptions = catalog?.engine_builds?.[backend.value] || [];
  const build = by("normie-engine-build");
  if ([...build.options].map(option=>option.value).join("|") !== buildOptions.map(item=>item.id).join("|")) {
    const previous = build.value;
    build.replaceChildren(...buildOptions.map(item=>new Option(
      item.label+(item.id==="default"?" · default":""),item.id)));
    build.value = buildOptions.some(item=>item.id===previous) ? previous : "default";
  }
  by("normie-engine-build-row").hidden=!normie||buildOptions.length<2;
  showTuningChoices(evalRun);
  for (const [key, hidden] of [["gpu_layers",!normie||backend.value==="cpu"],["load_mode",!normie]]) {
    const field = by("normie-knob-"+key);
    field.closest("label").hidden = hidden;
    field.disabled = hidden;
    if (hidden) field.value = "";
  }
  by("normie-split-row").hidden=gpu.value!=="both";
  by("normie-split").disabled=gpu.value!=="both";
  by("normie-mode").disabled=gpu.value!=="both";
  for (const key of ["sycl_graph","sycl_xmx"]) {
    const input=by("normie-knob-"+key);
    input.disabled=!normie||backend.value!=="sycl";
    if(input.disabled) input.value="";
    input.closest("label").hidden=input.disabled;
  }
  refreshModels();
  showDefaultControls();
  if (normie || evalRun) updateQueueButton();
  else by("createButton").textContent = "View suite details";
  if (standardSuite) {
    by("normie-standard").textContent=standardSuite[1]+" · "+standardSuite[2]+
      (evalRun?". Generated code is evaluated in an isolated local worker.":
        ". HAL’s archived results are available below. Interactive execution requires a verified local evaluator.");
    if (!evalRun) by("createButton").disabled=false;
  }
}
configure=sharedChoices;
for (const id of ["model","gpu","backend","suite","placement","normie-engine-build"]) by(id).onchange=()=>{
  if (["model","backend","suite"].includes(id)) clearTuningOverrides();
  clearPlan();
  sharedChoices();
};
form.addEventListener("input",clearPlan);

function clearTuningOverrides() {
  for (const key of new Set([...knobs,...evalKnobs])) by("normie-knob-"+key).value = "";
  by("normie-flags").value = "";
  for (const field of by("advanced").querySelectorAll("select")) setTuning(field,undefined);
}

async function changeDefaults(operation) {
  try {
    const choice = suite.value==="normiebench" || isEval() ? selection() : {
      model:model.value, backend:backend.value, gpu:gpu.value, tuning:readTuning(),
    };
    const result = await request({...choice, suite:suite.value, op:"normiebench-"+operation+"-defaults"});
    catalog.model_defaults = result.model_defaults;
    showDefaultsTable();
    clearTuningOverrides();
    clearPlan();
    sharedChoices();
    by("normie-model-default-note").textContent = operation==="save" ?
      "Saved this model's defaults on HAL." : "Reset this model to suite defaults.";
  } catch (error) { by("normie-model-default-note").textContent = error.message; }
}

by("normie-save-defaults").onclick = () => changeDefaults("save");
by("normie-reset-defaults").onclick = () => changeDefaults("reset");

const optimizationPanel = by("optimization-panel");
const optimizationDetail = by("optimization-detail");
const optimizationStatus = by("optimization-status");
const optimizationQueue = by("optimization-queue");
const optimizationSave = by("optimization-save");
const optimizationStorage = "benchmark-control-optimization";
let optimizationPreview;
let activeSweep = sessionStorage.getItem(optimizationStorage);
let pollingSweep = false;

async function refreshOptimization() {
  if (!activeSweep || pollingSweep) return;
  pollingSweep = true;
  try {
    const {optimization: run} = await request({op:"normiebench-optimize-status", sweep_id:activeSweep});
    optimizationPanel.hidden = false;
    const stable = Object.entries(run.winners).map(([name, row]) =>
      `${name.toUpperCase()}: ${row.score.toFixed(2)} · ${row.request.flags.join(" ")}` +
      (row.request.split_mode ? ` · split mode ${row.request.split_mode}` : "") +
      (row.request.split ? ` · split weights ${row.request.split}` : ""));
    const failed = run.trials.filter(row => row.error).length;
    optimizationStatus.textContent = `${run.model} · ${run.status} · ${run.trials.length} trials` +
      (failed ? ` · ${failed} could not run` : "");
    optimizationDetail.textContent = [...stable, run.error].filter(Boolean).join("\n");
    optimizationSave.hidden = run.status !== "complete" || !stable.length;
    optimizationSave.disabled = model.value !== run.model;
  } catch (error) {
    optimizationStatus.textContent = error.message;
  } finally { pollingSweep = false; }
}

by("optimize-model").onclick = async () => {
  optimizationPanel.hidden = false;
  optimizationQueue.hidden = true;
  optimizationSave.hidden = true;
  optimizationDetail.textContent = "";
  optimizationStatus.textContent = "Preparing the sweep for the selected model…";
  optimizationPreview = null;
  activeSweep = null;
  try {
    const selected = model.value;
    const preview = await request({op:"normiebench-optimize-preview", model:selected});
    if (selected !== model.value) throw Error("The model selection changed. Prepare the sweep again.");
    optimizationPreview = preview;
    const {plan, count} = preview;
    optimizationStatus.textContent = `${plan.model} · ${plan.gpu_names.join(" and ")} · Vulkan and SYCL`;
    optimizationDetail.textContent = [
      `${count} initial configurations, followed by tuning around the fastest stable result on each backend.`,
      ...Object.entries(plan.matrix).map(([name, values]) => `${name}: ${values.map(value =>
        Array.isArray(value) ? value.join("/") : value).join(", ")}`),
      `Follow-up factors: ${plan.followup.join(", ")}. Each trial uses the local NormieBench workload.`,
    ].join("\n");
    optimizationQueue.hidden = false;
  } catch (error) { optimizationStatus.textContent = error.message; }
};

optimizationQueue.onclick = async () => {
  if (!optimizationPreview || optimizationPreview.plan.model !== model.value) {
    optimizationStatus.textContent = "Review the sweep for the selected model first.";
    return;
  }
  optimizationQueue.disabled = true;
  try {
    const {fingerprint, sweep_id} = optimizationPreview;
    await request({op:"normiebench-optimize-run", model:model.value, fingerprint, sweep_id});
    activeSweep = sweep_id;
    sessionStorage.setItem(optimizationStorage, activeSweep);
    optimizationPreview = null;
    optimizationQueue.hidden = true;
    await refreshOptimization();
    refresh();
  } catch (error) { optimizationStatus.textContent = error.message; }
  finally { optimizationQueue.disabled = false; }
};

optimizationSave.onclick = async () => {
  optimizationSave.disabled = true;
  try {
    const response = await request({op:"normiebench-optimize-save", model:model.value, sweep_id:activeSweep});
    catalog.model_defaults = response.model_defaults;
    showDefaultsTable();
    clearTuningOverrides();
    sharedChoices();
    by("normie-model-default-note").textContent = "Saved the fastest stable settings for the selected model.";
  } catch (error) { optimizationStatus.textContent = error.message; }
  finally { optimizationSave.disabled = false; }
};

refreshOptimization();
setInterval(refreshOptimization, 7000);

form.onsubmit = async event => {
  if (suite.value === "aiperf") {
    event.preventDefault();
    const placement=by("placement").value;
    const custom=by("duration").value==="custom";
    const seconds=custom ? Math.round(Number(by("minutes").value)*Number(by("aiperf-units").value)) : Number(by("duration").value);
    if (!Number.isSafeInteger(seconds) || seconds < (custom ? 1 : 0)) return message("Enter at least one second.",true);
    const settings=Object.fromEntries(Object.entries(aiFields).map(([key])=>[key,Number(by("aiperf-"+key).value)]));
    settings.workload=by("aiperf-workload").value;
    settings.tokenizer=by("aiperf-tokenizer").value;
    settings.streaming=by("aiperf-streaming").checked;
    if (!by("aiperf-max_tokens").value) delete settings.max_tokens;
    const count=by("measurementRequests");
    if (count.value!=="") {
      if (!Number.isSafeInteger(count.valueAsNumber) || count.valueAsNumber<1) return message("Enter a positive whole number of requests.",true);
      settings.request_count=count.valueAsNumber;
    }
    const runtime=by("queue-runtime").value;
    const limit=runtime==="off"?0:runtime==="custom"?by("queue-runtime-seconds").valueAsNumber:seconds+1040;
    if (!Number.isSafeInteger(limit) || limit<0 || (runtime==="custom" && limit<1)) return message("Enter a positive queue runtime in seconds.",true);
    return mutate({op:"create",suite:"aiperf",queue_runtime_seconds:limit,model:model.value,placement,seconds,settings,gpu:gpu.value,backend:backend.value,tuning:readTuning(),
      parallel:!by("parallel").disabled && by("parallel").checked,cooldown:Number(by("cooldown").value)>0,
      cooldown_seconds:60*Number(by("cooldown").value),
      not_before:placement==="now"?null:scheduled(by("schedule").value)});
  }
  if (suite.value!=="normiebench" && !standard.has(suite.value)) {
    applyLegacyDefaults();
    return originalSubmit(event);
  }
  event.preventDefault();
  if (standard.has(suite.value)&&!isEval()) {
    location.assign("http://192.0.2.10/standardized-benchmarks");
    return;
  }
  if (busy) return;
  const revision = previewRevision;
  busy = true;
  updateQueueButton();
  try {
    if (requestFingerprint && previewModel) {
      const response = await request({...previewModel,op:previewKind+"-run",fingerprint:requestFingerprint});
      clearPlan();
      describe(response.message);
      refresh();
      return;
    }
    const data=selection();
    previewKind=isEval()?"normiebench-standard":"normiebench";
    const preview=await request({...data,op:previewKind+"-preview"});
    if (revision !== previewRevision) return;
    requestFingerprint=preview.fingerprint;
    previewModel=data;
    const plan = preview.plans || preview.plan;
    by("normie-plan").textContent=JSON.stringify(fanOverride.checked ?
      {fan_target_percent:data.fan_percent,workload:plan} : plan,null,2);
    by("normie-plan").hidden=false;
    describe("Review the workload below, then choose Queue reviewed benchmark.");
  } catch(error) { describe(error.message); }
  finally {
    busy = false;
    if (suite.value==="normiebench" || isEval()) updateQueueButton();
  }
};
function showImport(applied, ignored) {
  const notes=by("normie-import-notes");
  notes.hidden=false;
  notes.textContent=[
    applied.length ? "Filled: "+applied.join(", ") : "No compatible fields were found.",
    ignored.length ? "Skipped: "+ignored.slice(0,30).join(", ")+(ignored.length>30?" and more":"") : "",
    "Review the form before starting a run."
  ].filter(Boolean).join("\n");
}
function genericImport(data) {
  const {recognized,ignored}=benchmarkJsonSettings(data);
  const applied=[];
  function apply(field,fn) {
    if (!recognized.has(field)) return;
    const record=recognized.get(field);
    if (fn(record.value)) applied.push(field);
    else ignored.push(record.path+" (unavailable or invalid here)");
  }
  function choose(control,value) {
    if(typeof value!=="string") return false;
    const name=value.trim().toLowerCase();
    const option=Array.from(control.options).find(item=>!item.disabled&&(item.value.toLowerCase()===name||
      item.text.toLowerCase()===name));
    if(!option)return false;
    control.value=option.value;
    return true;
  }
  apply("suite",value=>{
    if(typeof value!=="string") return false;
    const name=value.toLowerCase();
    const mapped=name.includes("normiebench")?"normiebench":known.find(([id,label])=>
      name===id||name===label.toLowerCase()||name.startsWith(label.toLowerCase().split(" v")[0]))?.[0];
    return choose(suite,mapped||value);
  });
  sharedChoices();
  apply("model",value=>choose(model,value));
  apply("gpus",value=>{
    const entries=Array.isArray(value)?value:[value];
    if(!entries.length)return choose(gpu,"cpu");
    if(entries.length>2||!entries.every(item=>typeof item==="string"))return false;
    const addresses=entries.map(item=>{
      const exact=(catalog?.gpus||[]).find(row=>row.id===item||
        row.display_name?.toLowerCase()===item.toLowerCase()||
        Object.values(row.engine_ids||{}).includes(item));
      return exact?.id;
    });
    if(entries.length===2) {
      return addresses.every(address=>Object.values(pci).includes(address)) &&
        new Set(addresses).size===2 && choose(gpu,isEval()?"compare":"both");
    }
    return addresses[0]?choose(gpu,gpuOption(addresses[0])):choose(gpu,entries[0]);
  });
  sharedChoices();
  apply("backend",value=>choose(backend,value));
  sharedChoices();
  const isNormie=suite.value==="normiebench";
  const coding=isEval();
  function tuning(key,value) {
    const target=by("normie-knob-"+key);
    if(!isNormie&&!coding) {
      const legacy=by("tuning-"+key);
      return legacy ? choose(legacy,JSON.stringify(value)) : false;
    }
    if(!(coding ? evalKnobs : knobs).includes(key)) return false;
    if(!target || target.disabled || !["string","number","boolean"].includes(typeof value))return false;
    const normalized=typeof value==="boolean"?(value?"on":"off"):String(value);
    if(!Object.hasOwn(numericChoices,key)) return choose(target,normalized);
    const imported = numericValue(key, normalized, coding);
    if(imported === null) return false;
    const text = String(imported);
    if(!Array.from(target.options).some(option=>option.value===text)) target.add(new Option(text+" (imported)",text));
    target.value=text;
    return true;
  }
  for(const key of [...knobs,"context","temperature","seed","max_tokens"]) apply(key,value=>tuning(key,value));
  apply("split_mode",value=>isNormie&&gpu.value==="both"&&choose(by("normie-mode"),value));
  apply("split",value=>{
    if(!isNormie||gpu.value!=="both")return false;
    const weights=Array.isArray(value)?value.join("/"):value;
    if(typeof weights!=="string"||!/^\d{1,3}\/\d{1,3}$/.test(weights))return false;
    by("normie-split").value=weights;return true;
  });
  apply("flags",value=>{
    if(!isNormie||!Array.isArray(value)||value.length>12||
      !value.every(item=>typeof item==="string"&&/^(?:-(?:t|b|ub|ctk|ctv|fa|ngl|lm)|GGML_SYCL_ENABLE_(?:GRAPH|XMX))=[A-Za-z0-9_.-]+$/.test(item)))return false;
    by("normie-flags").value=value.join("\n");return true;
  });
  apply("duration",value=>{
    if(isNormie||standard.has(suite.value)||!Number.isFinite(value)||value<1)return false;
    if(choose(by("duration"),String(value)))return true;
    if(!choose(by("duration"),"custom"))return false;
    by("minutes").value=String(value/60);
    by("duration").dispatchEvent(new Event("change"));return true;
  });
  clearPlan();
  showImport(applied,ignored);
}
by("normie-json").onchange=async()=>{
  try {
    const file=by("normie-json").files[0];
    if (!file || file.size>500000) throw new Error("Choose a benchmark JSON file under 500 KB");
    const data=JSON.parse(await file.text());
    const plan=data.plan||data;
    if (plan?.suite!=="NormieBench" || !Array.isArray(plan.requested_devices) || !Array.isArray(plan.model_files)) {
      genericImport(data);
      return;
    }
    suite.value="normiebench";
    const weight=plan.model_files[0]?.filename;
    const modelMatch=Object.entries(catalog?.model_files||{}).find(([,name])=>name===weight);
    if (modelMatch && Array.from(model.options).some(option=>option.value===modelMatch[0])) model.value=modelMatch[0];
    const devices=plan.requested_devices;
    const ids=devices.map(device=>(catalog?.gpus||[]).find(item=>Object.values(item.engine_ids||{}).includes(device)||item.engine_id===device)?.id);
    if(devices.length && ids.some(id=>!id)) throw new Error("A GPU in that report is unavailable on HAL");
    gpu.value=devices.length===2?"both":devices.length===0?"cpu":gpuOption(ids[0]);
    backend.value=devices[0]?.startsWith("Vulkan")?"vulkan":devices.length?"sycl":"cpu";
    by("normie-split").value=typeof plan.split==="string"?plan.split:"";
    const args=Array.isArray(plan.measured_command)?plan.measured_command:[];
    const splitIndex=args.indexOf("-sm");
    by("normie-mode").value=splitIndex>=0?args[splitIndex+1]:"layer";
    applyTuning({});
    by("normie-flags").value=Array.isArray(plan.custom_flags)?plan.custom_flags.filter(item=>typeof item==="string").slice(0,12).join("\n"):"";
    clearPlan();
    sharedChoices();
    showImport(["suite","GPU","backend","split","tuning flags",...(modelMatch?["model"]:[])],
      modelMatch?["result measurements and recorded commands"]:["model (choose an installed copy)","result measurements and recorded commands"]);
    if(!modelMatch) model.selectedIndex=-1;
  } catch(error) {showImport([], [error.message]);}
  finally {by("normie-json").value="";}
};
request({op:"normiebench-state"}).then(value=>{
  catalog=value;
  showDefaultsTable();
  if(location.hash==="#normiebench") suite.value="normiebench";
  sharedChoices();
}).catch(error=>describe(error.message));
})();
