"use strict";

const halDateFormat = new Intl.DateTimeFormat("en-US", {
  timeZone:"America/Denver", year:"numeric", month:"2-digit", day:"2-digit",
});

function halBenchmarkDay(value) {
  if (!value) return "";
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = Object.fromEntries(halDateFormat.formatToParts(date).map(part=>[part.type,part.value]));
  return [parts.year,parts.month,parts.day].join("-");
}

function halBenchmarkDateGroups(container, items, timestamp, render, deepLink) {
  const previous = new Map(Array.from(container.children)
    .filter(child=>Object.hasOwn(child.dataset,"benchmarkDay"))
    .map(child=>[child.dataset.benchmarkDay,child.open]));
  const days = new Map();
  for (const item of items) {
    const day = halBenchmarkDay(timestamp(item));
    if (!days.has(day)) days.set(day,[]);
    days.get(day).push(item);
  }
  const today = halBenchmarkDay(new Date());
  container.replaceChildren(...Array.from(days).sort(([a],[b])=>b.localeCompare(a)).map(([day,rows])=>{
    const group = document.createElement("details");
    group.dataset.benchmarkDay = day;
    group.open = rows.includes(deepLink) || (previous.get(day) ?? day===today);
    const summary = document.createElement("summary");
    const [year,month,date] = day.split("-");
    summary.textContent = (day ? [month,date,year].join("-") : "Undated")+" ("+rows.length+")";
    group.append(summary,...render(rows));
    return group;
  }));
}

function pairedCampaign(data) {
  const root = byId("pairedCampaign");
  if (!root || !data) return;
  root.replaceChildren(
    text("h2", "Two one-hour model pairs"),
    text("p", data.status || "Preparing"),
  );
  for (const row of data.rows || []) {
    const coverage = Object.entries(row.coverage || {})
      .map(
        ([kind, v]) =>
          kind + ": " + v.completed + "/" + v.total + " completed, " + v.correct + " correct",
      )
      .join(" · ");
    root.append(
      text("h3", row.gpu + " · " + row.model + " · " + row.status),
      text(
        "p",
        (row.completed_requests || 0) +
          " completed requests · " +
          (Number.isFinite(row.rate)
            ? row.rate.toFixed(2) + " tokens/sec"
            : "Speed sample pending"),
      ),
      text("p", coverage),
    );
    if (row.errors?.length) root.append(text("p", row.errors.join(" · ")));
  }
  if (data.fan_summary) {
    const f = data.fan_summary;
    root.append(
      text(
        "p",
        "Physical cooling: " +
          (f.gpu_hot ? "GPU heat/cooldown policy" : "Temperature ramp policy") +
          " · Front full-speed command: " +
          f.front_full_commanded,
      ),
    );
    for (const g of f.gpus || [])
      root.append(
        text(
          "p",
          g.pci +
            " · GPU " +
            g.pkg_c +
            "°C · VRAM " +
            g.vram_c +
            "°C · " +
            g.rpm +
            " RPM · Duty " +
            (g.mode === 0 ? "100" : Math.round((g.pwm * 100) / 255)) +
            "%",
        ),
      );
  }
  root.append(
    text(
      "p",
      "GPU0 DeepSeek / GPU1 Qwen3.5 for1hour, then GPU0 Gemma4 / GPU1 GLM for1hour. Progress is local; no AI polling. Full records and downloadable JSON are in Saved runs below.",
    ),
  );
}
function offloadCampaign(data) {
  const root = byId("offloadCampaign");
  if (!root || !data) return;
  root.replaceChildren(
    text("h2", "Cogito · both GPUs + RAM + NVMe"),
    text("p", data.status || "Preparing local timed campaign."),
  );
  if (data.total && data.bytes)
    root.append(
      text(
        "p",
        "70B FP16 download: " +
          (data.bytes / 1e9).toFixed(1) +
          " / " +
          (data.total / 1e9).toFixed(1) +
          " GB",
      ),
    );
  root.append(
    text(
      "p",
      "3B/32B baselines, then complete70B FP16. Benchmark token counts are timing samples, not chat limits. Ongoing paging requires NVMe reads after the first generated token. Detailed measurements and JSON download are also in Saved runs below.",
    ),
  );
  const table = document.createElement("table");
  table.className = "fanTable";
  const head = document.createElement("tr");
  for (const value of [
    "Model / setup",
    "Tokens/sec",
    "Load sec",
    "First token sec",
    "Peak RAM GiB",
    "Decode NVMe GB",
    "Major faults",
    "Result",
  ])
    head.append(text("th", value));
  table.append(head);
  const number = (v, n = 2) => (Number.isFinite(v) ? v.toFixed(n) : "—");
  for (const row of data.rows || []) {
    const tr = document.createElement("tr");
    for (const value of [
      row.model + " · " + row.gpu,
      number(row.rate),
      number(row.load_seconds),
      number(row.ttft_seconds),
      number(row.memory_peak_bytes / 1073741824),
      number(row.decode_nvme_read_bytes / 1e9),
      row.decode_major_faults ?? "—",
      row.error || (row.ongoing_paging_proven ? "NVMe paging measured" : row.status),
    ])
      tr.append(text("td", value));
    table.append(tr);
  }
  const scroll = document.createElement("div");
  scroll.className = "tableScroll";
  scroll.append(table);
  root.append(scroll);
}
const byId = (id) => document.getElementById(id),
  svgNS = "http://www.w3.org/2000/svg";
