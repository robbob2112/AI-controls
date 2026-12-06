// results api. writes straight to d1, no repo automation in the submit path.

const PROFILE = "nb-qwen25-7b-q4km-b10173-standard-v7";
const PREVIOUS_PROFILE = "nb-qwen25-7b-q4km-b10173-standard-v6";
const API_VERSION = "7.0.0-alpha.1";
const SUPPORTED_RUNNER_VERSIONS = new Set([API_VERSION]);
const MODEL_SHA256 = "dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db";
const MODEL_PART_2_SHA256 = "539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a";
const MODEL_REVISION = "bb5d59e06d9551d752d08b292a50eb208b07ab1f";
const LLAMA_COMMIT = "e9fa0781f";
const MODEL_TENSOR_SIZE = 4_677_120_000;
const MODEL_PARAMETERS = 7_615_616_512;
const MAX_BODY_BYTES = 100_000;
const MAX_CRASH_BODY_BYTES = 12_000;
const REPETITIONS = 3;
const REF_PP = 100;
const REF_TG = 10;
const SCENARIOS = [
  { name: "chat", prompt: 512, generated: 256 },
  { name: "general", prompt: 2048, generated: 256 },
  { name: "document", prompt: 4096, generated: 256 },
];
const EXPECTED_ROWS = [
  { prompt: 2048, generated: 0 },
  { prompt: 0, generated: 128 },
  ...SCENARIOS,
];

// publication gates. MAD is degenerate at n=3 - one deviation is always zero,
// so a single terrible repetition hides. the range gate exists to catch that;
// symmetric noise at the cv limit gives a range around 1.35x cv.
const MAX_BASKET_CV_PERCENT = { cpu: 7.5, accelerated: 5 };
const BASKET_RANGE_LIMIT_MULTIPLIER = 3;

// ceilings anchored to a 5090 rather than round numbers - this board is for
// consumer hardware, anything past that is datacenter silicon or made up.
// generation is bandwidth bound (1792 / 4.4 gb per token = 407 t/s ceiling),
// prompt is compute bound (~21k t/s at peak). the limits sit just above both.
//
// those two bound the score arithmetically at ~72,700, so MAX_SCORE sits past
// that instead of somewhere it could never fire. a realistic 5090 lands near
// 47,700 and publishes normally; the review band above 60k puts a genuine
// record in front of a human. derived, not measured - revisit when a real one
// shows up.
const MAX_PROMPT_TOKENS_PER_SECOND = 25_000;
const MAX_GENERATION_TOKENS_PER_SECOND = 450;
const MAX_SCORE = 75_000;
const REVIEW_SCORE_THRESHOLD = 60_000;

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
  "Cache-Control": "no-store",
  "Cross-Origin-Resource-Policy": "cross-origin",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
};

function json(data, status = 200, extraHeaders = {}) {
  return Response.json(data, { status, headers: { ...CORS_HEADERS, ...extraHeaders } });
}

function sanitize(value, max = 100) {
  return String(value || "").trim().slice(0, max)
    .replace(/[\u0000-\u001f\u007f]/g, "");
}

// strictly a json number. coercion let false, "0" and [] pass checks meant to
// prove an exact engine setting, and the runner only ever sends real numbers.
function finiteNumber(value, min = -Infinity, max = Infinity) {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return value >= min && value <= max ? value : null;
}

function numericSamples(value, maxItems = REPETITIONS) {
  if (!Array.isArray(value)) return [];
  return value.slice(0, maxItems)
    .map(item => finiteNumber(item, 0, 1e15))
    .filter(item => item !== null);
}

function exactPositiveSamples(value) {
  return Array.isArray(value) && value.length === REPETITIONS &&
    value.every(item => finiteNumber(item, Number.MIN_VALUE, 1e15) !== null);
}

function relativeDifference(left, right) {
  return Math.abs(left - right) /
    Math.max(Math.abs(left), Math.abs(right), Number.EPSILON);
}

