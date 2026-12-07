const by = id => document.getElementById(id);
const page = document.body.dataset.page;
const labels = {status: "Status", results: "AI benchmarks", models: "Model Control", chat: "AI Chat"};
const notice = by("notice");
const host = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
let modelState;
let historySamples = [];
let historyUpdated = 0;
const chatKey = "ai-controls-local-conversations";
const workspaceKey = "ai-controls-local-workspaces";
let threads = [];
let workspaces = [];
let activeThread;
let sending = false;
let runningChat;
let attachment;
let attachedImage;
const chatDefaults = "ai-controls-chat-preferences";
const sensorUnits = {Temperature: "°C", Load: "%", Fan: "RPM", Power: "W", Voltage: "V", Clock: "MHz",
  Data: "GB", SmallData: "MB", Throughput: "B/s", Control: "%", Level: "%"};

async function api(path, data) {
  const response = await fetch(path, data ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)} : {});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "Local request failed");
  return result;
}

function element(tag, value) {
  const view = document.createElement(tag);
  view.textContent = value;
  return view;
}

function memory(bytes) { return `${host.format(bytes / 1024 ** 3)} GiB`; }

async function status() {
  const state = await api("/api/status");
  document.title = `${state.host} · Status`;
  by("device-host").textContent = state.host;
  document.querySelector(".host-title").textContent = state.host;
  by("health").textContent = state.gpu.temperature == null ? "GPU sensor unavailable" : "Sensors online";
  by("local-ai-status").textContent = state.ollama.available
    ? `Ollama online · ${state.ollama.models.length} installed · ${state.ollama.loaded.length} loaded`
    : "Local Ollama unavailable";
  const rows = {
    Computer: `${state.computer.Manufacturer} ${state.computer.Model}`, OS: state.os,
    CPU: state.computer.CPU || "Unavailable",
    GPU: state.gpu.gpu, "GPU temperature": state.gpu.temperature == null ? "Unavailable" : `${state.gpu.temperature} °C`,
    VRAM: state.gpu.gpu_memory_bytes ? memory(state.gpu.gpu_memory_bytes) : "Unavailable",
    "VRAM in use": state.gpu.gpu_used_bytes != null ? memory(state.gpu.gpu_used_bytes) : "Unavailable",
    "GPU power": state.gpu.gpu_watts == null ? "Unavailable" : `${state.gpu.gpu_watts} W`,
    "GPU fan": state.gpu.gpu_fan_percent == null ? "Unavailable" : `${state.gpu.gpu_fan_percent}%`,
    "System memory": memory(state.computer.TotalPhysicalMemory), "Free report storage": memory(state.disk_free),
    "Local inference": state.ollama.available ? `Ollama · ${state.ollama.loaded.length} loaded` : "Ollama unavailable",
  };
  by("hardware").replaceChildren(...Object.entries(rows).map(([name, value]) => {
    const group = document.createElement("div");
    group.append(element("dt", name), element("dd", value));
    return group;
  }));
  const monitor = state.monitor || {sensors: []};
  by("sensor-table").hidden = !monitor.sensors.length;
  by("monitor-provider").textContent = monitor.provider ? `${monitor.provider}${monitor.source ? ` · ${monitor.source}` : ""} · ${monitor.sensors.length} readings`
    : "A compatible Windows hardware monitor is unavailable.";
  by("monitor-sensors").replaceChildren(...monitor.sensors.filter(sensor => Number.isFinite(sensor.Value)).map(sensor => {
    const row = document.createElement("tr");
    row.append(...[sensor.Parent, sensor.Name, `${host.format(sensor.Value)} ${sensorUnits[sensor.SensorType] || ""}`]
      .map(value => element("td", value)));
    return row;
  }));
  if (Date.now() - historyUpdated >= 30_000) {
    await loadHistory();
  }
}

async function loadHistory() {
  const {samples, sensors = []} = await api(`/api/history?hours=${by("history-window").value}`);
  historySamples = samples;
  const menu = by("history-reading");
  const selected = menu.value;
  menu.querySelector("optgroup")?.remove();
  if (sensors.length) {
    const group = document.createElement("optgroup");
    group.label = "Hardware monitor sensors";
    group.append(...sensors.map(sensor => new Option(
      `${sensor.name} · ${sensor.device} · ${sensorUnits[sensor.type] || sensor.type}`, sensor.key)));
    menu.append(group);
  }
  menu.value = [...menu.options].some(option => option.value === selected) ? selected : "temperature";
  historyUpdated = Date.now();
  drawTemperatures();
}

