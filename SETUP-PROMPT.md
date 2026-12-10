# Paste this into your local AI

Set up AI Controls on my Linux host using the code in this checkout. If the checkout is missing, clone https://github.com/robbob2112/AI-controls.git into a new directory. I already run a local AI stack. Keep existing inference services, model files, and application settings intact.

1. Read the README and inspect how the gateway, dashboard, model catalog, benchmark broker, and queue start. Identify bundled modules and external dependencies. Treat historical paths and example addresses as configuration to adapt to my host.
2. Inventory the OS, Python version, systemd, Ollama URL and model storage, GPUs and VRAM, drivers and render nodes, available ports, and telemetry sensors. Check which features my setup actually supports.
3. Ask me what to call the AI and run the naming setup command from the README. Stage an installation that reuses my inference service where possible. Locate the needed app assets, runtime paths, systemd services, users or groups, and socket permissions. Create local service configuration as needed. Use a local secret store or restricted config for authentication and TLS material. Never put real credentials or host-specific settings into the Git repository.
4. Run the first-time monitoring setup command from the README. Check the saved inventory against the host, then start with the dashboard and read-only telemetry on loopback. Then validate the authenticated gateway, AI Chat, and Model Control against the existing Ollama inventory. Keep unattended public access disabled. Ask before privileged changes or exposing the service to other devices.
5. Keep fan writes disabled until I approve them and you verify sensor and fan mappings. Enable each benchmark profile only after checking its fixtures, sandbox, backend, device mapping, and cooling telemetry. Use a short test on a supported GPU when I approve running one. Preserve existing models and benchmark history.
6. Report the URLs, local config paths, enabled features, verification results, and remaining blockers. Include how to stop or roll back any services you added. If you lack shell access, give me the exact commands for the current step and wait for their results.

For optional local benchmark suites, follow the Local benchmark suites
section of README.md. Keep datasets, engine binaries, machine identifiers,
and generated reports outside the source checkout. Verify the offline suite
preview and queue execution before enabling the public submission control.

## Windows 11 Benchmark Control

Set up the Windows 11 Benchmark Control page from this AI Controls checkout. Read the Windows instructions in README.md. Verify Python, NVIDIA driver visibility, `nvidia-smi` temperature readings, and the checksum of an official or reviewed local Windows CUDA llama.cpp engine. Use my installed model files, keep the server on loopback, and verify the model list and the GPU shown on the page. Save reports locally. Keep the documented temperature stop and resume thresholds unless my hardware or preferences call for different values. Report how to open and stop the page.

Verify the Windows Status and Results pages. If I use Ollama, keep it on loopback and verify Model Manager can show installed and loaded models, save load settings, and unload a test model. Verify that AI Chat uses the local Ollama instance.

For additional hardware history, install Libre Hardware Monitor with the signed PawnIO driver using the
official links in README.md. Compare the CPU Package temperature in the monitor with the reading in AI
Controls. If WMI omits the sensor or reports zero, enable **Options → Log Sensors** and start AI Controls
with `-LhmLogDirectory` set to the folder containing the sensor CSV. Verify a fresh CPU Package sample
in the Status history chart. Keep endpoint protections enabled.

For the Windows quick installation, run the root Install-AIControls.ps1 from the clone. Open the five local pages and verify the selected GPU using the 32-token GPU test.
