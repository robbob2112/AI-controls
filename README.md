# AI Controls

## Install on Windows

Clone this repository. In an administrator PowerShell opened in the cloned folder, run:

```powershell
.\Install-AIControls.ps1
```

The installer checks Python and Ollama, installs missing prerequisites with WinGet, verifies the official llama.cpp downloads, starts the shared interface on loopback and opens it in your browser. Keep the launcher running while using the interface. Settings and reports are stored under the current user's LocalAppData. Rerunning the command opens the running instance. If Windows script policy blocks local scripts, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-AIControls.ps1` for that process only.

Benchmark Control prefers NVIDIA CUDA where detected. The GPU selector also offers adapters detected by the Vulkan runtime. The 32-token GPU test measures prompt ingestion and generation on the selected adapter. Longer runs require a matching temperature sensor. Installers can use `-Engine` and `-VulkanEngine` to select reviewed local executables.

On HAL, choose **AIPerf · chat** in Benchmark Control to queue a chat test. Select any installed chat-capable Ollama model. Selecting AIPerf loads the [upstream quick start](https://github.com/ai-dynamo/aiperf#quick-start): granite4:350m on Ollama, ten streaming requests at concurrency one, generated inputs, no time limit or warmup, and model-defined output length. Install granite4:350m in Model Control. The runner reads the ibm-granite/granite-4.0-micro tokenizer files from /opt/hal-aiperf/tokenizers/granite4 (verified revision 56111ae135df9c53a78c99028e7bc24035a9e979). Each run saves its CLI arguments in aiperf-command.json. Use the short-test button for one request and ten seconds. Adjust either limit independently. Leave the request count blank for a time-only run, or select No time limit for a count-only run. Warmup requests are separate. Windows Timed workload also defaults to one request and ten seconds. Advanced settings control concurrency, warmup requests and the output cap. Results record the completed request count, median latency to first token, end-to-end latency and output rate. Select an Arc Pro B65 and a Vulkan or SYCL backend to use a dedicated model server with the selected engine settings. The HAL runner expects the corresponding llama.cpp installations under /opt/hal-aiperf/engines/{vulkan,sycl}, each with bin/llama-server. Select **Ollama auto** for models that require the Ollama runtime, including the tested Qwen4 model.

Source snapshot of AI Chat, Model Control, the status dashboard, hardware monitoring and cooling, and Benchmark Control.

- `share/` contains the AI Chat, Model Control and Benchmark Control web interfaces.
- `dashboard/` contains the status and benchmark results pages, chart code and dashboard server.
- `libexec/` contains the gateway, chat runtime, catalog and model-management code, hardware and cooling services, and benchmark queue and profiles.

This is a source export from a Linux installation. It expects locally configured inference services, authentication and TLS, hardware interfaces, data directories, benchmark fixtures, and optional lab or workspace services. Example IP addresses in the source use the documentation-only 192.0.2.0/24 range. Set the addresses and service configuration for your deployment. Local credentials, account data, model checkpoints, private configuration and operational records are excluded.

## Local AI Controls on Windows 11 and Linux

The portable entry point serves the same Status, Benchmark Control, Results, Model Manager, and AI Chat
pages on both platforms. It supports CUDA and Vulkan engine binaries, GPU temperature monitoring,
manual benchmark settings, and per-model optimization presets. Model Manager and AI Chat use a local Ollama instance.
The portable pages follow the gateway's layout and surface the local machine's hardware and enabled features.
The status dashboard retains seven days of minute samples from supported temperature, utilization, power, and
memory sensors. Portable AI Chat saves conversations, workspace groups, and browser-specific instructions
in the browser. Its workspace groups organize conversations. The authenticated gateway provides access
to repositories, files, and tools separately.

To apply existing global chat instructions on the host itself, place a UTF-8 `chat-global-preferences.json`
in the reports directory. Use a `preferences` array of strings and an `instructions` string. Keep this
file outside source control. Open AI Chat directly on that host to use the private preferences. Other
LAN clients can supply their own browser-specific instructions.

Status displays the local China tripwire when a local monitor publishes `cn-tripwire-status.json`
in the reports directory. To display a peer's alert alongside it, set its private IPv4
`/api/cn-tripwire` URL in the `url` property of `cn-tripwire-peer.json`. The peer must allow the
Status page's origin for this endpoint. The indicator marks enforcement unverified when it has no
fresh data.

When opened on the host, portable AI Chat supports explicit public web requests with `/search query`
or `/read https://example.com`. Enable Internet in Conversation access for that chat. If site
restriction is enabled, list the hostnames needed for the request, including `html.duckduckgo.com`
for search. Empty restricted lists deny all sites. The host needs its reviewed mainland-China
IPv4 and IPv6 prefix files as `cn-v4.txt` and `cn-v6.txt` in the reports directory.
Public web requests check those addresses before connecting. This applies to chat traffic only.
Linux BMC cooling and the authenticated multi-host gateway are configured separately.

On Windows, install Python 3.12 or later with its `py` launcher, your GPU driver, and optionally Ollama.
The launcher checks the Python version before downloading an engine. If `py -3` points to an older
installation, it tries `py -3.12`. Use `-Python 'C:\path\to\python.exe'` to select an installed
Python 3.12 or newer explicitly.
For CPU, motherboard, and storage sensor graphs, install
[Libre Hardware Monitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases)
with the signed [PawnIO driver](https://pawnio.eu/). Start Libre Hardware Monitor so AI Controls
can read its WMI data. NVIDIA GPU temperature remains available from the NVIDIA driver.
From the checkout, this command selects a backend, downloads and verifies the official engine,
uses the detected physical CPU core count, and starts the local page:

```powershell
.\windows\Start-AIControls.ps1 -GetEngine -StartOllama -ModelsDirectory 'C:\models'
```

Omit `-StartOllama` if you don't use Ollama, or pass `-Engine 'C:\tools\llama.cpp\llama-bench.exe'`
instead of `-GetEngine` to use an existing reviewed engine. `-ModelsDirectory` is only needed for additional
GGUF folders. Installed Ollama and LM Studio weights are discovered automatically.

On a Windows PC with both integrated graphics and a Radeon, select the discrete adapter by name:

```powershell
.\windows\Start-AIControls.ps1 -GetEngine -Backend vulkan -GpuName 'R9700'
```

The launcher matches the name reported by the engine. A unique name stays tied to the physical
adapter when the Vulkan device order changes. For a background task, use the same Windows account
and pass `-Engine` with the already verified local engine instead of downloading a release at boot.
Keep the foreground instance closed when testing the background task so it can bind the same port.
Confirm the selected device and temperature on Status after it starts.

On Linux, install Python 3.12+, `lscpu`, a reviewed `llama-bench` build, and optionally Ollama. The launcher
finds the engine in `PATH`. Set `AI_CONTROLS_LLAMA_BENCH` to an absolute engine path to override it.

```bash
bash windows/start-ai-controls.sh --models-dir /path/to/models --reports ./benchmark-reports
```

Open [Benchmark Control](http://127.0.0.1:8765/) and choose defaults, manual settings, or **Optimize settings**.
**Status** shows hardware and temperature. **Results** lists saved reports with JSON downloads.
With Ollama on `127.0.0.1:11434`, **Model Manager** loads and unloads installed models and saves their
context, keep-alive, and generation settings. It lists local GGUFs separately and can search Ollama, Hugging Face,
ModelScope, and GitHub. Opening the page does not contact model publishers. Search and download requests
contact the selected catalog only when you initiate them. Review the model variant before downloading.
Search accepts `*` and `?`. **Fits GPU memory** is checked by default and can be cleared to browse larger variants.
Downloadable variants and installed models are filtered using the detected GPU memory
with 10% reserved for context and runtime buffers. Catalog families are navigation entries. Their versions are
filtered when opened. Publisher sizes are estimates, and other programs can further reduce available VRAM.
If a native model uses a CPU-resident lookup table, pass the local registry as `-SplitModels` (Windows) or
`--split-models` (Linux). Each entry has a `name`, a `gpu_weights` array of verified GGUF paths, and a
`cpu_tables` array of verified GGUF paths. The registry is local deployment configuration.

**AI Chat** supports manual and size-based model selection, generation overrides, CPU-only mode, local
instructions, text attachments, image attachments for compatible vision models, transcript downloads,
and branching with selected messages. Local chat
does not request external catalogs or search services during inference.

**Benchmark Control** previews the workloads and settings before queueing a test. It accepts benchmark JSON
as a source of supported settings and lists fields it could not apply. Queue entries can start later, be
reordered or removed, and cool the GPU toward its starting temperature. Results can be reopened for replay
using the currently installed engine. If a reviewed Vulkan build exposes the same NVIDIA card as CUDA,
pass its `llama-bench.exe` with `-VulkanEngine` to select either backend or queue both optimization sweeps
sequentially. On Linux the equivalent option is `--vulkan-engine`.
Register additional reviewed llama.cpp binaries with `-AlternateEngine 'release label=C:\path\llama-bench.exe'`
or repeated `--alternate-engine LABEL=PATH` options on Linux. Benchmark Control shows the picker when
the selected backend has multiple builds on the detected GPU. The configured default stays selected
until you choose another build. Reports record the chosen build.

### Standardized coding suites on the portable pages

Benchmark Control lists the supported suites and shows the setup requirements for unavailable
suites. NormieBench can run once a compatible local model, engine, and GPU temperature source
are ready. The coding suites become selectable after their required datasets and graders are configured.

Install Docker on Linux or in a WSL distribution. Pre-pull the reviewed [official EvalPlus grader](https://github.com/evalplus/evalplus#code-correctness-evaluation-humaneval-or-mbpp)
and use the image's immutable `repo@sha256:…` reference. Save the official [HumanEval+ dataset](https://github.com/evalplus/humanevalplus_release/releases/tag/v0.1.10)
as `HumanEvalPlus-v0.1.10.jsonl.gz` and the [MBPP+ dataset](https://github.com/evalplus/mbppplus_release/releases/tag/v0.2.0)
as `MbppPlus-v0.2.0.jsonl.gz` in the fixtures directory. Keep the matching `llama-server` next to each benchmark engine.
Launch with `-EvalPlusFixtures`, `-EvalPlusImage`, and `-EvalPlusDistro` on Windows or the corresponding
`--evalplus-fixtures` and `--evalplus-image` options on Linux. The server validates the fixture digests
and the grader runs offline with only the current trial mounted. Choose a task limit for a short trial,
or leave it at zero for the full release. Subset scores are marked in Results.

To make BigCodeBench Instruct available, place the verified v0.1.4 Instruct fixture in the same directory
as `bigcodebench-v0.1.4.jsonl.gz` and pass the official grader's immutable reference with `-BigCodeBenchImage`
or `--bigcodebench-image`. The expected fixture digest is recorded in `windows/standardized.py`.
Runs that include BigCodeBench/101 also need the [CMU Boston data file](https://lib.stat.cmu.edu/datasets/boston)
saved as `bigcodebench-boston.txt` in that directory. Its pinned SHA-256 is
`1df1f5ccfcd1cb9e8f9eaa2c871bb3355eafdde755267bcd593f817b21b92a7b`.
The offline grader uses these same bytes for the reference and the model answer for this case.

For LiveCodeBench, place `test.jsonl` and `test2.jsonl` through `test6.jsonl` from the pinned
[code-generation dataset revision](https://huggingface.co/datasets/livecodebench/code_generation_lite/tree/0fe84c3912ea0c4d4a78037083943e8f0c4dd505)
in a `lcb-release-v6` directory under the fixtures directory. Pass a clean
[reviewed grader checkout](https://github.com/LiveCodeBench/LiveCodeBench/tree/28fef95ea8c9f7a547c8329f2cd3d32b92c1fa24)
with `-LiveCodeBenchSource` or `--livecodebench-source`. The dataset and grader checkout are mounted read-only.

If you have the reviewed 99-case workload fixtures, use `-FixedFixtures` or `--fixed-fixtures` to add
fixed and timed workloads. The folder must contain `mbpp20.json`, `gsm8k50.json`, and `hal-tool20.json`.
The included runner checks their hashes before use. Tool cases compare requested call text with the fixture
and execute no tools. Timing uses the local llama.cpp response metrics.

For NVIDIA CUDA, the installed driver supplies `nvidia-smi`. The Windows status page also reads exposed
temperatures, fan speeds, and other available sensors from the WMI provider of
[Libre Hardware Monitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases) or
[Open Hardware Monitor](https://openhardwaremonitor.org/documentation/). Prefer a maintained sensor provider.
Microsoft identifies the original Open Hardware Monitor's WinRing0 driver as [vulnerable](https://support.microsoft.com/en-us/windows/security/threat-malware-protection/microsoft-defender-antivirus-alert-vulnerabledriver-winnt-winring0).
For Vulkan on Windows, use the `Identifier` of the matching GPU core temperature sensor with
`-Backend vulkan -LhmSensor '<identifier>'`. To list candidates from Libre Hardware Monitor:

```powershell
Get-CimInstance -Namespace root/OpenHardwareMonitor -ClassName Sensor |
  Where-Object SensorType -eq 'Temperature' | Select-Object Name, Identifier, Value
```

If your release publishes to `root/LibreHardwareMonitor`, use that namespace in the same query.
If the app displays readings that WMI does not publish correctly, turn on **Options → Log Sensors**
in Libre Hardware Monitor and pass the folder that contains its CSV with `-LhmLogDirectory`.
Use `-LhmSensor` for the discrete GPU Core identifier, including when the reading comes from the CSV.
To find it without WMI, start with `-LhmLogDirectory`, then inspect the temperature sensors returned by
`http://127.0.0.1:8765/api/status` under `monitor.sensors`. Restart with the selected identifier to enable
Vulkan benchmarking. Keep Libre Hardware Monitor running and confirm the live temperature in Status.
Open Status and select a reading from **Hardware monitor sensors** in the history chart. The sensors
that appear depend on which readings the driver exposes for your hardware.

On Linux Vulkan, pass `--backend vulkan --temperature-file /path/to/the/gpu/temp1_input` to read the correct
GPU’s `hwmon` sensor. The temperature should be in degrees Celsius or millidegrees Celsius. The Vulkan
benchmark needs a configured sensor so it can enforce the temperature cutoff.

When a benchmark reaches its GPU temperature cutoff, it stops the GPU process, waits for the configured
resume temperature and retries the interrupted trial or answer. Completed work is retained. Each job allows
ten cooldowns. A further cutoff ends the job and saves the thermal details in the local report.

The app listens on loopback by default, uses local model files, and writes reports to the selected folder. It does not submit results. The GPU temperature defaults are 83 °C to stop a trial and 74 °C to resume. A run that crosses the cutoff is retried after cooling. Set `--stop-temp` and `--resume-temp` to use thresholds appropriate for your hardware. Stop the page with Ctrl+C in the terminal that started it.
On Windows, pass `-StopTemp` and `-ResumeTemp` to the PowerShell launcher to set those thresholds.
Point the benchmark model selector at GGUF files supported by your `llama-bench` build. Models that require a
separate lookup table and model-specific server flags need a compatible inference server.

To allow LAN access, pass the host's private IPv4 address and the local subnet using `-LanAddress` and
`-LanSubnet` on Windows or `--lan-address` and `--lan-subnet` on Linux. Open the chosen TCP port in
the host firewall for that subnet on the private interface. Clients use the host's numeric LAN address.
LAN devices on the allowed subnet can control benchmarks and models over HTTP, including model downloads
and removals. Enable this option on a trusted network.

### Shared chat preview on Windows

Add `-SharedChat` and a separate `-Reports` folder to your usual Windows launch command to try the shared
chat and Model Control pages on the Windows host. The launcher creates an isolated Python environment
and installs Pillow for image attachments. Open AI Chat locally on the selected port at `/llama/`.
The preview stores conversations in `shared-chat.sqlite` and imports an existing
`chat-global-preferences.json` from the selected reports folder once.

Shared chat on the LAN requires `-LanAddress`, `-LanSubnet`, `-TlsCert`, `-TlsKey`, and `-LanLogin`.
Use a certificate that covers the LAN address and that your browsers trust. Create a password verifier
locally with `py -3 windows/lan_auth.py PATH_TO_VERIFIER` and pass its path with `-LanLogin`.
Store the verifier and TLS private key outside the checkout with access limited to the operator and
AI Controls service account. Browse to `https://LAN_ADDRESS:PORT/llama/` to sign in.

Workspace tools are optional. `-WorkspaceWsl DISTRO` connects to a provisioned HAL-compatible
workspace worker inside that distribution. The distro needs the restricted `hal-gateway` service
identity, its broker socket at `/run/hal-studio/worker.sock`, and `libexec/ai-studio-relay.py` installed
as `/usr/local/libexec/ai-studio-relay.py`. Use a separate, isolated worker and workspace configuration.
The Windows launcher checks the broker before serving chat. PVP stays unavailable on Windows.

Versions & Updates lists installed models and templates, runners, ports, tools, and Windows graphics
drivers. It checks official release metadata daily and uses Windows Update for display-driver offers.
Pass `-AllowStackUpdates` to enable updates for the Windows Ollama installation. Updates require
loopback access or an authenticated HTTPS LAN session. Use the Update button when benchmarks and
chat are idle. The service verifies the published digest and Ollama publisher signature before running
the vendor installer. The setting is off by default.

### External connection auditing on Windows

From administrator PowerShell, run `windows/Install-EgressAudit.ps1` with `-Python` pointing to
a machine-wide Python Software Foundation installation under Program Files and `-ChinaList`
pointing to the reviewed IPv4 and IPv6 country prefix lists. Use `-Lan` for additional locally
routed public prefixes. The installer enables Filtering Platform Connection auditing and checks
that the scheduled collector can read the Security log. This audit category can generate high
event volume in the Windows Security log. The collector excludes inbound and local traffic,
retains 30 days of connection metadata in its administrator-only SQLite database, and publishes
only health, time and China-match disposition on Status. It observes Windows events and does
not install firewall block rules.

To stop collection, remove the **AI Controls External Connection Audit** task and restore the
subcategory's previous success and failure flags from `private/previous-policy.txt` in the
installed `AI Controls Egress` directory. The `1` bit indicates success auditing and `2` indicates
failure auditing. Uninstalling the collector does not remove existing firewall rules.

## Linux dependencies

Model Control supports `*` and `?` in its search. **Fits GPU memory** is enabled by default and uses the detected
GPU sizes with a 10% reserve. Versions may fit one GPU or a supported two-GPU Vulkan split.
To enable a reviewed alternate SYCL or CPU llama.cpp build for NormieBench, set `AI_CONTROLS_ALT_SYCL_ENGINE`
to its absolute `llama-bench` path in both the benchmark broker and queue worker environments.

| Component | Required on the target Linux host |
| --- | --- |
| Dashboard and AI Chat | Python 3.12+, SQLite, the dashboard and gateway source, and locally provisioned HTTPS certificate and key. Linux exposes hardware readings through sysfs and procfs. |
| Model Control | Ollama with a working local model store and outbound HTTPS for the public Ollama and Hugging Face catalogs and downloads. |
| GPU benchmarks | A supported GPU driver and render device, systemd, Ollama with Vulkan for Vulkan profiles, and a compatible llama.cpp build with Intel oneAPI for SYCL profiles. |
| Benchmark grading | The fixtures expected by the selected runner and its sandbox tools. Check the profile source for fixture paths, filenames, and formats before enabling it. |
| Optional services | A compatible BMC and local cooling configuration for fan control, a native llama.cpp router for separately registered GGUF models, and the LittleBit checkpoint with its PyTorch/Transformers environment for the CPU profile. |

The hardware IDs, ports, service names and paths reflect the original deployment layout. Adapt them before installation. The export does not bundle package locks, production service units, benchmark datasets, or model weights.

## How to use

1. Clone this repository on the target Linux host. If you have a local assistant with shell access, paste [the setup prompt](SETUP-PROMPT.md) into it from the clone. The prompt tells it to inspect your existing setup and configure the supported components.
2. Run `sudo python3 libexec/ai_branding.py` to choose the AI name. It saves the choice to `/etc/hal-controls/assistant-name`. Omit this step to use **Local AI**.
3. Start with a working Ollama instance and verify its loopback model inventory at `http://127.0.0.1:11434/api/tags`. Inventory your GPUs, drivers, VRAM, and available ports.
4. Stage the dashboard, gateway, and web assets in the paths expected by the source, or adjust the paths and URLs for your deployment. Configure local authentication, HTTPS, state directory permissions, and the benchmark broker socket before exposing controls. Start the dashboard and read-only monitoring first, then enable AI Chat and Model Control.
5. Open the status dashboard to check hardware readings. In **Model Control**, search a source, choose a variant, review its specs, and select **Download and register**. Open **AI Chat** and choose an installed model.
6. In **Benchmark Control**, pick the model, GPU, backend, workload, and duration. Start with a short supported test. Check the results page for run status, measurements, and failure details. Enable cooling control and additional benchmark profiles after validating their hardware assumptions and dependencies.

### Local benchmark suites

Install the included `normiebench/` source at `/opt/normiebench/`, or update
the corresponding path in `libexec/normiebench_control.py`. Stage reviewed
local llama.cpp builds and GGUF model files before enabling runs. Install
Bubblewrap and configure the unprivileged `benchmark` service account with
access to the selected render devices and the dedicated report directory.
As with the existing profiles, adapt the example PCI addresses, loader
paths, and service account names to your installation.

The coding suites need separate official datasets and local grader
environments. See `normiebench/runner/evalplus_local.py` for the versioned
dataset paths and prerequisites. A local suite can be previewed and added to
the shared queue. Reports stay local unless the operator explicitly approves
the exact payload from a separately qualified public reference run.

To compare supported GPU settings for a model, select it and choose **Optimize settings**. Review the Vulkan and SYCL plan, queue it, and wait for the stable winners. **Save settings for this model** stores each backend’s winning settings for subsequent runs of that model.

## First-time monitoring setup

On the target Linux host, run `python3 dashboard/hardware_inventory.py --setup` once with permission to write `/var/lib/hal-monitor/discovered-hardware.json`. Install `pciutils` to resolve GPU model names. The scanner falls back to PCI IDs. Setup reads hardware data and saves the inventory locally.

Open **Discovered hardware** on the status dashboard to see GPU models, drivers, and live readings for the saved sensor and fan channels. Missing devices show as unavailable. Rerun setup after hardware changes. Kernel labels are used when available. A raw fan channel may still need a physical label. Historical charts and fan controls use their existing configuration.

## Coding style

Use descriptive names, clear control flow, and comments that explain why a hardware or protocol
constraint matters. Keep service configuration and credentials out of source. Prefer small changes
that preserve existing routes and file formats. Format Python with Black at 100 columns. Format
JavaScript, CSS and HTML with Prettier at 100 columns and preserve HTML whitespace semantics.
Run checks locally before pushing. This repository does not require GitHub CI.

### Installed models and download sources

AI Chat, Model Control, and Benchmark Control share one installed-model catalog. It reads the Ollama registry, registered llama.cpp presets, and the optional LittleBit service live. There is no second installed-model database to reconcile. An imported model is registered in Ollama and appears in the shared catalog when its capabilities can be detected.

Model Control searches Ollama, Hugging Face GGUF, ModelScope GGUF, and GitHub release GGUF. For ModelScope and GitHub, you can enter a specific public repository as `owner/repository`. These sources import supported single-file GGUF assets into Ollama. Catalog discovery is separate from the installed inventory.

### External web search

Enable Internet for the conversation. Google Search uses Gemini Flash-Lite and shows the provider's original answer, citations, and suggestions. Create a Gemini key in a project with Search grounding access, then place it in `/etc/ai-controls/gemini-search.key` on the server. Make the file readable only by the administrator and the chat service account. Keep it out of Git. If the project uses prepaid billing, consult the billing settings before enabling auto-reload. DuckDuckGo HTML is the fallback and may require human verification. Restricted conversations must allow `generativelanguage.googleapis.com` and/or `html.duckduckgo.com` for the corresponding providers.