function drawTemperatures() {
  const canvas = by("gpu-history");
  const scale = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  const metric = by("history-reading").value;
  const readings = historySamples.filter(sample => Number.isFinite(sample[metric]));
  const temperatures = readings.map(sample => sample[metric] / (metric === "gpu_used_bytes" ? 1024 ** 3 : 1));
  const label = by("history-reading").selectedOptions[0].textContent;
  by("reading-title").textContent = label;
  by("temperature-note").textContent = readings.length ? `Latest reading: ${host.format(temperatures.at(-1))} ${label.split(" · ").at(-1)}`
    : "No readings available for this selection.";
  if (!temperatures.length || width < 50) return;
  const low = Math.min(...temperatures);
  const high = Math.max(...temperatures);
  const step = 10 ** Math.floor(Math.log10(Math.max(high - low, Math.abs(high) * 0.05, 0.01)));
  const min = Math.floor((low - step / 2) / step) * step;
  const max = Math.ceil((high + step / 2) / step) * step;
  const plotHeight = height - 24;
  const start = readings[0].timestamp;
  const x = index => 42 + (width - 52) * (readings[index].timestamp - start) / Math.max(1, readings.at(-1).timestamp - start);
  const y = degrees => 8 + (max - degrees) * plotHeight / (max - min);
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#aab9c8";
  ctx.strokeStyle = "#2d3e4e";
  for (const degrees of [min, (min + max) / 2, max]) {
    ctx.fillText(host.format(degrees), 4, y(degrees) + 4);
    ctx.beginPath();
    ctx.moveTo(40, y(degrees));
    ctx.lineTo(width - 8, y(degrees));
    ctx.stroke();
  }
  ctx.strokeStyle = "#72d3be";
  ctx.lineWidth = 2;
  ctx.beginPath();
  temperatures.forEach((value, index) => index ? ctx.lineTo(x(index), y(value)) : ctx.moveTo(x(index), y(value)));
  ctx.stroke();
  const last = temperatures.length - 1;
  ctx.fillStyle = "#72d3be";
  ctx.beginPath();
  ctx.arc(x(last), y(temperatures[last]), 3, 0, Math.PI * 2);
  ctx.fill();
}

async function reports() {
  const data = await api("/api/results");
  if (!data.reports.length) notice.textContent = "No local reports yet.";
  const builds = new Set(data.reports.filter(report => report.build).map(report => `${report.backend || "Engine"} · ${report.build}`));
  by("engine-history").replaceChildren(...[...builds].map(build => element("li", build)));
  const throughput = data.reports.filter(report => Number.isFinite(report.generation_rate) && report.generation_rate > 0);
  const coding = data.reports.filter(report => Number.isFinite(report.pass_at_1));
  by("coding-results").hidden = !coding.length;
  by("coding-results-list").replaceChildren(...coding.map(report =>
    element("li", `${report.suite} · ${host.format(report.pass_at_1)}% pass@1${report.subset ? " · subset" : ""}`)));
  const maximum = Math.max(1, ...throughput.map(report => report.generation_rate));
  by("throughput-bars").replaceChildren(...throughput.map(report => {
    const row = element("div", "");
    row.className = "throughput-row";
    const bar = document.createElement("meter");
    bar.max = maximum;
    bar.value = report.generation_rate;
    bar.setAttribute("aria-label", `${report.file} generation tokens per second`);
    row.append(element("span", report.file), bar, element("strong", `${host.format(report.generation_rate)} t/s`));
    return row;
  }));
  by("reports").replaceChildren(...data.reports.map(report => {
    const row = document.createElement("tr");
    const link = element("a", report.file);
    link.href = `/reports/${encodeURIComponent(report.file)}`;
    link.onclick = async event => {
      event.preventDefault();
      try {
        const detail = await api(link.href);
        by("report-detail").hidden = false;
        by("report-detail").textContent = JSON.stringify(detail, null, 2);
        notice.replaceChildren(element("span", "Viewing report. "));
        const download = element("a", "Download JSON");
        download.href = link.href;
        download.download = report.file;
        notice.append(download);
        if (report.status === "complete") {
          const replay = element("a", "Review settings for replay");
          replay.href = `/llama/benchmark-control?report=${encodeURIComponent(report.file)}`;
          notice.append(" · ", replay);
        }
        if (detail.local_job?.optimize && detail.scores?.stable) {
          const save = element("button", "Save winning settings for this model");
          save.type = "button";
          save.onclick = async () => {
            try {
              await api("/api/save-report", {report: report.file});
              save.replaceWith(element("span", "Settings saved."));
            } catch (error) { notice.textContent = error.message; }
          };
          notice.append(" · ", save);
        }
      } catch (error) { notice.textContent = error.message; }
    };
    const cell = document.createElement("td");
    cell.append(link);
    row.append(cell, ...[report.backend || "—", report.score ?? "—", report.seconds ?? "—",
      report.generation_rate ?? "—", report.build || "—"].map(value => element("td", value)));
    return row;
  }));
}

