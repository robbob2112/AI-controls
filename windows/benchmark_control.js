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
  for (const id of ["run", "optimize", "confirm"]) by(id).disabled = !ready;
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
      model.value = selected || (state.models.length === 1 ? state.models[0].id : "");
    }
    selectedState = state;
    by("heading").textContent = `${state.host} · Benchmark Control`;
    by("gpu").textContent = `${state.gpu.gpu} · ${state.device} · ${state.gpu.temperature} °C`;
    status.textContent = state.current.message || (state.models.length ? "" : "No compatible installed models found.");
    by("results").hidden = !state.result;
    if (state.result) {
      const {scores, sweep, report} = state.result;
      by("result").textContent = [
        `Score ${scores.score.toLocaleString()} · ${scores.basket_seconds} s`,
        `Flags: ${sweep.flags.join(" ") || "NormieBench defaults"}`,
        `Peak GPU temperature: ${sweep.thermal.peak_c} °C · Cooldowns: ${sweep.thermal.cooldowns}`,
        `Report: ${report}`,
      ].join("\n");
      by("save").hidden = !state.result.optimized;
    }
    controls();
  } catch (error) { status.textContent = error.message; }
  finally { refreshing = false; }
}

async function start(optimize) {
  try {
    await request("/api/run", {model: model.value, optimize});
    by("preview").hidden = true;
    await refresh();
  } catch (error) { status.textContent = error.message; }
}

model.onchange = () => { by("preview").hidden = true; controls(); };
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
