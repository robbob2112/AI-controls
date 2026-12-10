const by = id => document.getElementById(id);
const model = by("model");
const status = by("status");
let selectedState;
let refreshing = false;
let approvedPlan;
let replayed = false;
const codingFields = {context: "coding-context", max_tokens: "coding-tokens",
  temperature: "coding-temperature", seed: "coding-seed", limit: "coding-limit", request_count: "coding-count", duration: "coding-duration"};

async function request(path, data) {
  const response = await fetch(path, data ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  } : {});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "The local request failed");
  return result;
}

function controls() {
  const ready = !!model.value && !!selectedState;
  for (const id of ["run", "optimize", "optimize-all", "run-manual", "save-manual", "reference"]) by(id).disabled = !ready;
  const coding = by("suite").value !== "normiebench";
  by("optimize").disabled ||= coding;
  by("optimize-all").disabled ||= coding;
  by("run").textContent = coding ? "Run selected suite" : "Run NormieBench";
  by("coding-settings").hidden = !coding;
  by("coding-count").disabled = by("suite").value !== "timed";
  by("coding-duration-field").hidden = by("suite").value !== "timed";
  const reading = selectedState?.engines[by("backend").value]?.gpu === selectedState?.gpu.gpu ? selectedState?.gpu.temperature : null;
  const temperatureReady = Number.isFinite(reading) && reading > 0 && reading < 150;
  by("confirm").disabled = !approvedPlan || !temperatureReady;
  const temperatureNotice = by("temperature-required");
  temperatureNotice.hidden = !selectedState || temperatureReady;
  if (!temperatureNotice.hidden) {
    temperatureNotice.textContent = selectedState.backend === "vulkan"
      ? "A live GPU temperature is required to queue a benchmark. In the launcher, configure the selected GPU's sensor with -LhmSensor on Windows or --temperature-file on Linux."
      : "A live GPU temperature is required to queue a benchmark. Check the selected GPU's driver or configured temperature source.";
  }
  by("save").disabled = selectedState?.current.model !== model.value;
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const state = await request("/api/state");
    state.coding_suites ??= {};
    state.coding_suite_catalog ??= state.coding_suites;
    if (JSON.stringify(state.models) !== JSON.stringify(selectedState?.models)) {
      const selected = model.value;
      model.replaceChildren(new Option("Choose a model", ""), ...state.models.map(item => new Option(item.label, item.id)));
      model.value = state.models.some(item => item.id === selected) ? selected : (state.models[0]?.id || "");
      by("benchmark-models").replaceChildren(...state.models.map(item => {
        const li = document.createElement("li");
        li.textContent = item.label;
        return li;
      }));
    }
    if (JSON.stringify(state.coding_suite_catalog) !== JSON.stringify(selectedState?.coding_suite_catalog)) {
      const selector = by("suite");
      const previous = selector.value;
      const requirements = [];
      selector.replaceChildren(new Option("NormieBench", "normiebench"),
        ...Object.entries(state.coding_suite_catalog).map(([key, suite]) => {
          const label = `${suite.name} ${suite.version}`;
          const option = new Option(suite.unavailable ? `${label} · setup required` : label, key);
          option.disabled = Boolean(suite.unavailable);
          if (suite.unavailable) {
            const item = document.createElement("li");
            item.textContent = `${label} — ${suite.unavailable}`;
            requirements.push(item);
          }
          return option;
        }));
      selector.value = state.coding_suites[previous] ? previous : "normiebench";
      by("suite-setup").hidden = !requirements.length;
      by("suite-requirements").replaceChildren(...requirements);
      if (previous !== selector.value) {
        approvedPlan = null;
        by("preview").hidden = true;
      }
    }
    if (JSON.stringify(Object.keys(state.engines)) !== JSON.stringify(Object.keys(selectedState?.engines || {}))) {
      const backend = by("backend").value || localStorage.getItem("preferredBenchmarkTarget") || state.backend;
      by("backend").replaceChildren(...Object.keys(state.engines).map(name => new Option(
        name === "cuda" ? "CUDA" : "Vulkan", name)));
      by("backend").value = state.engines[backend] ? backend : state.backend;
    }
    selectedState = state;
    if (!manualReady) { loadPreset(); manualReady = true; }
    document.title = `${state.host} · Benchmark Control`;
    const temperature = state.engines[by("backend").value].gpu !== state.gpu.gpu || state.gpu.temperature == null ? "Temperature sensor unavailable" : `${state.gpu.temperature} °C`;
    const build = updateBuilds();
    const gpuName = state.engines[by("backend").value].gpu;
    by("gpu-summary").textContent = [state.host, gpuName, gpuName !== build.device && build.device, temperature]
      .filter(Boolean).join(" · ");
    by("optimize-all").hidden = Object.keys(state.engines).length < 2;
    renderQueue(state);
    if (!state.models.length) status.textContent = "No compatible installed models found.";
    by("results").hidden = !state.result;
    if (state.result) {
      const {scores, sweep, report, coding} = state.result;
      by("result").textContent = coding
        ? `${coding.suite} · ${coding.scored ? `${coding.passed} of ${coding.scored} passed · ${coding.pass_at_1.toFixed(2)}%` : "No graded cases"}${coding.subset ? " (subset)" : ""}\nReport: ${report}`
        : [
        `Score ${scores.score.toLocaleString()} · ${scores.basket_seconds} s`,
        `Flags: ${sweep.flags.join(" ") || "NormieBench defaults"}`,
        `Peak GPU temperature: ${sweep.thermal.peak_c} °C · Cooldowns: ${sweep.thermal.cooldowns}`,
        `Report: ${report}`,
      ].join("\n");
      by("result-link").href = `/reports/${encodeURIComponent(report)}`;
      by("save").hidden = !state.result.optimized;
    }
    controls();
    if (!replayed) {
      replayed = true;
      const report = new URLSearchParams(location.search).get("report");
      if (report) await reviewReplay(report);
    }
  } catch (error) { status.textContent = error.message; }
  finally { refreshing = false; }
}