function fillPreset() {
  const name = by("model").value;
  const loaded = modelState.loaded.find(item => item.name === name);
  by("resident").textContent = loaded ? `Loaded · ${memory(loaded.size_vram)} in VRAM` : "Not loaded";
  const settings = {context: 4096, keep_alive: 5, max_tokens: 1024, ...modelState.settings[name]};
  Object.entries(settings).forEach(([key, value]) => { by(key).value = value; });
  for (const button of by("preset").querySelectorAll("button")) button.disabled = !name;
  by("unload").disabled = !loaded;
}

async function models() {
  modelState = await api("/api/models");
  const select = by(page === "chat" ? "chat-model" : "model");
  const value = select.value;
  select.replaceChildren(...modelState.models.map(item => new Option(item.name, item.name)));
  if (modelState.models.some(item => item.name === value)) select.value = value;
  if (page === "models") {
    if (!modelState.available) notice.textContent = modelState.message;
    by("model-fit-summary").textContent = modelState.gpu_weight_limit
      ? `Showing weights up to ${memory(modelState.gpu_weight_limit)}. The remaining VRAM is reserved for runtime buffers and context.`
      : "GPU memory capacity is unavailable.";
    by("split-models").hidden = !modelState.split_models?.length;
    by("split-model-rows").replaceChildren(...(modelState.split_models || []).map(item => {
      const row = document.createElement("tr");
      row.append(...[item.name, memory(item.gpu_bytes), memory(item.cpu_bytes), item.source].map(value => element("td", value)));
      return row;
    }));
    by("installed-models").replaceChildren(...modelState.models.map(item => {
      const row = element("li", `${item.name} · ${memory(item.size)} `);
      const remove = element("button", "Remove");
      remove.type = "button";
      remove.onclick = async () => {
        if (!window.confirm(`Remove ${item.name} from local Ollama?`)) return;
        try { await api("/api/model-remove", {model: item.name}); await models(); }
        catch (error) { notice.textContent = error.message; }
      };
      row.append(remove);
      return row;
    }), ...(modelState.local_files || []).map(name => element("li", `${name} · local GGUF`)));
    fillPreset();
  } else {
    by("chat-sync").textContent = modelState.available ? "Local Ollama online" : "Local Ollama unavailable";
    if (!modelState.available) by("chat-notice").textContent = modelState.message;
    renderChat();
  }
}

let catalogSelection = null;
let catalogRequest = 0;
let catalogFamily;
function showCatalogSelection() {
  const list = by("catalog-selection");
  list.replaceChildren();
  if (catalogSelection) {
    const row = element("li", `${catalogSelection.label || catalogSelection.model} · ${catalogSelection.specs || ""} `);
    const cancel = element("button", "Remove from review");
    cancel.type = "button";
    cancel.onclick = () => { catalogSelection = null; showCatalogSelection(); };
    row.append(cancel);
    list.append(row);
  }
  by("catalog-install").disabled = !catalogSelection;
}