const signedInResults = location.pathname === "/llama/benchmark-results";
let previous = "";
function text(tag, value) {
  const el = document.createElement(tag);
  el.textContent = value;
  return el;
}
function bars(container, rows) {
  const root = byId(container);
  root.replaceChildren();
  rows = rows.filter((r) => Number.isFinite(r.rate)).sort((a, b) => b.rate - a.rate);
  const max = Math.max(1, ...rows.map((r) => r.rate));
  for (const r of rows) {
    const row = document.createElement("div");
    row.className = "benchmarkBar";
    const label = document.createElement("div");
    label.append(
      text("strong", r.model),
      text("small", r.gpu + " · " + r.backend),
      text("small", r.settings),
    );
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("role", "img");
    svg.setAttribute(
      "aria-label",
      r.model + ", " + r.gpu + ", " + r.rate.toFixed(2) + " tokens per second",
    );
    svg.setAttribute("viewBox", "0 0 100 16");
    svg.setAttribute("preserveAspectRatio", "none");
    for (const [width, cls] of [
      [100, "track"],
      [
        (r.rate / max) * 100,
        r.status === "reference" ? "reference" : r.backend === "SYCL" ? "sycl" : "vulkan",
      ],
    ]) {
      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("width", width);
      rect.setAttribute("height", "16");
      rect.setAttribute("rx", "2");
      rect.setAttribute("class", cls);
      svg.append(rect);
    }
    const rate = text("div", r.rate.toFixed(2));
    rate.className = "benchmarkRate";
    row.append(label, svg, rate);
    root.append(row);
  }
}
function currentComparison(data) {
  const models = new Map();
  for (const r of data.rows.filter((r) => r.campaign === "expanded-20261113")) {
    if (!models.has(r.model))
      models.set(r.model, { model: r.model, single: null, pair: null, status: [] });
    const m = models.get(r.model);
    if (Number.isFinite(r.rate)) {
      if (r.gpu.startsWith("Both")) m.pair = r.rate;
      else m.single = Math.max(m.single || 0, r.rate);
    }
    if (r.error) m.status.push(r.gpu + ": " + r.error);
  }
  for (const q of (data.accuracy || []).filter((q) => q.campaign === "expanded-20261113")) {
    if (!models.has(q.model)) continue;
    const m = models.get(q.model),
      key = q.benchmark.startsWith("MBPP")
        ? "coding"
        : q.benchmark.startsWith("GSM8K")
          ? "reasoning"
          : q.benchmark.startsWith("HAL tool")
            ? "tools"
            : "overall";
    m[key] = q;
  }
  const root = byId("currentRows");
  root.replaceChildren();
  for (const m of [...models.values()].sort(
    (a, b) =>
      (b.overall?.score ?? -1) - (a.overall?.score ?? -1) || (b.single || 0) - (a.single || 0),
  )) {
    const tr = document.createElement("tr"),
      rate = (v) => (Number.isFinite(v) ? v.toFixed(2) : "Pending"),
      score = (q) => (q && Number.isFinite(q.score) ? (q.score * 100).toFixed(1) + "%" : "Pending");
    for (const v of [
      m.model,
      rate(m.single),
      rate(m.pair),
      score(m.coding),
      score(m.reasoning),
      score(m.tools),
      score(m.overall),
      m.status.join("; ") ||
        (m.overall ? "Accuracy complete; speed tests recorded as available" : "Running"),
    ])
      tr.append(text("td", v));
    root.append(tr);
  }
}
function render(data) {
  pairedCampaign(data.paired_campaign);
  offloadCampaign(data.offload_campaign);
  currentComparison(data);
  bars(
    "singleBars",
    data.rows.filter((r) => r.streams === 1),
  );
  bars(
    "parallelBars",
    data.rows.filter((r) => r.streams > 1),
  );
  const archiveDates = new Map((data.history || []).flatMap(
    run => run.rows.map(row => [row.id, run.recorded_at])
  ));
  halBenchmarkDateGroups(byId("trialRows"), data.rows,
    row => row.recorded_at || row.started_at || archiveDates.get(row.id), rows => {
    const scroll = document.createElement("div");
    scroll.className = "tableScroll";
    const table = document.createElement("table");
    table.className = "fanTable";
    const headings = document.createElement("tr");
    for (const header of ["Model","GPU","Engine / settings","Streams","Tokens/sec","Result"]) {
      headings.append(text("th", header));
    }
    const thead = document.createElement("thead");
    thead.append(headings);
    const tbody = document.createElement("tbody");
    for (const r of rows) {
      const tr = document.createElement("tr");
      let value = Number.isFinite(r.rate) ? r.rate.toFixed(2) : "—";
      let result = failureReason(r) ? "Failure: " + failureReason(r) : r.status;
      if (r.trials?.length)
        result +=
          " · repeats: " +
          r.trials
            .filter(Number.isFinite)
            .map((x) => x.toFixed(2))
            .join(", ");
      for (const v of [
        r.model,
        r.gpu,
        r.backend + " · " + r.settings,
        String(r.streams),
        value,
        result,
      ])
        tr.append(text("td", v));
      if (r.status === "failed") tr.className = "failed";
      tbody.append(tr);
    }
    table.append(thead, tbody);
    scroll.append(table);
    return [scroll];
  });
  const accuracy = byId("accuracyRows");
  accuracy.replaceChildren();
  for (const r of data.accuracy) {
    const tr = document.createElement("tr");
    for (const v of [
      r.model,
      r.gpu,
      r.benchmark,
      Number.isFinite(r.score) ? (r.score * 100).toFixed(1) + "%" : r.error || "Pending",
      String(r.examples ?? "—"),
      r.settings || "",
    ])
      tr.append(text("td", v));
    accuracy.append(tr);
  }
  const changes = byId("changeRows");
  changes.replaceChildren();
  for (const c of data.changes || []) {
    changes.append(
      text("h3", c.title + " · " + c.status),
      text("p", new Date(c.time).toLocaleString() + " · " + c.notes),
    );
  }
  renderHistory(data.history || []);
  byId("benchmarkActivity").textContent = data.activity.message || "";
}
let historySignature = "";
function failureReason(item) {
  const reasons = [item?.error, ...(Array.isArray(item?.errors) ? item.errors : [])].filter(
    (value) => typeof value === "string" && value.trim(),
  );
  return [...new Set(reasons)].join(" · ");
}
function cooldownDetails(step) {
  if (!step?.target_c && !step?.file?.includes("cooldown")) return "";
  const temps = (value) => {
    if (!value) return "unrecorded";
    const pair = (prefix) =>
      ["pkg_c", "vram_c"]
        .map((k) => (Number.isFinite(value[prefix + k]) ? value[prefix + k] + "°C" : "unrecorded"))
        .join(" core / ") + " VRAM";
    return Object.hasOwn(value, "b65_pkg_c")
      ? "B65 " + pair("b65_") + " · R9700 " + pair("r9700_")
      : pair("");
  };
  const seconds = step.cooldown_elapsed_seconds;
  const minutes = Number.isFinite(seconds) ? Math.floor(seconds / 60) : null;
  const elapsed =
    minutes === null ? "unrecorded" : minutes + "m " + (seconds % 60).toFixed(1) + "s";
  return (
    "Elapsed " +
    elapsed +
    " · Start " +
    temps(step.starting_temperatures_c) +
    " · End " +
    temps(step.ending_temperatures_c) +
    " · Target " +
    temps(step.target_c)
  );
}
function renderHistory(runs) {
  const signature = JSON.stringify(runs);
  if (signature === historySignature) return;
  const history = byId("historyRows");
  const expanded = new Set(
    Array.from(history.querySelectorAll('[data-run-key]'))
      .filter((box) => box.open)
      .map((box) => box.dataset.runKey),
  );
  const boxes = new Map();
  for (const run of runs) {
    const key = run.id || JSON.stringify([run.recorded_at, run.campaign]);
    const box = document.createElement("details");
    box.dataset.runKey = key;
    box.open = expanded.has(key);
    box.append(
      text(
        "summary",
        new Date(run.recorded_at).toLocaleString() +
          " · " +
          run.campaign +
          " · " +
          run.rows.length +
          " configurations",
      ),
    );
    const overlaps = run.queue_step?.overlapping_benchmarks || [];
    if (overlaps.length)
      box.append(
        text("p", "Overlapping benchmark " + overlaps.join(", ") + " · shared case cooling"),
      );
    const diagnosis = run.failure_diagnostic;
    const reason = diagnosis?.detail || failureReason(run.queue_step) || failureReason(run);
    if (reason) {
      const line = text(
        "p",
        "Failure reason — " + (diagnosis?.category ? diagnosis.category + " · " : "") + reason,
      );
      line.className = "failed";
      box.append(line);
      if (diagnosis?.evidence) {
        const e = diagnosis.evidence;
        const observed = [
          e.pci,
          e.core_c == null ? null : e.core_c + "°C core",
          e.vram_c == null ? null : e.vram_c + "°C VRAM",
          e.fan_rpm == null ? null : e.fan_rpm + " RPM",
          e.controller_error,
        ].filter(Boolean);
        if (observed.length) box.append(text("p", "Stop reading · " + observed.join(" · ")));
      }
    }
    if (
      run.queue_step &&
      ["complete", "failed", "interrupted", "terminated"].includes(run.queue_step.status)
    ) {
      const verb = run.queue_step.status === "complete" ? "Rerun" : "Retry";
      const kind = (run.rows || []).length ? "benchmark" : "cooldown";
      const replay = text("button", verb + " " + kind);
      replay.type = "button";
      replay.onclick = () =>
        location.assign(
          "https://192.0.2.10:8443/llama/benchmark-control?replay=" + encodeURIComponent(run.id),
        );
      box.append(replay);
    }
    const download = text("button", "Download this record (JSON)");
    download.onclick = () => {
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(run, null, 2)], { type: "application/json" }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = run.id + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    };
    box.append(download);
    for (const note of run.notes || []) box.append(text("p", note));
    box.append(
      text("h3", "Models and hardware"),
      text("pre", JSON.stringify({ models: run.models, hardware: run.hardware }, null, 2)),
      text("h3", "Software versions"),
      text("pre", JSON.stringify(run.versions, null, 2)),
    );
    const table = document.createElement("table");
    table.className = "fanTable";
    const head = document.createElement("tr");
    for (const value of ["Model", "GPU / engine", "Streams", "Tokens/sec", "Notes"])
      head.append(text("th", value));
    table.append(head);
    for (const r of run.rows) {
      const tr = document.createElement("tr");
      for (const value of [
        r.model,
        r.gpu + " / " + r.backend,
        r.streams,
        Number.isFinite(r.rate) ? r.rate.toFixed(2) : "—",
        failureReason(r) ? "Failure: " + failureReason(r) : r.settings,
      ])
        tr.append(text("td", value));
      table.append(tr);
    }
    const scroll = document.createElement("div");
    scroll.className = "tableScroll";
    scroll.append(table);
    box.append(scroll);
    for (const row of run.rows) {
      if (!row.speed_summary) continue;
      const fmt = (v) => (Number.isFinite(v) ? v.toFixed(2) : "—");
      box.append(
        text("h3", "Fixed-work measurements"),
        text(
          "p",
          "Suite " +
            fmt(row.suite_seconds) +
            " s · load " +
            fmt(row.load_seconds) +
            " s · peak host RAM " +
            fmt(row.peak_host_ram_gib) +
            " GiB",
        ),
      );
      for (const [scenario, stats] of Object.entries(row.speed_summary)) {
        const speed = stats.generation_tokens_per_second || {},
          first = stats.first_token_seconds || {};
        box.append(
          text(
            "p",
            scenario +
              " · " +
              fmt(speed.median) +
              " median tok/s · " +
              fmt(speed.mean) +
              " mean · " +
              fmt(speed.max) +
              " peak · " +
              fmt(first.median) +
              " s median first token · " +
              (speed.count || 0) +
              "/" +
              stats.expected_samples +
              " samples",
          ),
        );
      }
      const t = row.telemetry_summary || {};
      box.append(
        text(
          "p",
          "Peak core / VRAM " +
            fmt(t.package_c?.max) +
            " / " +
            fmt(t.vram_c?.max) +
            " °C · mean sampled GPU power " +
            fmt(t.gpu_watts?.mean) +
            " W",
        ),
      );
    }

    const cooling = cooldownDetails(run.queue_step);
    if (cooling) box.append(text("h3", "Cooldown"), text("p", cooling));
    for (const row of run.rows || []) {
      if (row.cooldown_temperatures_c && !cooling) {
        box.append(
          text(
            "p",
            row.model +
              " · " +
              cooldownDetails({
                target_c: row.starting_temperatures_c,
                ending_temperatures_c: row.cooldown_temperatures_c,
                starting_temperatures_c: row.cooldown_starting_temperatures_c,
                cooldown_elapsed_seconds: row.cooldown_elapsed_seconds,
              }),
          ),
        );
      }
    }
    if (run.accuracy?.length) {
      box.append(text("h3", "Accuracy benchmarks"));
      for (const q of run.accuracy)
        box.append(
          text(
            "p",
            q.model +
              " · " +
              q.gpu +
              " · " +
              q.benchmark +
              " · " +
              (Number.isFinite(q.score) ? (q.score * 100).toFixed(1) + "%" : q.error) +
              " · " +
              q.settings,
          ),
        );
    }
    for (const name of run.local_reports || []) {
      if (!/^normiebench-\d{8}T\d{6}Z-[0-9a-f]{10}\.json$/.test(name)) continue;
      const link = text("a", "Open local benchmark report");
      link.href = (signedInResults ? "" : "https://" + location.hostname + ":8443")
        + "/llama/benchmark-results#" + name;
      box.append(link);
    }
    boxes.set(run, box);
  }
  halBenchmarkDateGroups(history, runs, run => run.recorded_at, group => group.map(run => boxes.get(run)));
  historySignature = signature;
}
async function refresh() {
  try {
    const r = await fetch(signedInResults ? "/llama/benchmark-results/api" : "/api/benchmarks", {
      cache: "no-store",
    });
    if (!r.ok) throw Error();
    const d = await r.json();
    const signature =
      JSON.stringify(d.rows) +
      JSON.stringify(d.accuracy) +
      JSON.stringify(d.activity) +
      JSON.stringify(d.history) +
      JSON.stringify(d.changes) +
      JSON.stringify(d.offload_campaign) +
      JSON.stringify(d.paired_campaign);
    if (signature !== previous) {
      render(d);
      previous = signature;
    }
    byId("benchmarkStatus").textContent =
      "Live · " +
      d.rows.filter((r) => r.status === "measured").length +
      " measured configurations · last result " +
      new Date(d.last_result * 1000).toLocaleString() +
      " · checked " +
      new Date().toLocaleTimeString();
  } catch {
    byId("benchmarkStatus").textContent = "Unable to load results. Retrying in five seconds.";
  }
}
refresh();
setInterval(refresh, 5000);

