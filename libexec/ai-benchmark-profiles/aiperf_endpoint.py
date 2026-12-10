"""Launch a device-isolated OpenAI-compatible endpoint for a queued AIPerf run."""
from contextlib import contextmanager
import json
from pathlib import Path
import os
import signal
import subprocess
import time
from urllib.request import urlopen

CARDS = {"b65": ("0000:04:00.0", 19553), "b65-1": ("0000:09:00.0", 19554)}
ROOT = Path("/opt/hal-aiperf/engines")


@contextmanager
def endpoint(job):
    if job["gpu"] == "server":
        yield "http://127.0.0.1:11434", {}
        return
    pci, port = CARDS[job["gpu"]]
    render = Path("/dev/dri/by-path") / f"pci-{pci}-render"
    if not render.is_char_device():
        raise ValueError("The selected GPU is unavailable")
    backend = job["backend"]
    engine = ROOT / backend / "bin/llama-server"
    model = Path("/data/ollama/models/blobs") / ("sha256-" + job["weight_digest"])
    with model.open("rb") as stream:
        if stream.read(4) != b"GGUF":
            raise ValueError("The installed model weights are unavailable")
    tuning = {"context":8192,"threads":8,"batch":512,"flash":"auto","kv":"f16",
              **job.get("tuning", {})}
    slots = job.get("settings", {}).get("concurrency",1)
    args = [str(engine),"--model",str(model),"--alias",job["model"],"--host","127.0.0.1",
            "--port",str(port),"-ngl","99","--split-mode","none","--device",
            "SYCL0" if backend=="sycl" else "Vulkan0","-np",str(slots),
            "-c",str(tuning["context"]*slots),"-t",str(tuning["threads"]),"-tb",str(tuning["threads"]),
            "-b",str(tuning["batch"]),"-ub",str(min(tuning.get("microbatch",512),tuning["batch"])),
            "-fa",tuning["flash"],"-ctk",tuning["kv"],"-ctv",tuning["kv"],"--jinja"]
    unit="hal-aiperf-"+job["gpu"]+".service"
    env={"LD_LIBRARY_PATH":str(engine.parent)+":"+str(ROOT/backend/"local")}
    if backend=="sycl":
        env.update(ONEAPI_DEVICE_SELECTOR="level_zero:gpu",UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS="1")
        for key,var in [("sycl_graph","GGML_SYCL_ENABLE_GRAPH"),("sycl_xmx","GGML_SYCL_ENABLE_XMX_ESIMD")]:
            if key in tuning: env[var]="1" if tuning[key]=="on" else "0"
        args=["/bin/bash","-c",'source /opt/intel/oneapi/setvars.sh >/dev/null 2>&1; exec "$@"',"sycl",*args]
    else:
        env["VK_DRIVER_FILES"]="/usr/share/vulkan/icd.d/intel_icd.x86_64.json"
    props=["User=ollama","DevicePolicy=closed",f"DeviceAllow={render} rw","NoNewPrivileges=yes",
           "CapabilityBoundingSet=","IPAddressDeny=any","IPAddressAllow=127.0.0.1/32","TimeoutStopSec=10"]
    runtime = job.get("queue_runtime_seconds", job["timeout_seconds"]+440)
    if runtime:
        props.append(f"RuntimeMaxSec={runtime+30}")
    url=f"http://127.0.0.1:{port}"
    subprocess.run(["systemd-run","--collect","--unit",unit,*["--property="+p for p in props],
                    *["--setenv="+k+"="+v for k,v in env.items()],*args],check=True)
    try:
        for _ in range(240):
            if subprocess.run(["systemctl","is-active","--quiet",unit]).returncode:
                raise RuntimeError(f"{backend} model server stopped during startup on {pci}")
            try:
                with urlopen(url+"/health", timeout=2) as response:
                    if json.load(response).get("status")=="ok": break
            except OSError: pass
            time.sleep(0.5)
        else: raise RuntimeError("Model server did not become ready")
        pid=subprocess.check_output(["systemctl","show",unit,"-p","MainPID","--value"],text=True).strip()
        actual=render.resolve()
        if not any(fd.resolve()==actual for fd in Path("/proc",pid,"fd").iterdir()):
            raise RuntimeError("Could not verify the selected GPU render device")
        yield url, {"pci":pci,"render_device":actual.name,"backend":backend,"tuning":tuning}
    finally:
        subprocess.run(["systemctl","stop",unit],check=False)
