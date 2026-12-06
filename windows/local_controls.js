const by = id => document.getElementById(id);
const page = document.body.dataset.page;
const labels = {status: "Status", results: "AI benchmarks", models: "Model Control", chat: "AI Chat"};
const notice = by("notice");
const host = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
let modelState;
const temperatures = [];
const chatKey = "ai-controls-local-conversations";
let threads = [];
let activeThread;
let sending = false;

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
    GPU: state.gpu.gpu, "GPU temperature": state.gpu.temperature == null ? "Unavailable" : `${state.gpu.temperature} °C`,
    VRAM: state.gpu.gpu_memory_bytes ? memory(state.gpu.gpu_memory_bytes) : "Unavailable",
    "System memory": memory(state.computer.TotalPhysicalMemory), "Free report storage": memory(state.disk_free),
    "Local inference": state.ollama.available ? `Ollama · ${state.ollama.loaded.length} loaded` : "Ollama unavailable",
  };
  by("hardware").replaceChildren(...Object.entries(rows).map(([name, value]) => {
    const group = document.createElement("div");
    group.append(element("dt", name), element("dd", value));
    return group;
  }));
  const temperature = state.gpu.temperature;
  if (Number.isFinite(temperature)) {
    temperatures.push(temperature);
    if (temperatures.length > 180) temperatures.shift();
  }
  by("temperature-note").textContent = temperature == null ? "GPU temperature unavailable" : `Now ${temperature} °C`;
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
  if (!temperatures.length || width < 50) return;
  const min = Math.floor((Math.min(...temperatures) - 5) / 10) * 10;
  const max = Math.ceil((Math.max(...temperatures) + 5) / 10) * 10;
  const plotHeight = height - 24;
  const x = index => 42 + (width - 52) * index / Math.max(1, temperatures.length - 1);
  const y = degrees => 8 + (max - degrees) * plotHeight / (max - min);
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#aab9c8";
  ctx.strokeStyle = "#2d3e4e";
  for (const degrees of [min, (min + max) / 2, max]) {
    ctx.fillText(`${degrees}°`, 4, y(degrees) + 4);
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
      } catch (error) { notice.textContent = error.message; }
    };
    const cell = document.createElement("td");
    cell.append(link);
    row.append(cell, ...[report.backend || "—", report.score ?? "—", report.seconds ?? "—", report.build || "—"].map(value => element("td", value)));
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
    by("installed-models").replaceChildren(...modelState.models.map(item =>
      element("li", `${item.name} · ${memory(item.size)}`)));
    fillPreset();
  } else {
    by("chat-sync").textContent = modelState.available ? "Local Ollama online" : "Local Ollama unavailable";
    if (!modelState.available) by("chat-notice").textContent = modelState.message;
    renderChat();
  }
}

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
  const model = threads[index]?.model;
  if (modelState?.models.some(item => item.name === model)) by("chat-model").value = model;
  renderChat();
}

function renderChat() {
  const list = threads.map((thread, index) => {
    const button = element("button", thread.messages[0]?.content.slice(0, 64) || "New conversation");
    button.type = "button";
    button.disabled = sending;
    button.setAttribute("aria-current", String(index === activeThread));
    button.onclick = () => openChat(index);
    return button;
  });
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
  by("chat-model").disabled = sending;
  by("send").querySelector("button").disabled = sending || !by("chat-model").value;
}

by("new-conversation").onclick = () => openChat(undefined);
by("chat-model").onchange = renderChat;
by("send").onsubmit = async event => {
  event.preventDefault();
  const chatNotice = by("chat-notice");
  const prompt = by("message").value;
  const model = by("chat-model").value;
  const conversation = [...(threads[activeThread]?.messages || []), {role: "user", content: prompt}];
  const context = conversation.slice(-63);
  const size = new TextEncoder();
  while (context.length > 1 && size.encode(JSON.stringify({model, messages: context})).length > 8192) {
    context.splice(0, 2);
  }
  if (!context.length || size.encode(JSON.stringify({model, messages: context})).length > 8192) {
    chatNotice.textContent = "This message is too large. Shorten it and try again.";
    return;
  }
  sending = true;
  renderChat();
  try {
    chatNotice.textContent = "Waiting for the local model…";
    const result = await api("/api/model-chat", {model, messages: context});
    if (activeThread === undefined) activeThread = threads.length;
    threads[activeThread] = {model, messages: [...conversation, {role: "assistant", content: result.message.content}]};
    by("message").value = "";
    chatNotice.textContent = "";
    saveChats();
  } catch (error) { chatNotice.textContent = error.message; }
  finally { sending = false; renderChat(); }
};

by(page).hidden = false;
document.title = labels[page];
if (page === "chat") {
  try {
    const saved = JSON.parse(localStorage.getItem(chatKey) || "[]");
    if (Array.isArray(saved)) threads = saved;
  } catch {}
  activeThread = threads.length ? threads.length - 1 : undefined;
  renderChat();
}
const refresh = {status, results: reports, models, chat: models}[page];
refresh().catch(error => { notice.textContent = error.message; });
if (page === "status") {
  by("refresh-status").onclick = () => status().catch(error => { notice.textContent = error.message; });
  window.addEventListener("resize", drawTemperatures);
  setInterval(() => status().catch(() => {}), 10000);
}