async function lookupCatalog(family = "") {
  catalogFamily = family;
  const request = ++catalogRequest;
  const source = by("catalog-source").value;
  const feedback = by("catalog-status");
  by("catalog-back").hidden = !family;
  by("catalog-card").hidden = !family;
  by("catalog-description").textContent = family ? "Loading description…" : "";
  if (family) api("/api/model-card", {source, family}).then(data => {
    if (request === catalogRequest) by("catalog-description").replaceChildren(
      ...(data.description || "Publisher description unavailable.").split(/\n\n+/).map(text => element("p", text)));
  }).catch(() => {
    if (request === catalogRequest) by("catalog-description").textContent = "Publisher description unavailable.";
  });
  by("catalog-results").replaceChildren();
  feedback.textContent = "Searching the selected public catalog…";
  try {
    const {matches, hidden} = await api("/api/model-search", {source, query: by("catalog-query").value,
      family, fit_only: by("catalog-fit").checked});
    if (request !== catalogRequest) return;
    feedback.textContent = matches.length ? (family || "Choose a model family to see its versions.") : "No matching models.";
    if (hidden) feedback.textContent += ` ${hidden} variants skipped because size was unavailable or exceeded the GPU budget.`;
    by("catalog-results").replaceChildren(...matches.map(match => {
      const row = document.createElement("li");
      const open = element("button", match.family === true ? match.name : `Review ${match.label || match.name}`);
      open.type = "button";
      open.disabled = match.family !== true && match.fits_gpu !== true;
      open.onclick = () => {
        if (match.family === true) lookupCatalog(match.name);
        else {
          catalogSelection = {source, family, model: match.name, label: match.label, specs: match.specs};
          showCatalogSelection();
        }
      };
      row.append(open, " ", element("span", [match.purpose, match.specs].filter(Boolean).join(" · ")));
      if (match.family !== true && match.fits_gpu !== true) row.append(" ", element("strong",
        match.fits_gpu === false ? "Exceeds GPU memory budget" : "GPU fit unknown"));
      if (match.description) row.append(element("p", match.description));
      if (match.url?.startsWith("https://")) {
        const link = element("a", "Publisher");
        link.href = match.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        row.append(" ", link);
      }
      return row;
    }));
  } catch (error) { if (request === catalogRequest) feedback.textContent = error.message; }
}

async function downloadStatus() {
  try {
    const data = await api("/api/model-download");
    if (data.status === "idle") return;
    const progress = data.total ? ` · ${Math.min(100, Math.round(100 * data.completed / data.total))}%` : "";
    by("catalog-progress").textContent = `${data.model} · ${data.error || data.status}${progress}`;
    if (data.status === "complete") await models();
    if (["queued", "downloading", "registering"].includes(data.status)) setTimeout(downloadStatus, 1500);
  } catch (error) { by("catalog-progress").textContent = error.message; }
}

by("catalog-search").onsubmit = event => { event.preventDefault(); lookupCatalog(); };
by("catalog-back").onclick = () => lookupCatalog();
by("catalog-fit").onchange = () => { if (catalogFamily !== undefined) lookupCatalog(catalogFamily); };
by("catalog-install").onclick = async () => {
  by("catalog-install").disabled = true;
  try {
    await api("/api/model-download", catalogSelection);
    catalogSelection = null;
    await downloadStatus();
  } catch (error) { by("catalog-progress").textContent = error.message; }
  finally { showCatalogSelection(); }
};

async function modelAction(action) {
  const name = by("model").value;
  const buttons = [...by("preset").querySelectorAll("button")];
  buttons.forEach(button => { button.disabled = true; });
  const settings = Object.fromEntries(["context", "keep_alive", "max_tokens"].map(key => [key, Number(by(key).value)]));
  try {
    notice.textContent = action === "load" ? `Loading ${name}…` : "";
    await api(`/api/model-${action}`, {model: name, settings});
    await models();
    notice.textContent = action === "preset" ? "Saved load settings for this model." : "Model state refreshed.";
  } catch (error) { notice.textContent = error.message; fillPreset(); }
}

by("model").onchange = fillPreset;
by("preset").onsubmit = event => { event.preventDefault(); modelAction("preset"); };
by("load").onclick = () => modelAction("load");
by("unload").onclick = () => modelAction("unload");
function saveChats() {
  try { localStorage.setItem(chatKey, JSON.stringify(threads)); }
  catch { by("chat-notice").textContent = "This browser could not save conversation history."; }
}

