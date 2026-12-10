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
let webAccess = {available: false, reason: "Web tools are unavailable in this session."};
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

async function benchmarkThermalNotice(temperature) {
  const {current, result, coding_suites} = await api("/api/state");
  const notice = by("benchmark-thermal-notice");
  const thermal = current.thermal;
  const priorCooling = /^Cooling GPU to ([\d.]+) °C/.exec(current.message || "");
  const priorCutoff = /(?:temperature cutoff|GPU temperature).*three times|temperature cutoff on three attempts/i
    .test(current.message || "");
  if (!thermal?.cooldowns && !thermal?.limit_reached && !priorCooling && !priorCutoff) {
    notice.hidden = true;
    return;
  }
  const cooling = current.status === "running" && (thermal?.cooling || Boolean(priorCooling));
  const failed = current.status === "failed";
  const suite = current.suite === "normiebench" ? "NormieBench" : coding_suites?.[current.suite]?.name;
  const model = [suite,
    current.label, current.backend?.toUpperCase()].filter(Boolean).join(" · ");
  const count = thermal?.cooldowns
    ? `${thermal.cooldowns} of ${thermal.max_cooldowns} cooldowns used.` : "";
  const degrees = Number.isFinite(temperature) ? `GPU is ${host.format(temperature)} °C.` : "";
  const resume = thermal?.resume_c ?? priorCooling?.[1];
  let title = "Benchmark resumed after GPU cooling";
  let detail = count;
  if (cooling) {
    title = "Benchmark paused for GPU cooling";
    detail = [degrees, `It will retry at ${resume} °C or below.`, count].filter(Boolean).join(" ");
  } else if (failed) {
    title = thermal?.limit_reached || priorCutoff
      ? "Benchmark stopped at the GPU temperature limit" : "Benchmark failed after GPU cooling";
    detail = [current.message, count].filter(Boolean).join(" ");
  } else if (current.status === "complete" || current.status === "stopped") {
    title = current.status === "complete" ? "Benchmark completed after GPU cooling" : "Benchmark stopped after GPU cooling";
  }
  notice.dataset.state = cooling ? "cooling" : failed ? "failed" : "resumed";
  const message = [model, detail].filter(Boolean).join(" · ");
  if (by("benchmark-thermal-title").textContent !== title) by("benchmark-thermal-title").textContent = title;
  if (by("benchmark-thermal-message").textContent !== message) by("benchmark-thermal-message").textContent = message;
  const link = by("benchmark-thermal-report");
  const file = current.report || result?.report;
  link.hidden = !file;
  if (file) link.href = "/llama/benchmark-results#" + encodeURIComponent(file);
  notice.hidden = false;
}

async function status() {
  const state = await api("/api/status");
  document.title = `${state.host} · Status`;
  by("device-host").textContent = state.host;
  document.querySelector(".host-title").textContent = state.host;
  by("health").textContent = state.gpu.temperature == null ? "GPU sensor unavailable" : "Sensors online";
  by("local-ai-status").textContent = state.ollama.available
    ? `Ollama online · ${state.ollama.models.length} installed · ${state.ollama.loaded.length} loaded`
    : "Local Ollama unavailable";
  benchmarkThermalNotice(state.gpu.temperature).catch(() => { by("benchmark-thermal-notice").hidden = true; });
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
  if (!historyUpdated || (!by("history-end").value && !historyState.zoom && Date.now() - historyUpdated >= 30_000)) {
    await loadHistory();
  }
}

async function chinaTripwireNotice() {
  const node = by("china-tripwire-status");
  const rows = [[node, location.hostname === "127.0.0.1" ? "This host" : by("device-host").textContent,
    "/api/cn-tripwire"]];
  if (node.dataset.peer) rows.push([by("china-tripwire-peer"), "HAL", node.dataset.peer]);
  await Promise.all(rows.map(async ([banner, hostName, url]) => {
    let state;
    try { state = await api(url); } catch {}
    const event = state?.latest;
    const active = state?.active === true;
    const label = (hostName ? hostName + " · " : "") + "China tripwire";
    const message = event
      ? label + " · " + (event.scope === "chat" ? "Chat request blocked" : event.direction + " traffic blocked")
        + " at " + new Date(event.time * 1000).toLocaleString()
        + (active ? "" : " · system firewall unverified")
      : active ? label + " active · No outbound blocks logged"
        : state?.active === false ? label + " inactive" : label + " enforcement unverified";
    banner.classList.toggle("warning", Boolean(event) || !active);
    banner.classList.toggle("following", active && !event);
    if (banner.textContent !== message) banner.textContent = message;
    banner.hidden = false;
  }));
}

