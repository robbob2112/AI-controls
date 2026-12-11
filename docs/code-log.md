# Development log

## 2026-12-08 — Windows benchmark setup

- List all supported coding suites and explain which grader or fixtures need setup. Keep unavailable suites out of imported and queued plans.
- Resolve a supported Python before downloading an engine. Add explicit Python and GPU name arguments for Windows systems with older interpreters or mixed Vulkan adapters.
- Document startup with a pinned engine and selection of a Radeon temperature sensor from either WMI or the Libre Hardware Monitor CSV.
- Keep benchmark plan previews available when temperature monitoring is unavailable. Explain how to configure the sensor and reject queue submission until the selected GPU reports a valid temperature.
- Record the configured adapter name on new queued jobs and local reports. If the configured GPU changes before a recorded job runs, fail that job with a clear result instead of using the replacement GPU.
- Reject saving model defaults from an optimization report recorded for a different named GPU. Keep saving available for older reports without an adapter name.
- Show the configured GPU name in benchmark plans and identify a GPU change when reviewing a saved run.

## 2026-12-08 — AI stack versions on Windows

- Serve the shared Versions & Updates page with Windows runner, package, model and graphics-driver data.
- Stage an operator-enabled Ollama update action. Verify the release size, digest and Windows publisher signature before installation, and check the running version afterward.
- Show the recorded local runner build for reports whose upstream runner tag is generic.

## 2026-12-08 — Alien external connection audit staging

- Route permitted and blocked Windows outbound audit events into a private local database. Exclude local destinations and separately flag mainland-China matches.
- Publish a limited Status summary with collector health, time and match disposition. Keep addresses and process names out of the dashboard response.

## 2026-12-08 — Alien shared chat staging

- Require TLS and sign-in for shared chat on the LAN. Keep the TLS key and password verifier outside the checkout and keep the loopback preview available for local testing.
- Add an optional WSL relay to the existing workspace protocol. Check the broker before advertising its controls and exclude PVP from Windows workspace listings and requests.
- Share the benchmark reservation with the secured chat worker and leave queued jobs pending if the reservation cannot be written.

## 2026-12-07 — Alien benchmark results

- Grouped Results by date with outcome filters, visible failure reasons, and report details and downloads.
- Added a pinned offline data fixture for BigCodeBench/101 and kept its original reference and assertions.
- Allow ten temperature cooldowns per benchmark job. Retry interrupted GPU trials and coding answers after the resume threshold, and record cooldown counts and peak temperatures in saved reports.
- Show GPU cooldown notifications on Status, including the recovery threshold, cooldown count, resumed and terminal states, and a link to the saved report.
- Show China tripwire alerts on Status. The local indicator distinguishes verified protection from unavailable enforcement, and the page can display a separate peer-host alert.
- Removed the PVP-specific deployment control from the portable AI Chat conversation-access form.
- Added opt-in public web commands for host-local chat, using the shared permissions and web reader. Chat checks the country address lists before connecting and reports blocked requests in Status.
- Preserve the Windows conversation-controls fix in the parity branch. Changes to the manual model and generation controls are saved without waiting for a message.
- Expand Alien Status charts inline on click and consolidate GPU temperature history into one card. The primary GPU core and any distinct GPU sensors retain their own lines.
- Added a Windows preview of the shared HAL chat page and SQLite backend. The preview uses a separate conversation store, discovers the installed text models for routing, and removes the PVP workspace option. It is available directly on the Windows host.
- Import the previously saved Windows global preferences into the preview database once. Existing edits to the shared instructions take precedence.
- Use the shared Model Control page in the Windows preview. The catalog and installed model list use Alien's Ollama instance, and reviewed download batches use the portable downloader.
- Expose the shared hardware inventory format from Windows using the NVIDIA GPU identity and local sensor history. Preserve unavailable sensor entries without reporting an old sample as live.
- Hide the PVP deployment option in the Windows preview. Mark controls that require an unconfigured workspace worker as unavailable and omit those tools from the model's tool list.
## 2026-12-07 — Shared runner settings and compact Status charts