function openChat(index) {
  activeThread = index;
  attachment = null;
  attachedImage = null;
  by("attachment-label").textContent = "";
  const model = threads[index]?.model;
  if (modelState?.models.some(item => item.name === model)) by("chat-model").value = model;
  const settings = threads[index]?.settings || {};
  for (const id of ["chat-context-size", "chat-temperature", "chat-reply-tokens", "chat-seed", "chat-instructions"]) {
    by(id).value = settings[id] ?? "";
  }
  by("chat-compute").value = settings["chat-compute"] || "auto";
  by("chat-route").value = settings["chat-route"] || "manual";
  renderChat();
}

function renderChat() {
  const list = [];
  for (const workspace of ["", ...workspaces]) {
    const group = threads.flatMap((thread, index) => {
      if ((thread.workspace || "") !== workspace) return [];
      const button = element("button", thread.title || thread.messages[0]?.content.slice(0, 64) || "New conversation");
      button.type = "button";
      button.disabled = sending;
      button.setAttribute("aria-current", String(index === activeThread));
      button.onclick = () => openChat(index);
      return [button];
    });
    if (!group.length) continue;
    if (workspaces.length) {
      const title = element("h2", workspace || "General chat");
      title.className = "chat-workspace-title";
      list.push(title);
    }
    list.push(...group);
  }
  by("conversations").replaceChildren(...list);
  const history = by("history");
  history.replaceChildren(...(threads[activeThread]?.messages || []).map(message => {
    const bubble = element("article", "");
    bubble.className = "chat-message";
    bubble.dataset.role = message.role;
    bubble.append(element("strong", message.role === "user" ? "You" : "Model"), element("p", message.content));
    return bubble;
  }));
  history.scrollTop = history.scrollHeight;
  by("new-conversation").disabled = sending;
  by("chat-model").disabled = sending || by("chat-route").value !== "manual";
  by("chat-route").disabled = sending;
  by("send").querySelector('button[type="submit"]').disabled = sending || !modelState?.models.length;
  by("chat-stop").disabled = !sending;
  by("chat-attach").disabled = sending;
  for (const id of ["chat-transcript", "chat-branch", "chat-delete"]) by(id).disabled = sending || activeThread === undefined;
}

const optionFields = {"chat-context-size": "num_ctx", "chat-temperature": "temperature",
  "chat-reply-tokens": "num_predict", "chat-seed": "seed"};
function savedChatSettings() {
  const fields = [...Object.keys(optionFields), "chat-instructions", "chat-compute", "chat-route"];
  return Object.fromEntries(fields.map(id => [id, by(id).value]));
}
function chatPreference() {
  try { return localStorage.getItem(chatDefaults) || ""; } catch { return ""; }
}
function chooseModel(prompt) {
  const routing = by("chat-route").value;
  const available = [...(modelState?.models || [])].sort((a, b) => a.size - b.size);
  if (routing === "manual") return by("chat-model").value;
  return (routing === "deep" || (routing === "auto" && prompt.length > 1600) ? available.at(-1) : available[0])?.name;
}

function workspaceOptions(selection) {
  by("chat-new-workspace").replaceChildren(new Option("General chat", ""),
    ...workspaces.map(name => new Option(name, name)));
  by("chat-new-workspace").value = selection;
}