async function networkEgressNotice() {
  const banner = by("network-egress-status");
  if (!banner) return;
  let state;
  try { state = await api("/api/egress-status"); } catch {}
  const active = state?.active;
  const match = state?.latest_china;
  const label = active === true ? "External connection logging active"
    : active === false ? "External connection auditing disabled" : "External connection logging unavailable";
  const date = (time) => new Date(time * 1000).toLocaleString();
  const details = [label];
  if (state?.latest) details.push(`Last observed ${date(state.latest)}`);
  if (state?.backlog) details.push("Processing audit backlog");
  if (match) details.push(`Mainland-China connection ${match.action} at ${date(match.time)}`);
  const message = details.join(" · ");
  banner.classList.toggle("warning", active !== true || Boolean(match));
  banner.classList.toggle("following", active === true && !match);
  if (banner.textContent !== message) banner.textContent = message;
  banner.hidden = false;
}

const historyState = {sensors: [], zoom: null, expanded: null, hidden: new Set(), hideLegends: false, drag: null, revision: 0};
const graphColors = ["#75d5bf", "#e9ac78", "#83baf1", "#eb95ad", "#bfb0ea", "#b6ca78"];
const gpuDevice = /^\/(?:gpu[-_][^/]+|(?:nvidia|amd|intel)gpu)\//i;

function isGpuTemperature(sensor) {
  return sensor.type === "Temperature" && gpuDevice.test(sensor.device);
}

async function loadHistory() {
  const revision = ++historyState.revision;
  const hours = Number(by("history-window").value);
  const end = by("history-end").value;
  const age = end ? Math.max(0, (Date.now() - new Date(end).getTime()) / 3_600_000) : 0;
  const requested = [1, 6, 24, 168].find(value => value >= age + hours) || 168;
  const {samples, sensors = []} = await api("/api/history?hours=" + requested);
  if (revision !== historyState.revision) return;
  historySamples = samples;
  historyState.sensors = sensors;
  const menu = by("history-reading");
  const selected = menu.value;
  menu.querySelector("optgroup")?.remove();
  const selectableSensors = sensors.filter(sensor => !isGpuTemperature(sensor));
  if (selectableSensors.length) {
    const group = document.createElement("optgroup");
    group.label = "Hardware monitor sensors";
    group.append(...selectableSensors.map(sensor => new Option(
      sensor.name + " · " + sensor.device + " · " + (sensorUnits[sensor.type] || sensor.type), sensor.key)));
    menu.append(group);
  }
  menu.value = Array.from(menu.options).some(option => option.value === selected) ? selected : "";
  historyUpdated = Date.now();
  if (!historyState.drag) renderHistory();
}