async function queueAction(id, action) {
  try { await request("/api/queue", {id, action}); await refresh(); }
  catch (error) { status.textContent = error.message; }
}

function testDescription(job, state) {
  const suite = state.coding_suites[job.suite];
  const suiteName = suite ? [suite.name, suite.version].filter(Boolean).join(" ")
    : job.suite === "normiebench" ? "NormieBench" : job.suite;
  const engine = state.engines[job.backend];
  return [job.label || state.models.find(item => item.id === job.model)?.label, suiteName,
    job.optimize ? "Optimization sweep" : "", job.gpu_name || engine?.gpu, job.backend?.toUpperCase(), job.engine_label]
    .filter(Boolean).join(" · ");
}

function testSettings(job, state) {
  const settings = [];
  const coding = job.coding_settings;
  if (coding) {
    const total = state.coding_suites[job.suite]?.tasks;
    const limit = total ? Math.min(coding.limit || total, total) : coding.limit;
    settings.push(limit ? `${limit} ${limit === 1 ? "case" : "cases"}` : "Full suite", `${coding.context} context`,
      `${coding.max_tokens} max tokens`, `temperature ${coding.temperature}`, `seed ${coding.seed}`);
    if (job.suite === "timed") settings.push(`${coding.duration} s trial`);
  }
  if (job.flags?.length) settings.push(job.flags.join(" "));
  else if (job.suite === "normiebench" && !job.optimize) settings.push("Reference settings");
  if (job.cooldown) settings.push(`up to ${job.cooldown} min cooldown`);
  return settings.join(" · ");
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
let observedProgress;
function renderQueue(state) {
  const {current, pending} = state;
  const running = current.status === "running";
  const activeDescription = running ? testDescription(current, state) : "";
  const activeSettings = running ? testSettings(current, state) : "";
  by("run-test").replaceChildren();
  if (running) by("run-test").append(parameterButton(activeDescription, current));
  by("run-test").hidden = !activeDescription;
  by("run-settings").textContent = activeSettings;
  by("run-settings").hidden = !activeSettings;
  const runState=by("run-state");
  runState.textContent=current.message || "No tests running.";
  if (running) {
    const timed=/Timed workload · (\d+) of (\d+)s · request (\d+)/.exec(current.message || "");
    const cases=/Generating answer (\d+) of (\d+)/.exec(current.message || "");
    if (observedProgress?.id!==current.id || observedProgress?.started!==current.started || observedProgress?.message!==current.message)
      observedProgress={id:current.id, started:current.started, message:current.message, at:Date.now()/1000};
    const progressAt=current.progress_at || observedProgress.at;
    let eta=null;
    if (timed && progressAt) {
      const used=Number(timed[1]), limit=Number(timed[2]), done=Number(timed[3])-1;
      let remaining=limit-used;
      const count=current.coding_settings?.request_count;
      if (count && done && used) remaining=Math.min(remaining,used/done*(count-done));
      eta=progressAt+remaining;
    } else if (cases && Number(cases[1])>1 && progressAt) {
      eta=current.started+(progressAt-current.started)*Number(cases[2])/(Number(cases[1])-1);
    }
    runState.append(" · Elapsed ",runClock("elapsed",current.started)," · Estimated remaining ",runClock("remaining",eta));
    tickRunClocks();
  }
  by("stop-test").hidden = current.status !== "running";
  by("queue-empty").hidden = !!pending.length;
  by("queue-table").hidden = !pending.length;
  by("queue-rows").replaceChildren(...pending.map((job, index) => {
    const row = document.createElement("tr");
    const test = row.insertCell();
    test.append(parameterButton(testDescription(job, state), job));
    const settings = testSettings(job, state);
    if (settings) {
      const detail = document.createElement("div");
      detail.className = "muted";
      detail.textContent = settings;
      test.append(detail);
    }
    row.insertCell().textContent = job.earliest ? new Date(job.earliest * 1000).toLocaleString() : "Next available";
    const actions = row.insertCell();
    for (const [label, action, disabled] of [["Up", "up", !index], ["Down", "down", index === pending.length - 1],
                                            ["Terminate", "remove", false]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.disabled = disabled;
      button.onclick = () => queueAction(job.id, action);
      actions.append(button, " ");
    }
    return row;
  }));
}

function preview(optimize, chosenSettings, all = false) {
  const earliest = by("earliest").value;
  const backend = by("backend").value;
  const build = updateBuilds();
  const suite = by("suite").value;
  const coding = selectedState.coding_suites[suite];
  const codingSettings = coding ? Object.fromEntries(Object.entries(codingFields).map(([key, id]) => {
    if (!by(id).checkValidity()) by(id).reportValidity();
    return [key, Number(by(id).value)];
  })) : null;
  if (coding && Object.values(codingFields).some(id => !by(id).checkValidity())) return;
  approvedPlan = {model: model.value, optimize, settings: chosenSettings,
    placement: by("placement").value, earliest: earliest ? new Date(earliest).toISOString() : "",
    cooldown: Number(by("cooldown").value), backend: all ? "all" : backend, suite, coding_settings: codingSettings,
    engine_build: all ? "default" : build.id};
  const suiteLabel = coding ? `${coding.name} ${coding.version}` : "NormieBench";
  by("confirm").textContent = optimize ? "Queue optimization sweep" : `Queue ${suiteLabel}`;
  by("queue-feedback").hidden = true;
  const description = [
    `${model.selectedOptions[0].textContent} · ${all ? "Default build for each backend, one at a time"
      : `${build.device} · ${backend.toUpperCase()} · ${build.label}`}`,
    `GPU: ${selectedState.engines[backend].gpu}`,
    ...(coding ? [`${coding.name} ${coding.version}: ${Math.min(codingSettings.limit || coding.tasks, coding.tasks)} of ${coding.tasks} cases.`,
      ...(suite === "timed" ? [`Up to ${codingSettings.request_count} requests within ${codingSettings.duration} seconds once the model is ready.`] : []),
      "Generates answers with the local model and grades them in the offline container."]
      : [...selectedState.workloads.map(row => `${row.name}: ${row.prompt_tokens} prompt tokens / ${row.generated_tokens} generated tokens`),
        optimize ? "Sweep batches 128–2048 and f16/q8_0/q4_0 KV caches. Confirm the three fastest configurations."
          : `${selectedState.repetitions} measured repetitions`]),
    `GPU cooldown: ${approvedPlan.cooldown} minutes maximum. Report stays local.`,
  ];
  if (!optimize) description.push(JSON.stringify(chosenSettings || selectedState.engines[backend].defaults[model.value] || "Reference defaults", null, 2));
  by("plan").textContent = description.join("\n");
  by("preview").hidden = false;
  by("preview").open = true;
  controls();
}

async function start() {
  if (!approvedPlan) return;
  const plan = approvedPlan;
  const suite = selectedState.coding_suites[plan.suite];
  const suiteLabel = suite ? `${suite.name} ${suite.version}` : "NormieBench";
  const feedback = by("queue-feedback");
  approvedPlan = null;
  controls();
  feedback.hidden = false;
  feedback.textContent = `Submitting ${suiteLabel}…`;
  try {
    const result = await request("/api/run", plan);
    feedback.textContent = `${suiteLabel} accepted (${result.jobs} ${result.jobs === 1 ? "test" : "tests"}). See Running tests or Pending queue.`;
    by("preview").hidden = true;
    await refresh();
  } catch (error) {
    approvedPlan = plan;
    controls();
    feedback.textContent = `${suiteLabel} submission failed. ${error.message}`;
  }
}

const reference = {batch: 512, microbatch: 512, threads: 8, offload: 99, kv: "f16", flash: "off"};
const mapping = {"-b": "batch", "-ub": "microbatch", "-t": "threads", "-ngl": "offload", "-ctk": "kv", "-fa": "flash"};
async function reviewReplay(name) {
  const report = await request(`/reports/${encodeURIComponent(name)}`);
  const filename = report.local_job?.label || report.software?.model_files?.[0]?.filename;
  const matched = selectedState.models.filter(item => item.label.toLowerCase() === filename?.toLowerCase());
  if (matched.length !== 1 || !selectedState.engines[report.backend]) {
    status.textContent = "The saved report’s model or backend is unavailable. Choose an installed combination to create a new test.";
    return;
  }
  model.value = matched[0].id;
  by("backend").value = report.backend;
  by("backend").onchange();
  const original = report.local_job?.engine_build;
  const build = original && [...by("engine-build").options].some(option => option.value === original);
  if (build) by("engine-build").value = original;
  const suite = report.local_job?.suite || "normiebench";
  if (suite !== "normiebench") {
    if (!selectedState.coding_suites[suite]) { status.textContent = "The saved report’s coding suite is unavailable."; return; }
    by("suite").value = suite;
    for (const [key, id] of Object.entries(codingFields)) if (report.settings?.[key] != null) by(id).value = report.settings[key];
  }
  loadPreset(true);
  const prior = {threads: report.execution?.threads, offload: report.execution?.gpu_layers,
    flash: report.execution?.flash_attention ? "on" : "off"};
  for (const flag of report.local_job?.flags || report.local_sweep?.flags || []) {
    const [key, value] = flag.split("=");
    if (mapping[key]) prior[mapping[key]] = value;
  }
  for (const [key, value] of Object.entries(prior)) if (value !== undefined) by(key).value = value;
  if (!by("manual").checkValidity()) { status.textContent = "Review unsupported settings before replay."; return; }
  preview(report.local_job?.optimize === true, settings());
  const savedGpu = report.local_job?.gpu_name;
  const currentGpu = selectedState.engines[report.backend].gpu;
  status.textContent = [
    `Reviewing ${name}.`,
    original && !build && "The original build is unavailable; using the default.",
    savedGpu && savedGpu !== currentGpu && `The saved run used ${savedGpu}. This plan uses ${currentGpu}.`,
  ].filter(Boolean).join(" ");
}
let manualReady = false;
function loadPreset(useReference = false) {
  const values = {...reference, threads: selectedState?.threads || reference.threads};
  if (!useReference) {
    for (const flag of selectedState?.engines[by("backend").value]?.defaults[model.value] || []) {
      const [name, value] = flag.split("=");
      if (mapping[name]) values[mapping[name]] = value;
    }
  }
  Object.entries(values).forEach(([name, value]) => { by(name).value = value; });
}
function settings() {
  return Object.fromEntries(Object.keys(reference).map(name => [name,
    typeof reference[name] === "number" ? Number(by(name).value) : by(name).value]));
}
model.onchange = () => { approvedPlan = null; by("preview").hidden = true; loadPreset(); controls(); };
by("suite").onchange = () => {
  approvedPlan = null;
  by("preview").hidden = true;
  by("coding-tokens").value = ["fixed", "timed"].includes(by("suite").value) ? 2048 : 1024;
  controls();
};
function updateBuilds() {
  const backend = selectedState.engines[by("backend").value];
  const builds = backend.builds || [{id: "default", label: "Configured build", device: backend.device}];
  const selector = by("engine-build");
  const previous = builds.find(build => build.id === selector.value) || builds[0];
  if ([...selector.options].map(item => item.value).join("|") !== builds.map(build => build.id).join("|")) {
    selector.replaceChildren(...builds.map(build => new Option(
      build.id === "default" ? `${build.label} · default` : build.label, build.id)));
  }
  selector.value = previous.id;
  by("engine-build-field").hidden = builds.length < 2;
  const names = [...new Set(Object.values(selectedState.engines).map(item => item.gpu))];
  const gpu = by("gpu");
  if (JSON.stringify([...gpu.options].map(o => o.value)) !== JSON.stringify(names))
    gpu.replaceChildren(...names.map(name => new Option(name, name)));
  gpu.value = backend.gpu;
  for (const option of by("backend").options)
    option.hidden = selectedState.engines[option.value].gpu !== backend.gpu;
  return previous;
}
by("backend").onchange = () => {
  localStorage.setItem("preferredBenchmarkTarget", by("backend").value);
  model.onchange();
  updateBuilds();
};
by("gpu").onchange = () => {
  by("backend").value = Object.keys(selectedState.engines).find(key => selectedState.engines[key].gpu === by("gpu").value);
  by("backend").onchange();
};
by("gpu-short").onclick = async () => {
  const button = by("gpu-short");
  button.disabled = true;
  const output = by("gpu-short-result");
  output.textContent = "Running 32-token test…";
  try {
    const result = await request("/api/gpu-short", {model:model.value, backend:by("backend").value});
    output.textContent = result.gpu + " · prompt " + result.prompt_tokens_per_s.toFixed(2)
      + " tokens/s · generation " + result.generation_tokens_per_s.toFixed(2) + " tokens/s";
  } catch (error) { output.textContent = error.message; }
  finally { button.disabled = false; }
};
by("engine-build").onchange = () => {
  approvedPlan = null;
  by("preview").hidden = true;
  updateBuilds();
  controls();
};
by("reference").onclick = () => loadPreset(true);
by("manual").onsubmit = event => { event.preventDefault(); preview(false, settings()); };
by("save-manual").onclick = async () => {
  if (!by("manual").reportValidity()) return;
  try {
    await request("/api/save-manual", {model: model.value, settings: settings(), backend: by("backend").value});
    await refresh();
    status.textContent = "Saved model defaults.";
  }
  catch (error) { status.textContent = error.message; }
};
by("run").onclick = () => preview(false, null);
by("optimize").onclick = () => preview(true, null);
by("optimize-all").onclick = () => preview(true, null, true);
by("confirm").onclick = start;
by("stop-test").onclick = () => queueAction(selectedState.current.id, "stop");

const importAliases = {
  batch: "batch", batch_size: "batch", n_batch: "batch", microbatch: "microbatch",
  micro_batch: "microbatch", ubatch: "microbatch", n_ubatch: "microbatch", threads: "threads",
  n_threads: "threads", offload: "offload", gpu_layers: "offload", n_gpu_layers: "offload",
  kv: "kv", kv_cache: "kv", cache_type_k: "kv", type_k: "kv", flash: "flash",
  flash_attention: "flash", flash_attn: "flash",
  context: "coding-context", context_size: "coding-context", n_ctx: "coding-context",
  temperature: "coding-temperature", seed: "coding-seed", max_tokens: "coding-tokens",
  suite: "suite", benchmark_suite: "suite", test_suite: "suite", backend: "backend", engine_backend: "backend",
  model: "model", model_name: "model",
};
by("benchmark-json").onchange = async () => {
  const file = by("benchmark-json").files[0];
  if (!file) return;
  const notice = by("benchmark-import");
  try {
    if (file.size > 4_000_000) throw Error("Choose a JSON file under 4 MB.");
    const input = JSON.parse(await file.text());
    const applied = new Map();
    const ignored = new Set();
    let seen = 0;
    function apply(name, raw) {
      const key = mapping[name] || importAliases[name.toLowerCase().replaceAll("-", "_")];
      const field = key && by(key);
      if (!field) { ignored.add(name); return; }
      if (applied.has(key)) {
        if (String(applied.get(key)) !== String(raw)) ignored.add(`${name} (additional value)`);
        return;
      }
      const value = key === "flash" && typeof raw === "boolean" ? (raw ? "on" : "off") : raw;
      const previous = field.value;
      const text = typeof value === "object" || value == null ? "" : String(value);
      if (field.tagName === "SELECT") {
        const options = [...field.options].filter(option => !option.disabled && option.value &&
          [option.value, option.textContent].some(candidate => candidate.toLowerCase() === text.toLowerCase()));
        field.value = options.length === 1 ? options[0].value : "";
      } else field.value = text;
      if (field.value && field.checkValidity()) applied.set(key, value);
      else { field.value = previous; ignored.add(`${name} (unsupported value)`); }
    }
    function visit(item, depth = 0) {
      if (!item || typeof item !== "object" || depth > 5 || ++seen > 200) return;
      for (const [key, value] of Object.entries(item)) {
        if (Array.isArray(value)) {
          if ((key === "flags" || key === "extra_flags") && value.every(flag => typeof flag === "string")) {
            for (const flag of value.slice(0, 100)) {
              const separator = flag.indexOf("=");
              if (separator > 0) apply(flag.slice(0, separator), flag.slice(separator + 1));
              else ignored.add(flag);
            }
          } else ignored.add(key);
        } else if (value && typeof value === "object") visit(value, depth + 1);
        else apply(key, value);
      }
    }
    visit(input);
    approvedPlan = null;
    by("preview").hidden = true;
    if (selectedState && applied.has("backend")) {
      const target = selectedState.engines[by("backend").value];
      updateBuilds();
    }
    controls();
    notice.textContent = `Applied: ${[...applied.keys()].join(", ") || "none"}. Unmapped: ${[...ignored].slice(0, 25).join(", ") || "none"}${ignored.size > 25 ? ` and ${ignored.size - 25} more` : ""}. Review the settings before running.`;
  } catch (error) { notice.textContent = error.message; }
};
by("save").onclick = async () => {
  try {
    await request("/api/save", {model: model.value});
    status.textContent = "Saved for this model.";
  } catch (error) { status.textContent = error.message; }
};
refresh();
setInterval(refresh, 4000);
