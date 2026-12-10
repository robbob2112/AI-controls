# Development log

## 2026-12-08 — Windows benchmark setup

- List all supported coding suites and explain which grader or fixtures need setup. Keep unavailable suites out of imported and queued plans.
- Resolve a supported Python before downloading an engine. Add explicit Python and GPU name arguments for Windows systems with older interpreters or mixed Vulkan adapters.
- Document startup with a pinned engine and selection of a Radeon temperature sensor from either WMI or the Libre Hardware Monitor CSV.
- Keep benchmark plan previews available when temperature monitoring is unavailable. Explain how to configure the sensor and reject queue submission until the selected GPU reports a valid temperature.
- Record the configured adapter name on new queued jobs and local reports. If the configured GPU changes before a recorded job runs, fail that job with a clear result instead of using the replacement GPU.
- Reject saving model defaults from an optimization report recorded for a different named GPU. Keep saving available for older reports without an adapter name.
- Show the configured GPU name in benchmark plans and identify a GPU change when reviewing a saved run.

## 2026-12-07 — Alien benchmark results

- Grouped Results by date with outcome filters, visible failure reasons, and report details and downloads.
- Added a pinned offline data fixture for BigCodeBench/101 and kept its original reference and assertions.
- Allow ten temperature cooldowns per benchmark job. Retry interrupted GPU trials and coding answers after the resume threshold, and record cooldown counts and peak temperatures in saved reports.
- Show GPU cooldown notifications on Status, including the recovery threshold, cooldown count, resumed and terminal states, and a link to the saved report.
- Show China tripwire alerts on Status. The local indicator distinguishes verified protection from unavailable enforcement, and the page can display a separate peer-host alert.
- Removed the PVP-specific deployment control from the portable AI Chat conversation-access form.
- Added opt-in public web commands for host-local chat, using the shared permissions and web reader. Chat checks the country address lists before connecting and reports blocked requests in Status.

## 2026-11-25

- Started public AI Controls versioning at 1.0. Increment the version in the same commit as each subsequent change published to GitHub main, including documentation changes. Increment the minor number by default (1.1, 1.2, and so on). Tag the published commit with the matching version prefixed by v and verify the private Gitea pull mirror has the updated main commit.

### 2026-11-28

Added Google Search grounding with direct display and source labels, DuckDuckGo HTML fallback, and a setup dialog for installations without a Gemini credential. The credential stays outside version control.

## 2026-12-04 — Standardized benchmark results

Published the dashboard page and read-only route for standardized coding benchmark results. The dashboard links to the page, which reads results from the local benchmark runner.

## 2026-12-05 — Local benchmark suites

- Added local NormieBench and coding suites to Benchmark Control, with durable queueing, reviewed plans, installed models, and GPU discovery.
- Added JSON import, per-model defaults, and date-grouped AI Benchmarks results with direct links to local reports.
- Added offline public-reference preparation and explicit review before the optional submission.
- Added opt-in, per-test cooling controls with 10–100% targets, a 70% initial selection, thermal safety, and automatic restoration.

## 2026-12-06 — Original NormieBench reports

- Python now saves the original NormieBench JSON shape and starts with a Local or Submit choice. Both choices save a report; public submission still requires explicit review.

## 2026-12-06 — Benchmark optimization and Windows setup

- Added a model-only optimization sweep in Benchmark Control. The local queue compares Vulkan and SYCL on detected hardware and can save each backend’s fastest stable settings for that model.
- Added a loopback Benchmark Control page for Windows 11 with local GGUF selection, CUDA sweeps, GPU temperature pause and retry, local JSON reports, and saved model presets.

## 2026-12-06 — Windows control pages

- Added Windows status, saved benchmark results, model management, and local chat pages. Benchmark Control also supports manual CUDA settings and per-model presets. Model Manager saves local Ollama context, keep-alive, and generation options.
- Added opt-in access for a private LAN address and subnet so users can reach the local pages from another device.
- Reworked the portable pages around HAL's status dashboard, benchmark form and report table, model controls, and chat layout. The dashboard shows local hardware readings and chat history stays in the browser.
- Added public catalog search and reviewed local Ollama downloads, advanced local chat settings and transcript controls, retained hardware history, report comparisons, and a scheduled benchmark queue. Added JSON settings import and replay previews, and support for paired CUDA and Vulkan sweeps on the same monitored NVIDIA GPU.
- Added wildcard catalog search and portable coding-suite scheduling. Coding answers are generated by a local engine and graded in a pinned Docker container with networking disabled. Reports distinguish subsets, complete runs, and locally recorded failures.
- Added fixed and timed local benchmark fixture support, VRAM size filtering and verified CPU table placement listings, and read-only WMI sensor discovery for Windows hardware monitors.
- Added an optional llama.cpp build picker for verified alternate engines on the selected GPU and backend.
- Documented how to verify CPU temperature on Windows and switch to Libre Hardware Monitor's local sensor log when WMI omits the reading.
- Show the submitted model, suite, engine, and settings on Benchmark Control's running and pending tests. The review panel identifies the selected suite and displays the queue acknowledgement or error beside the submission controls.
- Added a new-conversation dialog with answer mode, GPU affinity, manual model, and browser-local workspace grouping. The dialog identifies controls that require the authenticated gateway.
- Added host-local global chat preferences loaded from private data outside the source checkout, with browser-specific instructions still supported.
- Combine imported instructions with browser and conversation instructions in one system message. Allow an 8,192-token default context for the imported instructions when the model has no saved preset.
- Aligned Alien's Status history with HAL's chart grid, shared time range and zoom, clickable legends, and live mode. The cards use the CPU, GPU, storage, fan, and power sensors available on the host.