function median(values) {
  const sorted = numericSamples(values, 1000).sort((a, b) => a - b);
  if (!sorted.length) return null;
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function findWorkload(body, prompt, generated) {
  return Array.isArray(body.workloads)
    ? body.workloads.find(row =>
      Number(row?.n_prompt) === prompt && Number(row?.n_gen) === generated)
    : null;
}

function robustCvPercent(row) {
  return robustCvValues(numericSamples(row?.samples_ns));
}

function robustCvValues(samples) {
  const center = median(samples);
  if (!center || center <= 0) return 100;
  if (samples.length < 2) return 0;
  const deviations = samples.map(sample => Math.abs(sample - center));
  const mad = median(deviations);
  return mad === null ? 100 : 1.4826 * mad / center * 100;
}

// full spread vs median. unlike MAD this can't hide one bad repetition.
function rangePercent(samples) {
  const center = median(samples);
  if (!center || center <= 0) return 100;
  if (samples.length < 2) return 0;
  return (Math.max(...samples) - Math.min(...samples)) / center * 100;
}

function variationLimits(backend) {
  const cv = backend === "cpu" ? MAX_BASKET_CV_PERCENT.cpu : MAX_BASKET_CV_PERCENT.accelerated;
  return { cv, range: cv * BASKET_RANGE_LIMIT_MULTIPLIER };
}

function isStable(basketCvPercent, basketRangePercent, backend) {
  const limits = variationLimits(backend);
  return basketCvPercent <= limits.cv && basketRangePercent <= limits.range;
}

function calculateScores(body) {
  const scenarios = [];
  let basketSeconds = 0;
  let referenceBasketSeconds = 0;
  const basketSamplesNs = Array(REPETITIONS).fill(0);
  for (const definition of SCENARIOS) {
    const row = findWorkload(body, definition.prompt, definition.generated);
    const rowSamplesNs = numericSamples(row?.samples_ns);
    if (rowSamplesNs.length !== REPETITIONS) return null;
    rowSamplesNs.forEach((sample, index) => { basketSamplesNs[index] += sample; });
    const elapsedNs = median(rowSamplesNs);
    if (!elapsedNs) return null;
    const measuredSeconds = elapsedNs / 1e9;
    const referenceSeconds =
      definition.prompt / REF_PP + definition.generated / REF_TG;
    const score = 1000 * referenceSeconds / measuredSeconds;
    basketSeconds += measuredSeconds;
    referenceBasketSeconds += referenceSeconds;
    scenarios.push({
      ...definition,
      measured_seconds: measuredSeconds,
      reference_seconds: referenceSeconds,
      score,
    });
  }
  const promptRow = findWorkload(body, 2048, 0);
  const generationRow = findWorkload(body, 0, 128);
  const promptSeconds = median(promptRow?.samples_ns) / 1e9;
  const generationSeconds = median(generationRow?.samples_ns) / 1e9;
  if (!(promptSeconds > 0) || !(generationSeconds > 0)) return null;
  const basketCvPercent = robustCvValues(basketSamplesNs);
  const basketRangePercent = rangePercent(basketSamplesNs);
  const maxRowCvPercent = Array.isArray(body.workloads)
    ? body.workloads.reduce((maximum, row) => Math.max(maximum, robustCvPercent(row)), 0)
    : 100;
  return {
    score: 1000 * referenceBasketSeconds / basketSeconds,
    prompt_tokens_per_second: 2048 / promptSeconds,
    generation_tokens_per_second: 128 / generationSeconds,
    basket_seconds: basketSeconds,
    reference_basket_seconds: referenceBasketSeconds,
    basket_cv_percent: basketCvPercent,
    basket_range_percent: basketRangePercent,
    max_row_cv_percent: maxRowCvPercent,
    scenarios,
  };
}

function classifyHardware(body) {
  if (body.backend === "cpu") return { hardwareClass: "cpu", eligible: true };
  const gpu = sanitize(body.hardware?.gpu, 100);
  const enterprise = /\b(H100|H200|A100|A800|B100|B200|L40S?|L4|MI2[0-9]{2}|MI3[0-9]{2}|Gaudi|Tesla|Instinct)\b|RTX\s*(PRO\s*)?(6000|8000)\b|RTX\s*A6000\b|Quadro\s+RTX\s*(6000|8000)\b/i;
  if (enterprise.test(gpu)) {
    return { hardwareClass: "workstation-server", eligible: false };
  }
  const integrated = /Apple M\d|UHD|Iris|Radeon Graphics|Radeon 7[468]0M|Vega|integrated/i;
  return {
    hardwareClass: integrated.test(gpu) ? "integrated-gpu" : "consumer-gpu",
    eligible: true,
  };
}

function validateResult(body) {
  const errors = [];
  if (Number(body.schema_version) !== 6) errors.push("Expected schema version 6");
  if (body.benchmark_profile !== PROFILE) errors.push("Unknown benchmark profile");
  if (!SUPPORTED_RUNNER_VERSIONS.has(body.benchmark_version) ||
      body.benchmark_version !== body.software?.runner_version) {
    errors.push("Unexpected runner version");
  }
  if (body.software?.model_sha256 !== MODEL_SHA256) errors.push("Unexpected model hash");
  const files = Array.isArray(body.software?.model_files) ? body.software.model_files : [];
  if (files.length !== 2 || files[0]?.sha256 !== MODEL_SHA256 ||
      files[1]?.sha256 !== MODEL_PART_2_SHA256 ||
      files[0]?.filename !== "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf" ||
      files[1]?.filename !== "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf" ||
      finiteNumber(files[0]?.bytes) !== 3_993_201_344 ||
      finiteNumber(files[1]?.bytes) !== 689_872_288) {
    errors.push("Unexpected model split identities");
  }
  if (body.software?.llama_cpp_tag !== "b10173" ||
      body.software?.build_commit !== LLAMA_COMMIT ||
      finiteNumber(body.software?.build_number) !== 10173) {
    errors.push("Unexpected llama.cpp build");
  }
  if (body.software?.model_revision !== MODEL_REVISION) {
    errors.push("Unexpected model revision");
  }
  // rocm covers both the Linux ROCm and Windows HIP packages; both are
  // ggml-cuda built for HIP and both report "ROCm" in the engine's backend
  // string, so the generic substring match below already validates them.
  if (!["cpu", "cuda", "rocm", "sycl", "vulkan", "metal"].includes(body.backend)) {
    errors.push("Invalid backend");
  }
  if (!["auto", "cpu", "gpu"].includes(body.requested_device) ||
      body.track !== (body.backend === "cpu" ? "cpu" : "gpu") ||
      finiteNumber(body.gpu_index, 0, 64) === null) {
    errors.push("Invalid device selection metadata");
  }
  if (!/^nb-[A-Za-z0-9_-]{8,40}$/.test(String(body.machine_id || ""))) {
    errors.push("Missing or invalid private machine id");
  }
  if (!body.hardware?.cpu || !body.hardware?.os || !body.hardware?.arch) {
    errors.push("Incomplete hardware metadata");
  }
  if (!["ac", "battery", "unknown"].includes(body.hardware?.power_source)) {
    errors.push("Invalid power source");
  }
  if (!Array.isArray(body.workloads) || body.workloads.length !== EXPECTED_ROWS.length) {
    errors.push(`Expected exactly ${EXPECTED_ROWS.length} workloads`);
  }
  const workloadKeys = new Set(
    Array.isArray(body.workloads)
      ? body.workloads.map(row => `${Number(row?.n_prompt)}/${Number(row?.n_gen)}`)
      : [],
  );
  if (workloadKeys.size !== EXPECTED_ROWS.length) {
    errors.push("Workloads must be unique");
  }
  const effectiveGpuLayers = new Set();
  const effectiveThreads = new Set();
  // Flash attention is qualified per machine because it computes equivalent
  // attention and only changes the execution path, exactly like the choice of
  // backend. It must still be consistent across every row of one run.
  const effectiveFlashAttn = new Set();
  const execution = body.execution || {};
  const wholeMachine = execution.mode === "whole-machine";
  const expectedSplit = wholeMachine ? "tensor" : "layer";
  const expectedDevices = wholeMachine ? "Vulkan0/Vulkan1" : "auto";
  const expectedTensorSplit = wholeMachine ? "1.00/1.00" : "0.00";
  const expectedIndices = wholeMachine ? [0, 1] : [body.gpu_index];
  if (!wholeMachine && execution.mode !== "single-device") {
    errors.push("Invalid execution mode");
  }
  if (finiteNumber(execution.device_count, 1, 64) !== (wholeMachine ? 2 : 1) ||
      !Array.isArray(execution.device_indices) ||
      execution.device_indices.length !== (wholeMachine ? 2 : 1) ||
      execution.device_indices.some((value, index) =>
        finiteNumber(value, 0, 64) !== expectedIndices[index]) ||
      execution.split_mode !== expectedSplit ||
      execution.tensor_split !== expectedTensorSplit ||
      typeof execution.flash_attention !== "boolean" ||
      finiteNumber(execution.gpu_layers, 0, 99) === null ||
      finiteNumber(execution.threads, 1, 2048) === null) {
    errors.push("Invalid execution plan");
  }
  if (wholeMachine && (body.backend !== "vulkan" ||
      !/macpro6,1/i.test(String(body.hardware?.system_model || "")) ||
      !/^2x AMD FirePro D700$/i.test(String(body.hardware?.gpu || "")) ||
      execution.flash_attention !== true ||
      execution.gpu_layers !== 99)) {
    errors.push("Unrecognised whole-machine plan");
  }
  for (const { prompt, generated } of EXPECTED_ROWS) {
    const row = findWorkload(body, prompt, generated);
    if (!row) {
      errors.push(`Missing pp${prompt}/tg${generated} workload`);
      continue;
    }
    if (finiteNumber(row.n_batch) !== 512 || finiteNumber(row.n_ubatch) !== 512) {
      errors.push(`Invalid batch for pp${prompt}/tg${generated}`);
    }
    if (row.build_commit !== LLAMA_COMMIT || finiteNumber(row.build_number) !== 10173 ||
        finiteNumber(row.model_size) !== MODEL_TENSOR_SIZE ||
        finiteNumber(row.model_n_params) !== MODEL_PARAMETERS) {
      errors.push(`Invalid engine or model identity for pp${prompt}/tg${generated}`);
    }
    const layers = finiteNumber(row.n_gpu_layers, 0, 99);
    if (layers !== null) effectiveGpuLayers.add(layers);
    const threads = finiteNumber(row.n_threads, 1, 2048);
    if (threads !== null) effectiveThreads.add(threads);
    const flashAttn = finiteNumber(row.flash_attn, 0, 1);
    if (flashAttn !== null) effectiveFlashAttn.add(flashAttn);
    const validLayers = body.backend === "cpu" ? layers === 0 : layers !== null && layers >= 1;
    if (threads === null ||
        !validLayers ||
        finiteNumber(row.n_cpu_moe) !== 0 ||
        row.type_k !== "f16" || row.type_v !== "f16" ||
        row.no_kv_offload !== false || finiteNumber(row.flash_attn, 0, 1) === null ||
        row.load_mode !== "mmap" || row.split_mode !== expectedSplit ||
        finiteNumber(row.main_gpu) !== 0 || row.devices !== expectedDevices ||
        row.tensor_split !== expectedTensorSplit || row.tensor_buft_overrides !== "none" ||
        row.embeddings !== false || finiteNumber(row.no_op_offload) !== 0 ||
        row.no_host !== false || finiteNumber(row.n_depth, 0, 0) !== 0) {
      errors.push(`Invalid effective settings for pp${prompt}/tg${generated}`);
    }
    const reportedBackends = String(row.backends || "").toLowerCase();
    const backendMatches = body.backend === "metal"
      ? reportedBackends.includes("metal") || reportedBackends.includes("mtl")
      : reportedBackends.includes(body.backend);
    if (!backendMatches) {
      errors.push(`Backend mismatch for pp${prompt}/tg${generated}`);
    }
    if (!exactPositiveSamples(row.samples_ns) ||
        !exactPositiveSamples(row.samples_ts)) {
      errors.push(`Expected ${REPETITIONS} samples for pp${prompt}/tg${generated}`);
      continue;
    }
    const samplesNs = row.samples_ns.map(Number);
    const samplesTs = row.samples_ts.map(Number);
    const totalTokens = prompt + generated;
    if (samplesNs.some((nanoseconds, index) =>
      relativeDifference(samplesTs[index], totalTokens / (nanoseconds / 1e9)) > 0.01)) {
      errors.push(`Raw sample mismatch for pp${prompt}/tg${generated}`);
    }
    const meanNs = samplesNs.reduce((sum, value) => sum + value, 0) / REPETITIONS;
    const meanTs = samplesTs.reduce((sum, value) => sum + value, 0) / REPETITIONS;
    const avgNs = finiteNumber(row.avg_ns, Number.MIN_VALUE, 1e15);
    const avgTs = finiteNumber(row.avg_ts, Number.MIN_VALUE, 100_000);
    if (avgNs === null || avgTs === null ||
        relativeDifference(avgNs, meanNs) > 0.01 ||
        relativeDifference(avgTs, meanTs) > 0.01) {
      errors.push(`Average mismatch for pp${prompt}/tg${generated}`);
    }
  }
  if (effectiveGpuLayers.size !== 1) {
    errors.push("All workloads must use the same GPU offload");
  }
  if (effectiveThreads.size !== 1) {
    errors.push("All workloads must use the same thread count");
  }
  if (effectiveFlashAttn.size !== 1) {
    errors.push("All workloads must use the same flash-attention setting");
  }
  if (effectiveFlashAttn.size === 1 &&
      [...effectiveFlashAttn][0] !== Number(execution.flash_attention)) {
    errors.push("Execution plan does not match effective flash attention");
  }
  if (effectiveGpuLayers.size === 1 &&
      [...effectiveGpuLayers][0] !== execution.gpu_layers) {
    errors.push("Execution plan does not match effective GPU offload");
  }
  if (effectiveThreads.size === 1 && [...effectiveThreads][0] !== execution.threads) {
    errors.push("Execution plan does not match effective thread count");
  }
  const timingNames = ["setup_ms", "download_ms", "warmup_ms", "benchmark_ms", "total_ms"];
  const timings = timingNames.map(name =>
    finiteNumber(body.timings?.[name], 0, 86_400_000));
  const attempts = finiteNumber(body.timings?.benchmark_attempts, 1, 2);
  if (timings.some(value => value === null) || attempts === null ||
      timings[2] <= 0 || timings[3] <= 0 ||
      timings[4] < timings.slice(0, 4).reduce((sum, value) => sum + value, 0)) {
    errors.push("Invalid phase timings");
  }
  const calculated = calculateScores(body);
  const submitted = finiteNumber(body.scores?.score, 0, MAX_SCORE);
  if (!calculated || submitted === null) {
    errors.push("Unable to calculate score");
  } else {
    if (Math.abs(submitted - calculated.score) >
        Math.max(0.1, calculated.score * 0.001)) {
      errors.push("Score does not match raw samples");
    }
    if (calculated.prompt_tokens_per_second > MAX_PROMPT_TOKENS_PER_SECOND ||
        calculated.generation_tokens_per_second > MAX_GENERATION_TOKENS_PER_SECOND ||
        calculated.score > MAX_SCORE) {
      errors.push("Reported throughput exceeds the physical limits of this model");
    }
  }
  return errors;
}

function cleanWorkload(row) {
  return {
    build_commit: sanitize(row.build_commit, 40),
    build_number: 10173,
    backends: sanitize(row.backends, 80),
    model_type: sanitize(row.model_type, 100),
    model_size: finiteNumber(row.model_size, 1, 100_000_000_000),
    model_n_params: finiteNumber(row.model_n_params, 1, 100_000_000_000),
    n_batch: 512,
    n_ubatch: 512,
    n_threads: finiteNumber(row.n_threads, 1, 2048),
    n_gpu_layers: finiteNumber(row.n_gpu_layers, -1, 1000),
    n_cpu_moe: finiteNumber(row.n_cpu_moe, 0, 1000),
    type_k: sanitize(row.type_k, 20),
    type_v: sanitize(row.type_v, 20),
    no_kv_offload: row.no_kv_offload === true,
    flash_attn: finiteNumber(row.flash_attn, 0, 1),
    split_mode: sanitize(row.split_mode, 20),
    main_gpu: finiteNumber(row.main_gpu, 0, 64),
    devices: sanitize(row.devices, 100),
    load_mode: sanitize(row.load_mode, 20),
    tensor_split: sanitize(row.tensor_split, 100),
    tensor_buft_overrides: sanitize(row.tensor_buft_overrides, 100),
    embeddings: row.embeddings === true,
    no_op_offload: finiteNumber(row.no_op_offload, 0, 1),
    no_host: row.no_host === true,
    n_prompt: finiteNumber(row.n_prompt, 0, 100_000),
    n_gen: finiteNumber(row.n_gen, 0, 100_000),
    n_depth: finiteNumber(row.n_depth, 0, 100_000),
    avg_ns: finiteNumber(row.avg_ns, 0, 1e15),
    avg_ts: finiteNumber(row.avg_ts, 0, 100_000),
    samples_ns: numericSamples(row.samples_ns),
    samples_ts: numericSamples(row.samples_ts),
  };
}

function cleanResult(body) {
  const calculated = calculateScores(body);
  const workloads = body.workloads.map(cleanWorkload);
  const backend = sanitize(body.backend, 20).toLowerCase();
  const basketCvPercent = calculated.basket_cv_percent;
  const basketRangePercent = calculated.basket_range_percent;
  const maxRowCvPercent = calculated.max_row_cv_percent;
  const stable = isStable(basketCvPercent, basketRangePercent, backend);
  const classification = classifyHardware(body);
  const hardware = body.hardware || {};
  const telemetrySamples = Array.isArray(body.telemetry?.samples)
    ? body.telemetry.samples.slice(0, 600).flatMap(sample => {
      const elapsed = finiteNumber(sample?.elapsed_ms, 0, 86_400_000);
      const gpu = finiteNumber(sample?.gpu_c, -50, 200);
      const cpu = finiteNumber(sample?.cpu_c, -50, 200);
      return elapsed === null || (gpu === null && cpu === null)
        ? [] : [{ elapsed_ms: elapsed, gpu_c: gpu, cpu_c: cpu }];
    }) : [];
  const scenarios = calculated.scenarios.map(scenario => ({
    name: scenario.name,
    prompt_tokens: scenario.prompt,
    generated_tokens: scenario.generated,
    measured_seconds: Math.round(scenario.measured_seconds * 1000) / 1000,
    score: Math.round(scenario.score * 100) / 100,
  }));
  const deviceName = backend === "cpu"
    ? sanitize(hardware.cpu, 100)
    : sanitize(hardware.gpu || hardware.cpu, 100);
  return {
    id: sanitize(body.machine_id, 40),
    result_id: crypto.randomUUID(),
    date: new Date().toISOString().slice(0, 10),
    created_at_unix: finiteNumber(body.created_at_unix, 0, 9e9),
    machineName: deviceName || "unknown device",
    cpu: sanitize(hardware.cpu, 100),
    gpu: sanitize(hardware.gpu, 100),
    ram_gb: Math.round((finiteNumber(hardware.ram_bytes, 0, 1e15) || 0) /
      1073741824 * 10) / 10,
    os: sanitize(hardware.os, 30),
    arch: sanitize(hardware.arch, 20),
    source: "community",
    schema_version: 6,
    benchmark_version: sanitize(body.benchmark_version, 30),
    benchmark_profile: PROFILE,
    backend,
    // The runner already pins the selected accelerator. Keeping its zero-based
    // index in the public record makes otherwise-identical multi-GPU systems
    // auditable without exposing any additional machine identity.
    gpu_index: finiteNumber(body.gpu_index, 0, 64),
    track: backend === "cpu" ? "cpu" : "gpu",
    execution: {
      mode: sanitize(body.execution?.mode, 20),
      device_count: finiteNumber(body.execution?.device_count, 1, 64),
      device_indices: Array.isArray(body.execution?.device_indices)
        ? body.execution.device_indices.slice(0, 64).map(Number) : [],
      split_mode: sanitize(body.execution?.split_mode, 20),
      tensor_split: sanitize(body.execution?.tensor_split, 100),
      flash_attention: body.execution?.flash_attention === true,
      gpu_layers: finiteNumber(body.execution?.gpu_layers, 0, 99),
      threads: finiteNumber(body.execution?.threads, 1, 2048),
    },
    hardware_class: classification.hardwareClass,
    leaderboard_eligible: classification.eligible,
    score_plausible: calculated.score <= REVIEW_SCORE_THRESHOLD,
    comparable: stable && hardware.power_source !== "battery",
    score: Math.round(calculated.score * 100) / 100,
    scores: {
      score: Math.round(calculated.score * 100) / 100,
      prompt_tokens_per_second:
        Math.round(calculated.prompt_tokens_per_second * 100) / 100,
      generation_tokens_per_second:
        Math.round(calculated.generation_tokens_per_second * 100) / 100,
      basket_seconds: Math.round(calculated.basket_seconds * 1000) / 1000,
      reference_basket_seconds:
        Math.round(calculated.reference_basket_seconds * 1000) / 1000,
      scenarios,
      basket_cv_percent: Math.round(basketCvPercent * 100) / 100,
      basket_range_percent: Math.round(basketRangePercent * 100) / 100,
      max_row_cv_percent: Math.round(maxRowCvPercent * 100) / 100,
      stable,
    },
    runs: {
      "qwen2.5-7b": {
        modelLabel: "Qwen2.5 7B",
        quant: "Q4_K_M",
        backend,
        standardScore: Math.round(calculated.score * 100) / 100,
        promptTokensPerSecond:
          Math.round(calculated.prompt_tokens_per_second * 100) / 100,
        generationTokensPerSecond:
          Math.round(calculated.generation_tokens_per_second * 100) / 100,
        basketSeconds: Math.round(calculated.basket_seconds * 1000) / 1000,
        scenarios,
        n_threads: workloads[0]?.n_threads,
        n_gpu_layers: workloads[0]?.n_gpu_layers,
        n_batch: 512,
        n_ubatch: 512,
        repetitions: REPETITIONS,
        flash_attention: workloads[0]?.flash_attn === 1,
        split_mode: workloads[0]?.split_mode,
        device_count: finiteNumber(body.execution?.device_count, 1, 64),
      },
    },
    hardware: {
      os_version: sanitize(hardware.os_version, 120),
      kernel_version: sanitize(hardware.kernel_version, 120),
      power_source: sanitize(hardware.power_source, 10),
      system_model: sanitize(hardware.system_model, 120),
      physical_cores: finiteNumber(hardware.physical_cores, 1, 1024),
      logical_cores: finiteNumber(hardware.logical_cores, 1, 2048),
      performance_cores: finiteNumber(hardware.performance_cores, 1, 1024),
      cpu_frequency_mhz: finiteNumber(hardware.cpu_frequency_mhz, 0, 100_000),
      ram_bytes: finiteNumber(hardware.ram_bytes, 0, 1e15),
      // Capacity as fitted. ram_bytes is only what the OS can address, so
      // an integrated GPU's carve-out makes a 16 GB handheld report about
      // 11.6 GiB. Absent where the platform cannot say without root.
      ram_installed_bytes: finiteNumber(hardware.ram_installed_bytes, 0, 1e15),
      ram_type: sanitize(hardware.ram_type, 16) || null,
      ram_speed_mhz: finiteNumber(hardware.ram_speed_mhz, 0, 100_000),
      gpu_memory_bytes: finiteNumber(hardware.gpu_memory_bytes, 0, 1e15),
      // Integrated and Apple parts share memory with the system, so the figure
      // above is a driver-determined slice of RAM rather than dedicated VRAM.
      gpu_memory_unified: typeof hardware.gpu_memory_unified === "boolean"
        ? hardware.gpu_memory_unified
        : null,
      gpu_driver: sanitize(hardware.gpu_driver, 100),
    },
    software: {
      runner_version: sanitize(body.software?.runner_version, 30),
      llama_cpp_tag: "b10173",
      build_commit: sanitize(body.software?.build_commit, 40),
      build_number: 10173,
      model_revision: sanitize(body.software?.model_revision, 50),
      model_sha256: MODEL_SHA256,
    },
    workloads,
    telemetry: {
      source: sanitize(body.telemetry?.source, 40),
      gpu_start_c: finiteNumber(body.telemetry?.gpu_start_c, -50, 200),
      gpu_max_c: finiteNumber(body.telemetry?.gpu_max_c, -50, 200),
      gpu_end_c: finiteNumber(body.telemetry?.gpu_end_c, -50, 200),
      cpu_start_c: finiteNumber(body.telemetry?.cpu_start_c, -50, 200),
      cpu_max_c: finiteNumber(body.telemetry?.cpu_max_c, -50, 200),
      cpu_end_c: finiteNumber(body.telemetry?.cpu_end_c, -50, 200),
      samples: telemetrySamples,
    },
    timings: {
      setup_ms: finiteNumber(body.timings?.setup_ms, 0, 86_400_000),
      download_ms: finiteNumber(body.timings?.download_ms, 0, 86_400_000),
      warmup_ms: finiteNumber(body.timings?.warmup_ms, 0, 86_400_000),
      benchmark_ms: finiteNumber(body.timings?.benchmark_ms, 0, 86_400_000),
      benchmark_attempts: finiteNumber(body.timings?.benchmark_attempts, 1, 2),
      total_ms: finiteNumber(body.timings?.total_ms, 0, 86_400_000),
    },
  };
}

async function derivePublicId(privateId, secret) {
  if (!secret || new TextEncoder().encode(secret).length < 32) {
    throw new Error("ID_HASH_KEY Worker secret must contain at least 32 bytes");
  }
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signature = await crypto.subtle.sign("HMAC", key, encoder.encode(privateId));
  const hex = [...new Uint8Array(signature)]
    .map(byte => byte.toString(16).padStart(2, "0")).join("");
  return `nb-${hex.slice(0, 24)}`;
}

async function enforceRateLimit(request, env, bindingName) {
  const limiter = env[bindingName];
  if (!limiter) {
    throw new Error(`${bindingName} binding is not configured`);
  }
  const connectingIp = request.headers.get("CF-Connecting-IP");
  if (!connectingIp) return false;
  return (await limiter.limit({ key: connectingIp })).success;
}

async function listResults(url, env) {
  const requested = Number(url.searchParams.get("limit") || 1000);
  const limit = Math.min(Math.max(Number.isFinite(requested) ? requested : 1000, 1), 1000);
  const requestedOffset = Number(url.searchParams.get("offset") || 0);
  const offset = Math.min(
    Math.max(Number.isFinite(requestedOffset) ? Math.trunc(requestedOffset) : 0, 0),
    100_000,
  );
  const query = await env.DB.prepare(
    `SELECT payload FROM (
       SELECT payload, submitted_at,
              ROW_NUMBER() OVER (PARTITION BY machine_id ORDER BY submitted_at DESC) AS run_number
       FROM results
       WHERE status = 'accepted' AND benchmark_profile IN (?, ?)
     ) WHERE run_number <= 10
       ORDER BY submitted_at DESC LIMIT ? OFFSET ?`
  ).bind(PROFILE, PREVIOUS_PROFILE, limit, offset).all();
  const results = query.results.flatMap(row => {
    try {
      const result = JSON.parse(row.payload);
      return result?.comparable === true ? [publicResult(result)] : [];
    } catch {
      return [];
    }
  });
  return json({
    results,
    count: results.length,
    next_offset: query.results.length === limit ? offset + limit : null,
  }, 200, {
    "Cache-Control": "public, max-age=60, s-maxage=60",
  });
}

function publicResult(result) {
  const { workloads: _workloads, owner_id: _ownerId, ...summary } = result;
  const telemetry = result.telemetry && typeof result.telemetry === "object"
    ? { ...result.telemetry } : {};
  delete telemetry.samples;
  return { ...summary, telemetry };
}

async function storeCrash(body, env) {
  // Diagnostics share a database with results, so an unvalidated endpoint lets
  // any client write multi-kilobyte rows at the full submission rate and
  // exhaust the daily write quota. Reports must come from a runner this
  // deployment recognises.
  if (!SUPPORTED_RUNNER_VERSIONS.has(body.version)) {
    return json({ error: "Unrecognised runner version" }, 400);
  }
  const id = crypto.randomUUID();
  const report = {
    id,
    date: new Date().toISOString(),
    stage: sanitize(body.stage, 40),
    os: sanitize(body.os, 40),
    cpu: sanitize(body.cpu, 100),
    gpu: sanitize(body.gpu, 100),
    backend: sanitize(body.backend, 20),
    version: sanitize(body.version, 30),
    stderr: sanitize(body.stderr, 3000),
    stdout: sanitize(body.stdout, 1000),
    log_tail: sanitize(body.log_tail, 4000),
  };
  await env.DB.prepare(
    "INSERT INTO crash_reports (id, submitted_at, payload) VALUES (?, ?, ?)"
  ).bind(id, report.date, JSON.stringify(report)).run();
  return json({ success: true, report_id: id });
}

async function storeResult(body, env) {
  const errors = validateResult(body);
  if (errors.length) return json({ error: "Validation failed", details: errors }, 400);
  const clean = cleanResult(body);
  // The private machine id is entirely client-chosen, so deriving identity from
  // it alone lets one host mint unlimited "machines" and take over the board.
  // Folding the claimed hardware into both ids means a flood has to vary the
  // hardware description too, which makes it visible rather than free.
  const hardwareFingerprint = [
    sanitize(body.hardware?.cpu, 100).toLowerCase(),
    sanitize(body.hardware?.gpu, 100).toLowerCase(),
    sanitize(body.hardware?.os, 30).toLowerCase(),
    sanitize(body.hardware?.arch, 20).toLowerCase(),
    finiteNumber(body.hardware?.ram_bytes, 0, 1e15) ?? 0,
  ].join("|");
  const ownerId = await derivePublicId(
    `${body.machine_id}|${hardwareFingerprint}`,
    env.ID_HASH_KEY,
  );
  const testedDevice = body.backend === "cpu" ? body.hardware.cpu : body.hardware.gpu;
  clean.id = await derivePublicId(
    `${body.machine_id}|${body.backend}|${sanitize(testedDevice, 100).toLowerCase()}` +
      `|${hardwareFingerprint}`,
    env.ID_HASH_KEY,
  );
  clean.owner_id = ownerId;
  const groupOfficial = await env.DB.prepare(
    "SELECT display_name FROM official_machines WHERE id = ?"
  ).bind(clean.id).first();
  const ownerOfficial = groupOfficial ? null : await env.DB.prepare(
    "SELECT display_name FROM official_machines WHERE id = ?"
  ).bind(ownerId).first();
  const official = groupOfficial || ownerOfficial;
  if (official) {
    clean.source = "official";
  }
  if (official?.display_name) {
    clean.displayName = sanitize(official.display_name, 80);
  }
  const submittedAt = new Date().toISOString();
  clean.submitted_at = submittedAt;
  const status = clean.comparable && clean.leaderboard_eligible && clean.score_plausible
    ? "accepted"
    : "review";
  await env.DB.prepare(
    `INSERT INTO results
       (result_id, machine_id, submitted_at, benchmark_profile, status, payload)
     VALUES (?, ?, ?, ?, ?, ?)`
  ).bind(clean.result_id, clean.id, submittedAt, PROFILE, status, JSON.stringify(clean)).run();
  await env.DB.prepare(
    `DELETE FROM results WHERE result_id IN (
       SELECT result_id FROM results
       WHERE machine_id = ? AND benchmark_profile = ? AND status = ?
       ORDER BY submitted_at DESC LIMIT -1 OFFSET 10
     )`
  ).bind(clean.id, PROFILE, status).run();
  return json({
    success: true,
    id: clean.id,
    owner_id: ownerId,
    result_id: clean.result_id,
    status,
  });
}

export default {
  async fetch(request, env) {
    try {
      if (request.method === "OPTIONS") {
        return new Response(null, { status: 204, headers: CORS_HEADERS });
      }
      const url = new URL(request.url);
      if (request.method === "GET" && url.pathname === "/health") {
        const database = await env.DB.prepare("SELECT 1 AS ok").first();
        return json({
          status: database?.ok === 1 ? "ok" : "degraded",
          schema_version: 6,
          benchmark_profile: PROFILE,
          api_version: API_VERSION,
        }, database?.ok === 1 ? 200 : 503);
      }
      if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/results")) {
        return await listResults(url, env);
      }
      if (request.method !== "POST" || (url.pathname !== "/" && url.pathname !== "/results")) {
        return json({ error: "Not found" }, 404);
      }
      const contentLength = Number(request.headers.get("Content-Length") || 0);
      if (contentLength > MAX_BODY_BYTES) return json({ error: "Request too large" }, 413);
      const raw = await request.text();
      const rawBytes = new TextEncoder().encode(raw).length;
      if (rawBytes > MAX_BODY_BYTES) {
        return json({ error: "Request too large" }, 413);
      }
      let body;
      try {
        body = JSON.parse(raw);
      } catch {
        return json({ error: "Invalid JSON" }, 400);
      }
      if (!body || typeof body !== "object" || Array.isArray(body)) {
        return json({ error: "JSON object required" }, 400);
      }
      const isCrash = body.type === "crash";
      if (isCrash && rawBytes > MAX_CRASH_BODY_BYTES) {
        return json({ error: "Request too large" }, 413);
      }
      // Diagnostics get their own, much tighter limiter. Crashes are rare by
      // nature, so sharing the submission budget only gave a flood a cheap way
      // to consume the database's daily write allowance.
      const limiter = isCrash ? "CRASH_LIMITER" : "SUBMISSION_LIMITER";
      if (!(await enforceRateLimit(request, env, limiter))) {
        return json({ error: "Too many submissions; please try again later." }, 429);
      }
      return isCrash ? await storeCrash(body, env) : await storeResult(body, env);
    } catch (error) {
      console.error("normiebench API error", error);
      return json({ error: "Internal server error" }, 500);
    }
  },
  async scheduled(_controller, env) {
    await env.DB.prepare(
      "DELETE FROM crash_reports WHERE submitted_at < datetime('now', '-90 days')"
    ).run();
  },
};

// exported so tests assert the real values instead of restating them
export {
  calculateScores, cleanResult, validateResult,
  MAX_PROMPT_TOKENS_PER_SECOND, MAX_GENERATION_TOKENS_PER_SECOND,
  MAX_SCORE, REVIEW_SCORE_THRESHOLD,
};