by("new-conversation").onclick = () => {
  by("chat-new-name").value = "";
  by("chat-workspace-name").value = "";
  by("chat-new-status").textContent = "";
  for (const name of ["route", "compute", "model"]) {
    const source = by(`chat-${name}`);
    const target = by(`chat-new-${name}`);
    target.replaceChildren(...Array.from(source.options, option => option.cloneNode(true)));
    target.value = name === "route" ? "auto" : name === "compute" ? "auto" : source.value;
  }
  by("chat-new-model").disabled = true;
  workspaceOptions(threads[activeThread]?.workspace || "");
  by("chat-new-dialog").returnValue = "";
  by("chat-new-dialog").showModal();
};
by("chat-new-route").onchange = () => {
  by("chat-new-model").disabled = by("chat-new-route").value !== "manual";
};
by("chat-create-workspace").onclick = () => {
  const name = by("chat-workspace-name").value.trim();
  if (!name || name.toLowerCase() === "general chat" || workspaces.some(item => item.toLowerCase() === name.toLowerCase())) {
    by("chat-new-status").textContent = "Enter a new workspace name.";
    return;
  }
  try { localStorage.setItem(workspaceKey, JSON.stringify([...workspaces, name])); }
  catch { by("chat-new-status").textContent = "This browser could not save the workspace."; return; }
  workspaces.push(name);
  workspaceOptions(name);
  by("chat-workspace-name").value = "";
  by("chat-new-status").textContent = `Created workspace ${name}.`;
};
by("chat-new-dialog").onclose = () => {
  if (by("chat-new-dialog").returnValue !== "create") return;
  threads.push({
    title: by("chat-new-name").value.trim(), workspace: by("chat-new-workspace").value,
    model: by("chat-new-model").value, messages: [],
    settings: {"chat-route": by("chat-new-route").value, "chat-compute": by("chat-new-compute").value},
  });
  saveChats();
  openChat(threads.length - 1);
  by("message").focus();
};
by("chat-model").onchange = renderChat;
by("chat-route").onchange = renderChat;
by("chat-stop").onclick = async () => {
  if (!runningChat) return;
  try { await api("/api/model-stop", runningChat); by("chat-notice").textContent = "Stopping…"; }
  catch (error) { by("chat-notice").textContent = error.message; }
};
by("chat-refresh").onclick = () => models().catch(error => { by("chat-notice").textContent = error.message; });
for (const [id, change] of [["chat-smaller", -1], ["chat-larger", 1]]) {
  by(id).onclick = () => {
    const history = by("history");
    const size = parseFloat(getComputedStyle(history).fontSize);
    history.style.fontSize = `${Math.min(26, Math.max(12, size + change))}px`;
  };
}
by("chat-global").onclick = async () => {
  const source = by("chat-preference-source");
  by("chat-global-instructions").value = chatPreference();
  source.textContent = "Checking saved preferences…";
  by("chat-preferences").showModal();
  try {
    const {local, count, has_instructions} = await api("/api/chat-preferences");
    source.textContent = local
      ? `${count} saved ${count === 1 ? "preference" : "preferences"}${has_instructions ? " and assistant instructions" : ""} apply to all chats on this computer.`
      : "Imported preferences are available when opening AI Chat directly on this computer.";
  } catch (error) { source.textContent = error.message; }
};
by("chat-save-global").onclick = () => {
  try { localStorage.setItem(chatDefaults, by("chat-global-instructions").value); }
  catch { by("chat-notice").textContent = "This browser could not save preferences."; }
};
by("chat-delete").onclick = () => {
  if (!window.confirm("Delete this conversation from this browser?")) return;
  threads.splice(activeThread, 1);
  saveChats();
  openChat(threads.length ? threads.length - 1 : undefined);
};
by("chat-transcript").onclick = () => {
  const thread = threads[activeThread];
  const lines = thread.messages.map(item => `## ${item.role === "user" ? "You" : "Model"}\n\n${item.content}`);
  const blob = new Blob([lines.join("\n\n")], {type: "text/markdown;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "alien-chat.md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
by("chat-branch").onclick = () => {
  const thread = threads[activeThread];
  by("chat-branch-title").value = "";
  const fields = by("chat-branch-messages");
  fields.replaceChildren(element("legend", "Messages to include"), ...thread.messages.map((item, index) => {
    const label = element("label", "");
    const check = document.createElement("input");
    check.type = "checkbox";
    check.value = String(index);
    label.append(check, ` ${item.role === "user" ? "You" : "Model"} · ${item.content.slice(0, 160)}`);
    return label;
  }));
  by("chat-branch-dialog").showModal();
};
by("chat-branch-dialog").onclose = () => {
  if (by("chat-branch-dialog").returnValue !== "branch") return;
  const old = threads[activeThread];
  const selected = [...by("chat-branch-messages").querySelectorAll("input:checked")].map(input => Number(input.value));
  threads.push({title: by("chat-branch-title").value, workspace: old.workspace, model: old.model, settings: old.settings,
    messages: selected.map(index => old.messages[index])});
  saveChats();
  openChat(threads.length - 1);
};
by("chat-attach").onclick = () => by("chat-file").click();
by("chat-file").onchange = async () => {
  const file = by("chat-file").files[0];
  if (!file) return;
  attachment = null;
  attachedImage = null;
  by("attachment-label").textContent = "";
  if (["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
    if (file.size > 2_000_000) { by("chat-notice").textContent = "Choose an image under 2 MB."; return; }
    const reader = new FileReader();
    reader.onload = () => {
      attachedImage = String(reader.result).split(",", 2)[1];
      by("attachment-label").textContent = `${file.name} · sent with the next reply request`;
    };
    reader.onerror = () => { by("chat-notice").textContent = "The attachment could not be read."; };
    reader.readAsDataURL(file);
    return;
  }
  if (file.size > 20_000) {
    by("chat-notice").textContent = "Choose a text file under 20 KB.";
    return;
  }
  const contents = await file.text();
  if (contents.includes("\0")) { by("chat-notice").textContent = "Choose a plain-text attachment."; return; }
  attachment = `Attachment: ${file.name}\n${contents}`;
  by("attachment-label").textContent = file.name;
};
by("message").onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!sending) by("send").requestSubmit();
  }
};
by("send").onsubmit = async event => {
  event.preventDefault();
  if (sending) return;
  const chatNotice = by("chat-notice");
  const prompt = by("message").value;
  const model = chooseModel(prompt);
  if (!model) return;
  const settings = savedChatSettings();
  const options = Object.fromEntries(Object.entries(optionFields).filter(([id]) => settings[id] !== "")
    .map(([id, name]) => [name, Number(settings[id])]));
  const instructions = [chatPreference(), settings["chat-instructions"]].filter(Boolean).join("\n\n");
  const message = {role: "user", content: [prompt, attachment].filter(Boolean).join("\n\n")};
  const conversation = [...(threads[activeThread]?.messages || []), message];
  const context = conversation.slice(-61);
  const compute = settings["chat-compute"];
  const request_id = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");
  const payload = () => ({model, compute, request_id, options,
    messages: instructions ? [{role: "system", content: instructions}, ...context] : context});
  const size = new TextEncoder();
  while (context.length > 1 && size.encode(JSON.stringify(payload())).length > 48_000) {
    context.shift();
  }
  if (size.encode(JSON.stringify(payload())).length > 48_000) {
    chatNotice.textContent = "This message is too large. Shorten it and try again.";
    return;
  }
  sending = true;
  runningChat = {model, request_id};
  renderChat();
  try {
    chatNotice.textContent = "Waiting for the local model…";
    const result = await api("/api/model-chat", {...payload(), image: attachedImage ?? undefined});
    if (result.stopped) { chatNotice.textContent = "Reply stopped."; return; }
    if (activeThread === undefined) activeThread = threads.length;
    threads[activeThread] = {...threads[activeThread], model, settings,
      messages: [...conversation, {role: "assistant", content: result.message.content}]};
    by("message").value = "";
    by("chat-file").value = "";
    by("attachment-label").textContent = "";
    attachment = null;
    attachedImage = null;
    chatNotice.textContent = "";
    saveChats();
  } catch (error) { chatNotice.textContent = error.message; }
  finally { sending = false; runningChat = null; renderChat(); }
};

by(page).hidden = false;
document.title = labels[page];
if (page === "chat") {
  try {
    const saved = JSON.parse(localStorage.getItem(chatKey) || "[]");
    if (Array.isArray(saved)) threads = saved;
    const groups = JSON.parse(localStorage.getItem(workspaceKey) || "[]");
    if (Array.isArray(groups)) workspaces = groups.filter(item => typeof item === "string" && item);
    workspaces = [...new Set([...workspaces, ...threads.map(item => item.workspace).filter(Boolean)])];
  } catch {}
  openChat(threads.length ? threads.length - 1 : undefined);
}
const refresh = {status, results: reports, models, chat: models}[page];
refresh().catch(error => { notice.textContent = error.message; });
if (page === "models") downloadStatus();
if (page === "status") {
  by("refresh-status").onclick = () => {
    historyUpdated = 0;
    status().catch(error => { notice.textContent = error.message; });
  };
  by("history-window").onchange = () => loadHistory().catch(error => { notice.textContent = error.message; });
  by("history-reading").onchange = drawTemperatures;
  for (const [id, change] of [["status-smaller", -1], ["status-larger", 1]]) {
    by(id).onclick = () => {
      const root = document.documentElement;
      const size = parseFloat(getComputedStyle(root).fontSize);
      root.style.fontSize = `${Math.min(24, Math.max(13, size + change))}px`;
      drawTemperatures();
    };
  }
  window.addEventListener("resize", drawTemperatures);
  setInterval(() => status().catch(() => {}), 10000);
}