- Put the local runner ports used by the model inventory, chat, and the model-control status panel in one registry. The existing ports remain the defaults. Installations can override them in `/etc/hal-controls/runners.json` using the runner IDs from `libexec/ai_runner_config.py`. The file configures callers, so the corresponding runner service must also listen on the chosen port. Restart the affected callers after changing an override.
- Arrange Status history graphs in one, two, or three columns according to window width. The manual fan controls keep their full-width row.
- Use live PCI identity and driver information for GPU inventory entries. A card swapped into a previously discovered slot now appears under its current name without refreshing the saved sensor selection. Removed GPU slots remain marked unavailable.
- Read pinned chat GPU labels and availability from that inventory. Existing conversation affinity IDs still point to their assigned runner. If a runner is pinned to a different slot, update its service and the matching mapping in `/etc/hal-controls/runner-gpus.json`.
- Keep installed models visible in Benchmark Control when a suite cannot use them. Show the reason next to the unavailable choice.
- Include a host ID, OS and architecture in saved hardware discovery. Existing hardware files continue to load.
- Make the shared chat database, page and turn script locations configurable. Use Windows process cancellation when the shared turn worker runs on Windows. The loopback staging test on Alien verified saved conversations and settings, transcript export, and a completed reply from the installed Ollama model.
- Support installations without a native llama.cpp runner, a LittleBit runtime, or dedicated GPU-pinned chat runners. The site can configure the shared chat model roles from its installed model inventory.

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
## 2026-12-06 — Catalog fit and engine selection

- Added wildcard model search and an enabled-by-default fit filter to HAL Model Control. Version sizes are compared with measured single-GPU and supported Vulkan split capacity.
- Added a reviewed alternate llama.cpp build to the NormieBench plan and queue. Preview fingerprints include the selected binary.

## 2026-12-10 — Windows installation and HAL AIPerf

Added the Windows bootstrap for shared Chat and Model Control, selectable Vulkan adapters and a fixed 32-token adapter test. Added a queued AIPerf streaming preset for the two Qwen models, with server token accounting and saved response latency and throughput.

AIPerf now reuses the standard model, duration and queue-placement controls. The queue validates installed models against Ollama capabilities, supports timed runs and records effective settings. The form identifies saved benchmark settings by source.

AIPerf now preserves the standard benchmark fields. Request concurrency, warmups and output length appear in the shared advanced settings for every suite. Controls without runner support remain visible and disabled. Browser checks cover timed, fixed, NormieBench, HumanEval+ and AIPerf selections.

## 2026-12-10 — AIPerf device selection

Connected the shared benchmark form to per-card Vulkan and SYCL runners, including queue placement, cooldown, fan and engine settings. Retained the Ollama endpoint for compatibility. Verified separate Arc devices with Qwen2.5 and the Ollama route with Qwen4.

## 2026-12-10 — Separate request and time limits

Added independent limits to HAL AIPerf and Windows Timed workload, defaulting to one measured request and ten seconds. Preserved historical time-only and count-only AIPerf jobs and corrected saved-test replay scope. Verified a measured HAL run, browser replay, and one- and two-request CUDA runs on Windows.
New HAL benchmark forms default to no queue cooldown, matching Windows. Operators can still select a cooldown explicitly.
Pending rows now offer Up, Down, and Terminate on HAL and Windows. HAL checks the displayed job identity under the queue lock before removing only that entry. Tested with a paired benchmark and cooldown plus a stale cancellation attempt.
AIPerf selection now reflects the installed 0.14.0 CLI defaults. The operator chooses a model, and the short-test limits remain available as a preset. Legacy queued jobs and replay retain their original streaming and output settings. Verified non-streaming inference on HAL and shared-form defaults and replay in Edge.
The shared AIPerf form now selects the upstream Ollama quick start and exposes input workload and tokenizer selection. The runner retains the original fixed-prompt behavior for saved jobs and records the CLI invocation for verification.
Queued and running test names open a read-only JSON parameter dialog on HAL and Windows. Verified all four views and keyboard dismissal in Edge.
Running jobs show elapsed and estimated remaining durations in HH:MM:SS. AIPerf estimates use profiling-phase completion records, and temperature-based cooldowns have no time prediction. The HAL fan override checkbox and compact percentage selector now share one line, verified at desktop and mobile widths.
AIPerf queue runtime is now visible and editable separately from measurement duration. Automatic shows the effective limit, Custom accepts seconds, and Disabled removes the queue deadline and dedicated endpoint lifetime limit. Verified short custom expiry and disabled completion through HAL’s live queue.
New AIPerf jobs default to a one-hour total queue runtime. The form and broker use 3600 seconds independently of measurement duration. Verified automatic, custom and disabled settings.
Expanded the Optimize settings tooltip with platform-specific trial scheduling, screening, and winner selection. Verified hover and keyboard focus on both forms.

## 2026-12-11 — Simple new conversations

New conversation focuses the first question and sends it through the existing chat message path. Advanced expands routing, model, workspace and access settings while preserving the question. Verified both paths in Edge with a simulated chat API.