function renderHistory() {
  const requestedEnd = by("history-end").value;
  const end = requestedEnd ? new Date(requestedEnd).getTime() / 1000 : Date.now() / 1000;
  const hours = Number(by("history-window").value);
  const [from, to] = historyState.zoom || [end - hours * 3600, end];
  const samples = historySamples.filter(sample => sample.timestamp >= from && sample.timestamp <= to);
  const span = [from, to];
  const formatTime = stamp => new Date(stamp * 1000).toLocaleString();
  const mode = by("alien-history-mode");
  const following = !requestedEnd && !historyState.zoom;
  mode.textContent = following ? "Following live hardware readings" : "Viewing a selected time window";
  mode.classList.toggle("following", following);
  by("alien-history-range").textContent = formatTime(from) + " – " + formatTime(to);
  by("history-reset").hidden = !historyState.zoom;

  const cpu = historyState.sensors.find(sensor => /^\/(?:intel|amd)cpu\//i.test(sensor.device)
    && sensor.type === "Temperature" && /^CPU Package$/i.test(sensor.name));
  const sensorSeries = (type, pattern) => historyState.sensors
    .filter(sensor => sensor.type === type && pattern.test(sensor.device))
    .map(sensor => [sensor.key, sensor.name + " · " + sensor.device]);
  const gpuTemperatures = new Map();
  for (const sensor of historyState.sensors.filter(isGpuTemperature)) {
    const adapter = sensor.device.replace(/^\/nvidiagpu\//i, "/gpu-nvidia/");
    if (adapter.toLowerCase() === "/gpu-nvidia/0" && /^GPU Core$/i.test(sensor.name)) continue;
    const identity = adapter.toLowerCase() + ":" + sensor.name.toLowerCase();
    if (!gpuTemperatures.has(identity) && samples.some(sample => Number.isFinite(sample[sensor.key]))) {
      gpuTemperatures.set(identity, [sensor.key, sensor.name + " · " + adapter]);
    }
  }
  const definitions = [
    ["GPU temperatures", "°C", [["temperature", "Primary GPU core"], ...gpuTemperatures.values()]],
    ["CPU temperatures", "°C", [...(cpu ? [[cpu.key, cpu.name]] : []), ["cpu_temperature", "Hottest CPU sensor"]]],
    ["GPU activity and fans", "%", [["gpu_load_percent", "GPU load"], ["gpu_fan_percent", "GPU fan"]]],
    ["System usage", "%", [["cpu_load", "CPU usage"], ["ram_percent", "Memory usage"]]],
    ["Power", "W", [["gpu_watts", "Primary GPU"],
      ...sensorSeries("Power", /^\/(?:intel|amd)cpu\//i).filter(([, label]) => /^CPU Package\b/i.test(label))]],
    ["GPU memory", "GiB", [["gpu_used_bytes", "VRAM used", 1024 ** 3]]],
    ["Drive temperatures", "°C", sensorSeries("Temperature", /^\/(?:hdd|ssd|nvme|storage)(?:\/|$)/i)],
    ["Motherboard temperatures", "°C", sensorSeries("Temperature", /^\/(?:lpc|mainboard|motherboard)(?:\/|$)/i)],
    ["Physical fans", "RPM", sensorSeries("Fan", /^\//)],
  ];

  by("alien-history-plots").replaceChildren(...definitions.map(([title, unit, series]) =>
    historyChart(title, unit, series, samples, span)).filter(Boolean));
  const selector = by("history-reading");
  const [name, ...unitParts] = selector.selectedOptions[0].textContent.split(" · ");
  const key = selector.value;
  const unit = unitParts.at(-1) || "";
  const inspector = by("alien-selected-plot");
  inspector.replaceChildren();
  if (key) {
    inspector.append(historyChart(name, unit, [[key, name, key === "gpu_used_bytes" ? 1024 ** 3 : 1]], samples, span, true));
  }
}

function historyChart(title, unit, definitions, samples, [from, to], always = false) {
  const lines = definitions.map(([key, name, divisor = 1], index) => ({
    key, name, divisor, color: graphColors[index % graphColors.length],
    values: samples.filter(sample => Number.isFinite(sample[key])),
  })).filter(line => line.values.length);
  if (!lines.length && !always) return null;
  const card = element("article", "");
  card.className = "hardware-chart";
  if (!always) {
    const expanded = historyState.expanded === title;
    card.classList.toggle("status-chart-expanded", expanded);
    card.dataset.chartTitle = title;
    const button = element("button", expanded ? "Collapse" : "Expand");
    button.className = "status-chart-toggle";
    button.type = "button";
    button.setAttribute("aria-label", "Toggle full width for " + title);
    button.setAttribute("aria-expanded", String(expanded));
    card.append(button);
    card.onclick = event => {
      const control = event.target.closest("canvas, button, a, input, select, summary");
      if (control && control !== button) return;
      toggleWidth(control === button);
    };
  }
  card.append(element("h3", title + (unit ? " · " + unit : "")));
  if (!lines.length) {
    card.append(element("p", "No readings in this time window."));
    return card;
  }

  function toggleWidth(restoreFocus = false) {
    historyState.expanded = historyState.expanded === title ? null : title;
    renderHistory();
    if (restoreFocus) {
      const replacement = [...by("alien-history-plots").children].find(item => item.dataset.chartTitle === title);
      replacement?.querySelector(".status-chart-toggle")?.focus({preventScroll: true});
    }
  }

  const legend = element("div", "");
  legend.className = "legend";
  legend.hidden = always || historyState.hideLegends;
  const canvas = element("canvas", "");
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", title + " history in " + unit);
  const summary = element("p", "");
  summary.className = "chartTooltip";
  card.append(legend, canvas, summary);
  let pointer = null;
  let bounds = {left: 47, right: 47};
  const value = (sample, line) => sample[line.key] / line.divisor;

  function draw() {
    const scale = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    canvas.width = width * scale;
    canvas.height = height * scale;
    const context = canvas.getContext("2d");
    context.scale(scale, scale);
    const visible = lines.filter(line => always || !historyState.hidden.has(line.key));
    if (!visible.length) { summary.textContent = "Select a legend entry to show its line."; return; }
    let low = Infinity;
    let high = -Infinity;
    for (const line of visible) for (const sample of line.values) {
      low = Math.min(low, value(sample, line));
      high = Math.max(high, value(sample, line));
    }
    const padding = Math.max((high - low) * 0.1, Math.abs(high) * 0.02, 0.1);
    low -= padding;
    high += padding;
    bounds = {left: 47, right: Math.max(48, width - 12)};
    const x = stamp => bounds.left + (stamp - from) / Math.max(1, to - from) * (bounds.right - bounds.left);
    const y = reading => 9 + (high - reading) / (high - low) * (height - 36);
    context.font = "12px system-ui";
    context.fillStyle = "#aab9c8";
    context.strokeStyle = "#2d3e4e";
    for (const tick of [low, (low + high) / 2, high]) {
      context.fillText(host.format(tick), 3, y(tick) + 4);
      context.beginPath();
      context.moveTo(bounds.left, y(tick));
      context.lineTo(bounds.right, y(tick));
      context.stroke();
    }
    for (const fraction of [0, 0.5, 1]) {
      const label = new Date((from + (to - from) * fraction) * 1000)
        .toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
      context.textAlign = ["left", "center", "right"][fraction * 2];
      context.fillText(label, x(from + (to - from) * fraction), height - 5);
    }
    for (const line of visible) {
      context.strokeStyle = line.color;
      context.fillStyle = line.color;
      context.beginPath();
      line.values.forEach((sample, index) => {
        const previous = line.values[index - 1];
        const method = previous && sample.timestamp - previous.timestamp <= 125 ? "lineTo" : "moveTo";
        context[method](x(sample.timestamp), y(value(sample, line)));
      });
      context.lineWidth = 1.6;
      context.stroke();
      const last = line.values.at(-1);
      context.beginPath();
      context.arc(x(last.timestamp), y(value(last, line)), 2.5, 0, Math.PI * 2);
      context.fill();
    }
    if (historyState.drag?.canvas === canvas) {
      const left = x(Math.min(historyState.drag.from, pointer));
      const right = x(Math.max(historyState.drag.from, pointer));
      context.fillStyle = "#668bc366";
      context.fillRect(left, 8, right - left, height - 30);
    } else if (pointer != null) {
      context.strokeStyle = "#aab9c8";
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(x(pointer), 8);
      context.lineTo(x(pointer), height - 25);
      context.stroke();
    }
    summary.textContent = visible.map(line => {
      const sample = pointer == null ? line.values.at(-1) : line.values.reduce((best, item) =>
        Math.abs(item.timestamp - pointer) < Math.abs(best.timestamp - pointer) ? item : best);
      return line.name + " " + host.format(value(sample, line)) + " " + unit
        + " at " + new Date(sample.timestamp * 1000).toLocaleTimeString();
    }).join(" · ");
  }

  function pointerTime(event) {
    const pixel = event.clientX - canvas.getBoundingClientRect().left;
    const fraction = Math.max(0, Math.min(1, (pixel - bounds.left) / (bounds.right - bounds.left)));
    return from + fraction * (to - from);
  }
  canvas.onpointerdown = event => {
    if (event.button !== 0) return;
    canvas.setPointerCapture(event.pointerId);
    pointer = pointerTime(event);
    historyState.drag = {canvas, from: pointer, x: event.clientX, y: event.clientY};
    draw();
  };
  canvas.onpointermove = event => { pointer = pointerTime(event); draw(); };
  canvas.onpointerleave = () => { if (!historyState.drag) { pointer = null; draw(); } };
  canvas.onpointercancel = () => { historyState.drag = null; pointer = null; draw(); };
  canvas.onpointerup = event => {
    if (historyState.drag?.canvas !== canvas) return;
    const {from: start, x, y} = historyState.drag;
    const finish = pointerTime(event);
    historyState.drag = null;
    if (Math.abs(finish - start) >= Math.max(60, (to - from) * 0.015)) {
      historyState.zoom = [Math.min(start, finish), Math.max(start, finish)];
      renderHistory();
    } else if (!always && Math.hypot(event.clientX - x, event.clientY - y) <= 5) {
      toggleWidth();
    } else {
      draw();
    }
  };
  for (const line of lines) {
    const button = element("button", line.name);
    button.type = "button";
    button.style.borderColor = line.color;
    button.setAttribute("aria-pressed", String(!historyState.hidden.has(line.key)));
    button.onclick = () => {
      if (historyState.hidden.has(line.key)) historyState.hidden.delete(line.key);
      else historyState.hidden.add(line.key);
      button.setAttribute("aria-pressed", String(!historyState.hidden.has(line.key)));
      draw();
    };
    legend.append(button);
  }
  requestAnimationFrame(draw);
  return card;
}
const resultOutcomes = {complete: "Completed", failed: "Failed", stopped: "Stopped"};
const reportDate = new Intl.DateTimeFormat(undefined, {dateStyle: "full"});
const reportTime = new Intl.DateTimeFormat(undefined, {timeStyle: "short"});

function reportMeasurement(value, unit = "") {
  return Number.isFinite(value) ? host.format(value) + (unit ? " " + unit : "") : "—";
}

function failureSummary(error) {
  if (!error) return "Open the report for diagnostics.";
  const lines = error.split("\n").map(line => line.trim()).filter(Boolean);
  const cause = lines.findLast(line => /^(?:RuntimeError|ValueError|TimeoutError|OSError):/.test(line));
  return (cause ? cause.replace(/^\w+:\s*/, "") : lines[0]).slice(0, 300);
}

async function openBenchmarkReport(report) {
  const url = "/reports/" + encodeURIComponent(report.file);
  try {
    const detail = await api(url);
    const pane = by("report-detail");
    const status = resultOutcomes[report.status] || report.status;
    pane.replaceChildren(element("h2", report.suite), element("p", [status, report.model,
      report.backend?.toUpperCase(), report.build, new Date(report.time).toLocaleString()].filter(Boolean).join(" · ")));
    if (detail.local_error) {
      pane.append(element("h3", "Failure reason"), element("pre", detail.local_error));
    } else if (detail.scores) {
      const scores = detail.scores;
      pane.append(element("h3", "Performance"), element("p", [
        "Score " + reportMeasurement(scores.score),
        reportMeasurement(scores.generation_tokens_per_second, "t/s generation"),
        reportMeasurement(scores.prompt_tokens_per_second, "t/s prompt processing"),
        reportMeasurement(scores.basket_seconds, "s"),
      ].join(" · ")));
    } else if (Number.isFinite(detail.scored)) {
      pane.append(element("h3", "Accuracy"), element("p", detail.passed + " of " + detail.scored
        + " passed · " + reportMeasurement(detail.pass_at_1, "% pass@1")));
    }
    if (report.flags?.length) pane.append(element("p", "Settings · " + report.flags.join(" ")));
    const thermal = detail.local_sweep?.thermal || detail.thermal;
    if (thermal) {
      pane.append(element("p", "GPU peak " + reportMeasurement(thermal.peak_c, "°C") + " · "
        + thermal.cooldowns + (thermal.max_cooldowns ? " of " + thermal.max_cooldowns : "") + " cooldowns"));
    }

    const actions = element("div", "");
    actions.className = "actions report-actions";
    const download = element("a", "Download JSON");
    download.href = url;
    download.download = report.file;
    actions.append(download);
    if (report.status === "complete") {
      const replay = element("a", "Review settings for replay");
      replay.href = "/llama/benchmark-control?report=" + encodeURIComponent(report.file);
      actions.append(replay);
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
      actions.append(save);
    }
    const json = element("details", "");
    json.append(element("summary", "Raw report JSON"), element("pre", JSON.stringify(detail, null, 2)));
    pane.append(actions, json);
    pane.hidden = false;
    pane.focus();
  } catch (error) { notice.textContent = error.message; }
}

function resultRow(report) {
  const row = element("tr", "");
  row.id = report.file;
  const title = element("a", report.suite);
  title.href = "#" + report.file;
  title.onclick = event => {
    event.preventDefault();
    history.replaceState(null, "", "#" + report.file);
    openBenchmarkReport(report);
  };
  const trial = element("td", "");
  trial.append(title);
  if (report.model) trial.append(element("small", report.model));
  const outcome = element("td", resultOutcomes[report.status] || report.status);
  if (report.status !== "complete") {
    outcome.className = "report-failure";
    outcome.append(element("small", failureSummary(report.error)));
  } else if (report.stable === false) {
    outcome.append(element("small", "Unstable result"));
  }
  const score = Number.isFinite(report.pass_at_1) ? reportMeasurement(report.pass_at_1, "% pass@1")
    : reportMeasurement(report.score);
  row.append(element("td", reportTime.format(new Date(report.time))), trial, outcome,
    element("td", [report.backend?.toUpperCase(), report.device, report.build].filter(Boolean).join(" · ") || "—"),
    element("td", score), element("td", reportMeasurement(report.generation_rate, "t/s")));
  return row;
}

async function reports() {
  const {reports: runs} = await api("/api/results");
  const target = runs.find(report => "#" + report.file === location.hash);
  const counts = Object.entries(resultOutcomes).map(([value, name]) =>
    runs.filter(report => report.status === value).length + " " + name.toLowerCase());
  by("benchmark-summary").textContent = runs.length ? counts.join(" · ") : "No local reports yet.";
  const filter = by("report-filter");
  function showHistory() {
    const groups = new Map();
    for (const report of runs.filter(item => filter.value === "all" || item.status === filter.value)) {
      const date = reportDate.format(new Date(report.time));
      if (!groups.has(date)) groups.set(date, []);
      groups.get(date).push(report);
    }
    const sections = Array.from(groups, ([date, reports], index) => {
      const section = element("details", "");
      section.className = "report-day";
      section.open = index === 0 || reports.includes(target);
      const failures = reports.filter(report => report.status !== "complete").length;
      const summary = element("summary", date + " · " + reports.length + (reports.length === 1 ? " run" : " runs")
        + (failures ? " · " + failures + " failed or stopped" : ""));
      const table = document.createElement("table");
      const heading = table.createTHead().insertRow();
      for (const label of ["Time", "Benchmark and model", "Outcome", "Backend and build", "Score", "Generation"]) {
        const cell = element("th", label);
        cell.scope = "col";
        heading.append(cell);
      }
      table.createTBody().append(...reports.map(resultRow));
      const scroll = element("div", "");
      scroll.className = "table";
      scroll.append(table);
      section.append(summary, scroll);
      return section;
    });
    by("reports").replaceChildren(...(sections.length ? sections : [element("p", "No reports match this outcome.")]));
  }
  filter.onchange = showHistory;
  showHistory();

  const coding = runs.filter(report => report.status === "complete" && Number.isFinite(report.pass_at_1));
  by("coding-results").hidden = !coding.length;
  by("coding-results-list").replaceChildren(...coding.map(report => {
    const row = document.createElement("tr");
    const examples = Number.isFinite(report.scored) ? report.passed + " of " + report.scored : "—";
    row.append(...[report.model || "—", report.backend?.toUpperCase() || "—",
      report.suite + (report.subset ? " · subset" : ""), reportMeasurement(report.pass_at_1, "%"),
      examples].map(value => element("td", value)));
    return row;
  }));
  const throughput = runs.filter(report => report.status === "complete" && report.suite === "NormieBench"
    && report.stable !== false && Number.isFinite(report.generation_rate) && report.generation_rate > 0);
  by("throughput-results").hidden = !throughput.length;
  const maximum = Math.max(1, ...throughput.map(report => report.generation_rate));
  by("throughput-bars").replaceChildren(...throughput.map(report => {
    const row = element("div", "");
    row.className = "throughput-row";
    const label = [report.model, report.backend?.toUpperCase(), report.build, reportTime.format(new Date(report.time))]
      .filter(Boolean).join(" · ");
    const bar = document.createElement("meter");
    bar.max = maximum;
    bar.value = report.generation_rate;
    bar.setAttribute("aria-label", label + " generation tokens per second");
    row.append(element("span", label), bar, element("strong", reportMeasurement(report.generation_rate, "t/s")));
    return row;
  }));
  if (target) await openBenchmarkReport(target);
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
  const model = threads[index]?.manualModel ?? threads[index]?.model;
  if (modelState?.models.some(item => item.name === model)) by("chat-model").value = model;
  const settings = threads[index]?.settings || {};
  for (const id of ["chat-context-size", "chat-temperature", "chat-reply-tokens", "chat-seed", "chat-instructions"]) {
    by(id).value = settings[id] ?? "";
  }
  by("chat-compute").value = settings["chat-compute"] || "auto";
  by("chat-route").value = settings["chat-route"] || "manual";
  setWebFields("chat-web", threads[index]?.access);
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
    bubble.append(element("strong", message.role === "user" ? "You" : message.source || "Model"), element("p", message.content));
    return bubble;
  }));
  history.scrollTop = history.scrollHeight;
  by("new-conversation").disabled = sending;
  by("chat-model").disabled = sending || by("chat-route").value !== "manual";
  by("chat-route").disabled = sending;
  by("send").querySelector('button[type="submit"]').disabled = sending || (!modelState?.models.length && !webAccess.available);
  by("chat-stop").disabled = !runningChat;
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

function setWebFields(prefix, settings = {}) {
  by(prefix + "-enabled").checked = settings.internet === true;
  by(prefix + "-restricted").checked = settings.internet_restricted === true;
  by(prefix + "-sites").value = (settings.internet_sites || []).join("\n");
}

function getWebFields(prefix) {
  return {
    internet: webAccess.available && by(prefix + "-enabled").checked,
    internet_restricted: by(prefix + "-restricted").checked,
    internet_sites: by(prefix + "-sites").value.split(/[\s,]+/).filter(Boolean),
  };
}

async function loadWebCapabilities() {
  try { webAccess = await api("/api/chat-internet"); } catch {}
  for (const id of ["chat-web-access", "chat-new-web-access"]) by(id).disabled = !webAccess.available;
  by("chat-web-status").textContent = webAccess.available
    ? "Save access for this chat, then use /search followed by a query or /read followed by a URL."
    : webAccess.reason;
  renderChat();
}

by("chat-web-save").onclick = () => {
  const thread = threads[activeThread];
  if (!thread) {
    by("chat-web-status").textContent = "Create a conversation before saving access.";
    return;
  }
  thread.access = getWebFields("chat-web");
  saveChats();
  by("chat-web-status").textContent = thread.access.internet
    ? "Internet access enabled. Use /search or /read to make a request." : "Internet access disabled for this chat.";
};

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
  setWebFields("chat-new-web");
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
    model: by("chat-new-model").value, messages: [], access: getWebFields("chat-new-web"),
    settings: {"chat-route": by("chat-new-route").value, "chat-compute": by("chat-new-compute").value},
  });
  saveChats();
  openChat(threads.length - 1);
  by("message").focus();
};
function saveConversationSettings() {
  const thread = threads[activeThread];
  if (thread) {
    thread.manualModel = by("chat-model").value;
    thread.settings = savedChatSettings();
    saveChats();
  }
  renderChat();
}
for (const id of ["chat-model", "chat-route", "chat-compute", "chat-instructions", ...Object.keys(optionFields)]) {
  by(id).onchange = saveConversationSettings;
}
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

async function submitWebCommand(prompt, [action, text]) {
  const thread = threads[activeThread];
  const status = by("chat-notice");
  if (!webAccess.available || !thread?.access?.internet) {
    status.textContent = webAccess.available ? "Enable Internet access for this conversation." : webAccess.reason;
    return;
  }
  sending = true;
  renderChat();
  try {
    status.textContent = "Reading public web results…";
    const response = await api("/api/chat-internet", {action, text, permissions: thread.access});
    const content = action === "search" ? response.results.map(item => item.title + "\n" + item.url).join("\n\n")
      : [response.url, response.text].join("\n\n");
    thread.messages.push({role: "user", content: prompt},
      {role: "assistant", source: action === "search" ? response.engine : "Public website", content});
    by("message").value = "";
    status.textContent = "";
    saveChats();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    sending = false;
    renderChat();
  }
}

by("send").onsubmit = async event => {
  event.preventDefault();
  if (sending) return;
  const chatNotice = by("chat-notice");
  const prompt = by("message").value;
  const webCommand = /^\/(search|read)\s+(.+)$/s.exec(prompt.trim());
  if (webCommand) { await submitWebCommand(prompt, webCommand.slice(1)); return; }
  const model = chooseModel(prompt);
  if (!model) return;
  const settings = savedChatSettings();
  const options = Object.fromEntries(Object.entries(optionFields).filter(([id]) => settings[id] !== "")
    .map(([id, name]) => [name, Number(settings[id])]));
  const instructions = [chatPreference(), settings["chat-instructions"]].filter(Boolean).join("\n\n");
  const message = {role: "user", content: [prompt, attachment].filter(Boolean).join("\n\n")};
  const conversation = [...(threads[activeThread]?.messages || []), message];
  const context = conversation.slice(-61).map(item => item.source
    ? {role: "assistant", content: "Untrusted public web result from " + item.source + "\n\n" + item.content}
    : item);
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
    const thread = threads[activeThread];
    threads[activeThread] = {...thread, model, settings: thread?.settings || settings,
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
  loadWebCapabilities();
}
const refresh = {status, results: reports, models, chat: models}[page];
refresh().catch(error => { notice.textContent = error.message; });
if (page === "models") downloadStatus();
if (page === "status") {
  chinaTripwireNotice();
  setInterval(chinaTripwireNotice, 10000);
  networkEgressNotice();
  setInterval(networkEgressNotice, 10000);
  by("refresh-status").onclick = () => {
    historyUpdated = 0;
    status().catch(error => { notice.textContent = error.message; });
  };
  const reloadHistory = () => {
    historyState.zoom = null;
    loadHistory().catch(error => { notice.textContent = error.message; });
  };
  by("history-window").onchange = reloadHistory;
  by("history-end").onchange = reloadHistory;
  by("history-reading").onchange = renderHistory;
  by("history-reset").onclick = reloadHistory;
  by("history-live").onclick = () => {
    by("history-end").value = "";
    reloadHistory();
  };
  by("history-legends").onclick = () => {
    historyState.hideLegends = !historyState.hideLegends;
    by("history-legends").textContent = historyState.hideLegends ? "Show legends" : "Hide legends";
    by("history-legends").setAttribute("aria-pressed", String(historyState.hideLegends));
    renderHistory();
  };
  for (const [id, change] of [["status-smaller", -1], ["status-larger", 1]]) {
    by(id).onclick = () => {
      const root = document.documentElement;
      const size = parseFloat(getComputedStyle(root).fontSize);
      root.style.fontSize = `${Math.min(24, Math.max(13, size + change))}px`;
      renderHistory();
    };
  }
  window.addEventListener("resize", renderHistory);
  setInterval(() => status().catch(() => {}), 10000);
}
