# Development log

## 2026-12-07 — HAL network alert

- Show the latest logged outbound mainland-China firewall block on Status. The public summary includes its time while full event diagnostics stay in the kernel journal.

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

## 2026-12-06 — Catalog fit and engine selection

- Added wildcard model search and an enabled-by-default fit filter to HAL Model Control. Version sizes are compared with measured single-GPU and supported Vulkan split capacity.
- Added a reviewed alternate llama.cpp build to the NormieBench plan and queue. Preview fingerprints include the selected binary.