(() => {
"use strict";

const note = document.getElementById("normiebench-report-note");
const files = document.getElementById("normiebench-report-files");
if (!note || !files || location.pathname !== "/llama/benchmark-results") return;

const panel = document.createElement("article");
panel.hidden = true;
panel.tabIndex = -1;
files.after(panel);
const unavailable = "Unavailable in this report";
const number = (value, places = 2) => Number.isFinite(value) ? value.toLocaleString(undefined, {
  maximumFractionDigits: places,
}) : null;
const measured = (value, unit) => number(value) === null ? null : number(value) + " " + unit;
const qwenTiers = [
  ["1.5B", 1.12e9, 28672], ["3B", 2.10e9, 36864], ["7B", 4.683e9, 57344],
  ["14B", 8.99e9, 196608], ["32B", 19.85e9, 262144],
];

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function section(title, values) {
  const area = node("section");
  const list = node("dl");
  for (const [label, value] of values) list.append(node("dt", label), node("dd", value ?? unavailable));
  area.append(node("h3", title), list);
  return area;
}

function download(name, bytes) {
  const address = URL.createObjectURL(new Blob([bytes], {type:"application/json"}));
  const anchor = node("a");
  anchor.href = address;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(address), 1000);
}

function button(label, action) {
  const element = node("button", label);
  element.type = "button";
  element.onclick = action;
  return element;
}

function render(name, report, preview) {
  const plan = report.plan ?? {};
  const hw = report.hardware ?? {};
  const score = report.scores;
  const run = report.workloads?.[0] ?? {};
  const generation = report.workloads?.find(row => row.n_prompt === 0 && row.n_gen === 128) ?? {};
  const model = report.model ?? generation.model_type ?? plan.model_files?.[0]?.filename;
  const devices = plan.requested_devices ?? report.results?.map(row => row.device ?? "CPU") ?? [];
  const backend = devices[0]?.match(/^[A-Za-z]+/)?.[0] ?? "CPU";
  const inventory = report.device_inventory ?? {};
  const memoryBudget = devices.length === 1 ? inventory[devices[0]]?.memory_mib * 1048576 :
    devices.length === 0 ? hw.memory_kib * 1024 : NaN;
  panel.replaceChildren(node("h2", report.suite ?? plan.suite ?? report.runner),
    node("p", [model, devices.join(" / "), report.status].filter(Boolean).join(" · ")));
  if (score) {
    const pp = score.prompt_tokens_per_second;
    const tg = score.generation_tokens_per_second;
    const firstToken = pp > 0 && tg > 0 ? [512,2048,4096].map(tokens => number(tokens/pp+1/tg)).join(" / ")+" s" : null;
    const denseReference = plan.model_files?.[0]?.sha256 ===
      "dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db";
    panel.append(section("Performance", [
      ["Standard workload score", number(score.score)],
      ["Prompt processing · pp2048", measured(pp, "t/s")],
      ["Token generation · tg128", measured(tg, "t/s")],
      ...(score.scenarios ?? []).map(row => [row.name+" · "+row.prompt_tokens+" in / "+row.generated_tokens+" out",
        measured(row.measured_seconds, "s")]),
      ["Time to first token estimate · 512 / 2048 / 4096 tokens", firstToken],
      ["Maximum row variation", measured(score.max_row_cv_percent, "%")],
      ["Estimated model-weight bandwidth", denseReference && generation.model_size > 0 && tg > 0 ?
        measured(generation.model_size*tg/1e9, "GB/s") : null],
    ]));
    const resident = Object.entries(report.gpu_activity_by_pci ?? {})
      .filter(([,device]) => device.peak_resident_vram_kib >= 1024 * 1024)
      .map(([pci,device]) => pci+" · "+measured(device.peak_resident_vram_kib / 1048576,"GiB"));
    const estimates = denseReference && memoryBudget > 0 ? qwenTiers.map(([name, bytes, kv]) => [
      "Qwen2.5 "+name+" Q4_K_M",
      name === "7B" ? measured(tg,"t/s measured") : bytes+4096*kv+0.7e9 <= memoryBudget ?
        measured(tg*4.683e9/bytes,"t/s estimated") : "Above the recorded memory budget",
    ]) : [];
    panel.append(section("What this machine can run", [
      ["Model actually tested", model],
      ["Model tensor size", generation.model_size > 0 ? measured(generation.model_size / 1073741824,"GiB") : null],
      ["Measured generation", measured(tg,"t/s")],
      ["Peak resident VRAM observed per active GPU", resident.join(", ") || null],
      ...estimates,
    ]));
  } else if (report.failure) {
    panel.append(section("Failure", [["Stage", report.failure.stage], ["Error type", report.failure.type],
      ["Local diagnostics", report.local_error]]));
  } else if (report.results) {
    panel.append(section("Coding benchmark results", report.results.map(row => [
      row.device ?? "CPU", row.smoke ? "Smoke test" + (row.grader_passed === undefined ? "" : " · grader evaluated one answer") :
      row.passed+" / "+row.tasks+" passed · "+measured(row.pass_at_1,"% pass@1"),
    ])));
  }
  panel.append(section("Hardware", [
    ["Tested device", devices.join(", ") || (plan.suite === "NormieBench" ? "CPU" : null)],
    ["Engine-reported GPU", Object.values(inventory).map(device=>device.name).join(", ") || run.gpu_info || null],
    ["Engine-reported GPU memory", Object.entries(inventory).map(([key,device])=>
      key+" · "+measured(device.memory_mib/1024,"GiB")).join(", ") || null],
    ["CPU", hw.cpu], ["Logical CPU count", hw.logical_cpus],
    ["Physical cores", hw.physical_cores],
    ["System memory", hw.memory_kib ? measured(hw.memory_kib / 1048576,"GiB") : null],
    ["Operating system", hw.os], ["Kernel", hw.kernel], ["Architecture", hw.arch],
  ]));
  panel.append(section("Benchmark record and telemetry", [
    ["Date tested", report.started_at],
    ["Backend", backend], ["Engine backends reported", run.backends || null],
    ["Execution", plan.split ? (run.split_mode ?? "split")+" · "+plan.split : devices.length===1 ? "Single device" : null],
    ["Suite profile or dataset", plan.profile ?? report.dataset_version],
    ...(report.grader_policy ? [["Grader policy",report.grader_policy]] : []),
    ["Runner", report.runner],
    ["llama.cpp build", run.build_number !== undefined ? run.build_number+" · "+run.build_commit : null],
    ["Effective settings", run.n_threads ? run.n_threads+" threads · "+run.n_gpu_layers+" GPU layers · "+
      run.n_batch+" batch / "+run.n_ubatch+" micro-batch · "+plan.repetitions+" repetitions · flash "+
      (run.flash_attn ? "on" : "off") : null],
    ["Score stability", score ? (score.stable ? "Stable" : "Unstable")+" · "+
      measured(score.basket_cv_percent,"% variation")+" · "+measured(score.basket_range_percent,"% spread") : null],
    ["Publication", "Local report"],
  ]));
  panel.append(button("Download local report JSON", () => download(
    name, JSON.stringify(report.original_result ?? report,null,2)+"\n")));
  if (report.original_result) {
    panel.append(button("Download HAL diagnostics", () => download(
      name.replace(/\.json$/, "-hal.json"),JSON.stringify(report,null,2)+"\n")));
  }
  if (preview) {
    const review = node("details");
    const isPublic = preview.receiver === "https://normiebench.com/results";
    review.append(node("summary","Review the exact optional submission payload"),
      node("p",isPublic ? "Destination "+preview.receiver+". Review the exact bytes below." :
        "These bytes are for the Python report receiver. The public leaderboard requires a separately qualified run."),
      node("p","SHA-256 "+preview.sha256),node("pre", preview.body),
      button("Download exact payload", () => download(name.replace(/\.json$/, "-payload.json"),preview.body)));
    if (isPublic) {
      const label = node("label","Type SEND to approve");
      const approval = node("input");
      approval.autocomplete = "off";
      label.append(approval);
      const receipt = node("p");
      receipt.setAttribute("role", "status");
      const send = button("Submit approved result", async () => {
        if (approval.value !== "SEND") return;
        send.disabled = true;
        approval.disabled = true;
        try {
          const reply = await broker({op:"normiebench-submit-public",name,
            approval:approval.value,sha256:preview.sha256});
          receipt.textContent = reply.message;
          if (reply.result_url?.startsWith("https://normiebench.com/#")) {
            const link = node("a"," Open public result");
            link.href = reply.result_url;
            receipt.append(link);
          }
        } catch(error) { receipt.textContent = error.message; }
        approval.value = "";
        approval.disabled = false;
      });
      send.disabled = true;
      approval.oninput = () => { send.disabled = approval.value !== "SEND"; };
      review.append(label,send,receipt);
    }
    panel.append(review);
  }
  panel.hidden = false;
  panel.focus();
}

async function broker(data) {
  const response = await fetch("/llama/benchmark-control/api", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok || !result.ok) throw new Error(result.error || "Report request failed");
  return result;
}

async function openReport(name) {
  try {
    const result = await broker({op:"normiebench-report", name});
    render(name, result.report, result.review);
    history.replaceState(null, "", "#"+name);
  } catch (error) {
    note.textContent = error.message;
  }
}

async function refreshReports() {
  try {
    const state = await broker({op:"normiebench-state"});
    note.textContent = state.reports.length ? "Open a saved report to review its measurements and optional submission payload."
      : "No local reports have been saved yet.";
    const name = location.hash.slice(1);
    halBenchmarkDateGroups(files,state.reports,file=>{
      const stamp = file.match(/-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z-/);
      return stamp ? `${stamp[1]}-${stamp[2]}-${stamp[3]}T${stamp[4]}:${stamp[5]}:${stamp[6]}Z` : null;
    }, names=>{
      const list = node("ul");
      list.append(...names.map(file=>{
        const item = node("li");
        item.append(button(file,()=>openReport(file)));
        return item;
      }));
      return [list];
    },name);
    if (/^normiebench-\d{8}T\d{6}Z-[0-9a-f]{10}\.json$/.test(name)) await openReport(name);
  } catch (error) {
    note.textContent = error.message;
  }
}

refreshReports();
})();
