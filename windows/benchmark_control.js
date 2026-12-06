const by = id => document.getElementById(id);
const model = by("model");
const status = by("status");
let selectedState;
let refreshing = false;

async function request(path, data) {
  const response = await fetch(path, data ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  } : {});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "The local request failed");
  return result;
}

function controls() {
  const ready = !!model.value && selectedState?.current.status !== "running";
  for (const id of ["run", "optimize", "confirm", "run-manual", "save-manual", "reference"]) by(id).disabled = !ready;
  by("save").disabled = selectedState?.current.model !== model.value;
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const state = await request("/api/state");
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
    selectedState = state;
    if (!manualReady) { loadPreset(); manualReady = true; }
    document.title = `${state.host} · Benchmark Control`;
    const temperature = state.gpu.temperature == null ? "Temperature sensor unavailable" : `${state.gpu.temperature} °C`;
    if (by("gpu").value !== state.device) by("gpu").replaceChildren(new Option(state.gpu.gpu, state.device));
    if (by("backend").value !== state.backend) by("backend").replaceChildren(new Option(
      state.backend === "cuda" ? "CUDA" : "Vulkan", state.backend));
    by("gpu-summary").textContent = `${state.host} · ${state.device} · ${temperature}`;
    by("run-state").textContent = state.current.message || "No tests running.";
    if (!state.models.length) status.textContent = "No compatible installed models found.";
    by("results").hidden = !state.result;
    if (state.result) {
      const {scores, sweep, report} = state.result;
      by("result").textContent = [
        `Score ${scores.score.toLocaleString()} · ${scores.basket_seconds} s`,
        `Flags: ${sweep.flags.join(" ") || "NormieBench defaults"}`,
        `Peak GPU temperature: ${sweep.thermal.peak_c} °C · Cooldowns: ${sweep.thermal.cooldowns}`,
        `Report: ${report}`,
      ].join("\n");
      by("result-link").href = `/reports/${encodeURIComponent(report)}`;
      by("save").hidden = !state.result.optimized;
    }
    controls();
  } catch (error) { status.textContent = error.message; }
  finally { refreshing = false; }
}

async function start(optimize, settings) {
  try {
    await request("/api/run", {model: model.value, optimize, settings});
    by("preview").hidden = true;
    await refresh();
  } catch (error) { status.textContent = error.message; }
}

const reference = {batch: 512, microbatch: 512, threads: 8, offload: 99, kv: "f16", flash: "off"};
const mapping = {"-b": "batch", "-ub": "microbatch", "-t": "threads", "-ngl": "offload", "-ctk": "kv", "-fa": "flash"};
let manualReady = false;
function loadPreset(useReference = false) {
  const values = {...reference, threads: selectedState?.threads || reference.threads};
  if (!useReference) {
    for (const flag of selectedState?.defaults[model.value] || []) {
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
model.onchange = () => { by("preview").hidden = true; loadPreset(); controls(); };
by("reference").onclick = () => loadPreset(true);
by("manual").onsubmit = event => { event.preventDefault(); start(false, settings()); };
by("save-manual").onclick = async () => {
  if (!by("manual").reportValidity()) return;
  try { await request("/api/save-manual", {model: model.value, settings: settings()}); status.textContent = "Saved model defaults."; }
  catch (error) { status.textContent = error.message; }
};
by("run").onclick = () => start(false);
by("optimize").onclick = () => { by("preview").hidden = false; by("preview").open = true; };
by("confirm").onclick = () => start(true);
by("save").onclick = async () => {
  try {
    await request("/api/save", {model: model.value});
    status.textContent = "Saved for this model.";
  } catch (error) { status.textContent = error.message; }
};
refresh();
setInterval(refresh, 4000);
