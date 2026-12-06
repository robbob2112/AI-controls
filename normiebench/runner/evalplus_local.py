"""Generate coding benchmark answers on loopback and grade them locally."""
import argparse
from datetime import datetime, timezone
from itertools import islice
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

SUITES = {
    "humaneval": ("HumanEval+", "v0.1.10", "HumanEvalPlus-v0.1.10.jsonl", 164),
    "mbpp": ("MBPP+", "v0.2.0", "MbppPlus-v0.2.0.jsonl", 378),
    "bigcodebench": ("BigCodeBench Instruct", "v0.1.4", None, 1140),
    "livecodebench": ("LiveCodeBench", "release_v6", None, 1055),
}
BASE = Path("/scratch/b65-model-testing/standardized")
CACHE = Path("/home/benchmark/.cache/evalplus")
SERVER = Path("/opt/llama.cpp/bin/llama-server")
REPORTS = Path("/var/lib/hal-benchmarks/normiebench")
VENV = BASE / "evalplus"
LIBRARIES = ("/opt/intel/oneapi/2026.1/lib", "/opt/intel/oneapi/dnnl/2026.0/lib",
             "/opt/llama.cpp/local")
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LIVE_FILES = tuple(f"test{number}.jsonl" for number in ("", 2, 3, 4, 5, 6))
LIVE_DATA = BASE / "lcb-release-v6"
LIVE_SOURCE = BASE / "livecodebench"
BIGCODE_DATA = BASE / "bigcodebench-v0.1.4.jsonl"
BIGCODE_IMAGE = ("docker.io/bigcodebench/bigcodebench-evaluate@"
                 "sha256:1327bddf60be9bc241648c59e6060cac4ca50248a0588ab735cd0200b17cc8c2")


def runnable_suites():
    suites = [name for name, (_, _, file, _) in SUITES.items() if file and (CACHE / file).is_file()]
    if (LIVE_DATA / "verified").is_file() and (LIVE_SOURCE / "lcb_runner/evaluation").is_dir():
        suites.append("livecodebench")
    if (BASE / "bigcodebench-local-verified").is_file() and BIGCODE_DATA.is_file():
        suites.append("bigcodebench")
    return suites


def read_live_tasks(directory):
    for name in LIVE_FILES:
        with (directory / name).open(encoding="utf-8") as source:
            for line in source:
                yield json.loads(line)


def live_prompts():
    for task in read_live_tasks(LIVE_DATA):
        starter = task["starter_code"]
        instruction = "Use the given starter code.\n```python\n" + starter + "\n```" if starter else (
            "Read from standard input and write to standard output.")
        yield {"task_id":task["question_id"],
               "prompt":task["question_content"]+"\n\n"+instruction+"\nReturn the answer in a Python code block."}


def bigcode_prompts():
    with BIGCODE_DATA.open(encoding="utf-8") as dataset:
        for line in dataset:
            task = json.loads(line)
            yield {"task_id":task["task_id"], "prompt":task["instruct_prompt"]+"\nReturn Python code only."}


def api(port, route, payload=None, timeout=4):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(f"http://127.0.0.1:{port}{route}", data,
                                     {"Content-Type": "application/json"})
    with HTTP.open(request, timeout=timeout) as response:
        return json.load(response)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def server_arguments(config, selected, port):
    return [
        str(SERVER), "-m", config["model_path"], "--alias", "hal-evalplus",
        "--host", "127.0.0.1", "--port", str(port), "-np", "1", "--jinja", "--no-agent",
        "-ngl", "99" if selected else "0", "-t", str(config["threads"]),
        "-b", str(config["batch"]), "-ub", str(config["microbatch"]),
        "-fa", config["flash"], "-c", str(config["context"]),
        "-ctk", config["kv"], "-ctv", config["kv"],
    ]


def generate(directory, tasks, config, selected):
    from evalplus.sanitize import sanitize
    port = free_port()
    files = directory / "samples.jsonl"
    env = {"PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": ":".join(LIBRARIES)}
    if selected:
        device = selected.rsplit("L", 1)[1]
        env["ONEAPI_DEVICE_SELECTOR"] = f"level_zero:{device}"
        env["UR_L0_ENABLE_RELAXED_ALLOCATION_LIMITS"] = "1"
    log = directory / "engine.log"
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(server_arguments(config, selected, port), env=env, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                if process.poll() is not None:
                    raise RuntimeError("Local evaluation model failed to start")
                try:
                    if api(port, "/health").get("status") == "ok":
                        break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise TimeoutError("Local evaluation engine did not become ready")
            with files.open("x", encoding="utf-8") as output:
                for task in tasks:
                    response = api(port, "/v1/chat/completions", {
                        "model":"hal-evalplus", "temperature":config["temperature"],
                        "seed":config["seed"], "max_tokens":config.get("max_tokens",1024),
                        "stream":False, "cache_prompt":False,
                        "messages":[{"role":"user", "content":task["prompt"] if "entry_point" not in task
                                     else "Complete this Python function. Return Python code only.\n\n"+task["prompt"]}],
                    }, 180)
                    answer=response["choices"][0]["message"]["content"] or ""
                    solution = sanitize(answer, task["entry_point"]) if "entry_point" in task else answer
                    output.write(json.dumps({"task_id":task["task_id"],"solution":solution})+"\n")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def evaluate(directory, dataset, dataset_name):
    command=[
        "/usr/bin/bwrap","--unshare-all","--die-with-parent","--new-session","--cap-drop","ALL",
        "--clearenv","--setenv","HOME","/work","--setenv","XDG_CACHE_HOME","/work/cache",
        "--setenv","PATH","/usr/bin","--ro-bind","/usr","/usr",
        "--symlink","usr/lib64","/lib64","--symlink","usr/lib","/lib",
        "--proc","/proc","--dev","/dev","--tmpfs","/dev/shm","--tmpfs","/tmp",
        "--ro-bind",str(VENV),"/evalplus","--bind",str(directory),"/work","--chdir","/work",
    ]
    if dataset == "livecodebench":
        command += ["--ro-bind",str(LIVE_SOURCE),"/official","--ro-bind",str(LIVE_DATA),"/dataset",
                    "--ro-bind",str(Path(__file__).resolve()),"/grader.py",
                    "--setenv","PYTHONPATH","/official","/evalplus/bin/python","/grader.py","--grade-live"]
    elif dataset == "bigcodebench":
        shutil.copyfile(BIGCODE_DATA, directory/"dataset.jsonl")
        shutil.copyfile(Path(__file__).resolve(), directory/"grader.py")
        command = ["/usr/bin/podman","run","--rm","--pull=never","--network=none","--read-only",
                   "--cap-drop=ALL","--security-opt=no-new-privileges","--userns=keep-id",
                   f"--user={os.getuid()}:{os.getgid()}",
                   "--pids-limit=128","--memory=8g","--cpus=4","--tmpfs=/tmp:rw,nodev,nosuid,size=1g",
                   f"--volume={directory}:/work:Z","--workdir=/work","--env=HOME=/tmp",
                   "--entrypoint=python3",BIGCODE_IMAGE,"/work/grader.py","--grade-bigcode"]
    else:
        cache=directory/"cache/evalplus"
        cache.mkdir(parents=True)
        shutil.copyfile(CACHE/dataset_name,cache/dataset_name)
        if dataset == "humaneval":
            oracle = next(VENV.glob("lib/python*/site-packages/evalplus/eval/__init__.py"))
            fixed = directory / "evalplus-oracle.py"
            source = oracle.read_text(encoding="utf-8")
            assertion = "                            assert abs(_poly(*inp, out)) <= atol\n"
            missing = assertion + "                            continue\n"
            corrected = assertion + (
                "                            details[i] = True\n"
                "                            progress.value += 1\n"
                "                            continue\n"
            )
            # Backport the upstream find_zero accounting fix without modifying the installed grader.
            if source.count(missing) == 1:
                fixed.write_text(source.replace(missing, corrected), encoding="utf-8")
                command += ["--ro-bind", str(fixed), "/evalplus/"+str(oracle.relative_to(VENV))]
            elif source.count(corrected) != 1:
                raise RuntimeError("Unexpected EvalPlus find_zero oracle implementation")
        if dataset == "mbpp":
            command += ["--setenv", "EVALPLUS_MAX_MEMORY_BYTES", str(8 * 1024**3)]
        command += ["/evalplus/bin/python","-m","evalplus.evaluate","--dataset",dataset,
                    "--samples","/work/samples.jsonl","--parallel","4"]
    with (directory/"evaluation.log").open("w",encoding="utf-8") as log:
        subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=3600,check=True)
    if dataset in {"livecodebench", "bigcodebench"}:
        return json.loads((directory/"graded-results.json").read_text(encoding="utf-8"))["passed"]
    result=json.loads((directory/"samples_eval_results.json").read_text(encoding="utf-8"))
    return sum(all(row[0].get(key)=="pass" for key in ("base_status","plus_status"))
               for row in result["eval"].values())


def grade_live():
    from lcb_runner.benchmarks.code_generation import CodeGenerationProblem
    from lcb_runner.evaluation import codegen_metrics
    from lcb_runner.lm_styles import LMStyle
    from lcb_runner.utils.extraction_utils import extract_code

    passed = 0
    tasks = read_live_tasks(Path("/dataset"))
    with Path("samples.jsonl").open(encoding="utf-8") as source:
        while batch := [json.loads(line) for line in islice(source, 4)]:
            samples, generations = [], []
            for answer in batch:
                task = next(tasks, None)
                if not task or task["question_id"] != answer["task_id"]:
                    raise ValueError("LiveCodeBench task and sample IDs differ")
                samples.append(CodeGenerationProblem(**task).get_evaluation_sample())
                generations.append([extract_code(answer["solution"], LMStyle.OpenAIChat)])
            _, results, _ = codegen_metrics(samples, generations, k_list=[1], num_process_evaluate=4)
            if len(results) != len(batch):
                raise ValueError("LiveCodeBench grader returned an incomplete batch")
            passed += sum(bool(row[0]) and all(value == 1 for value in row[0]) for row in results.values())
    Path("graded-results.json").write_text(json.dumps({"passed":passed}), encoding="utf-8")


def grade_bigcode():
    from bigcodebench.eval import PASS, untrusted_check
    from bigcodebench.sanitize import sanitize

    samples = [json.loads(line) for line in Path("samples.jsonl").read_text(encoding="utf-8").splitlines()]
    passed = 0
    with Path("dataset.jsonl").open(encoding="utf-8") as dataset:
        for answer in samples:
            task = json.loads(next(dataset))
            if answer["task_id"] != task["task_id"]:
                raise ValueError("BigCodeBench task and sample IDs differ")
            limits = (8 * 1024, 8 * 1024, 10)
            reference = task["complete_prompt"] + "\n" + task["canonical_solution"]
            status, _ = untrusted_check(reference, task["test"], task["entry_point"], *limits)
            if status != PASS:
                raise RuntimeError(f"BigCodeBench reference failed on {task['task_id']}")
            source = sanitize(answer["solution"], task["entry_point"])
            status, _ = untrusted_check(source, task["test"], task["entry_point"], *limits)
            passed += status == PASS
    Path("graded-results.json").write_text(json.dumps({"passed":passed}), encoding="utf-8")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",required=True,type=Path)
    parser.add_argument("--smoke",action="store_true")
    args=parser.parse_args()
    config=json.loads(args.plan.read_text(encoding="utf-8"))
    if args.plan.parent == REPORTS and args.plan.name.startswith(".evalplus-plan-"):
        args.plan.unlink()
    dataset=config["suite"]
    name,version,file,count=SUITES[dataset]
    from normiebench import save
    started=datetime.now(timezone.utc).isoformat()
    result={"runner":"HAL local coding benchmark","started_at":started,"status":"failed","suite":name,
            "dataset_version":version,"model":config["model"],"settings":config["tuning"],
            "publication":"local-only","results":[]}
    if dataset == "humaneval":
        result["grader_policy"] = "EvalPlus with upstream find_zero result accounting fix"
    if dataset == "mbpp":
        result["grader_policy"] = "EvalPlus with 8 GiB per-process address-space limit"
    try:
        if dataset == "livecodebench":
            tasks = list(live_prompts())
        elif dataset == "bigcodebench":
            tasks = list(bigcode_prompts())
        else:
            tasks = [json.loads(line) for line in (CACHE/file).read_text(encoding="utf-8").splitlines()]
        if len(tasks)!=count or len({str(task["task_id"]) for task in tasks})!=count:
            raise ValueError("Installed dataset count differs from the official suite")
        with tempfile.TemporaryDirectory(prefix="evalplus-",dir=REPORTS) as folder:
            for i,device in enumerate(config["devices"] or [None]):
                run=Path(folder)/str(i)
                run.mkdir()
                selected=tasks[:1] if args.smoke else tasks
                generate(run,selected,config,device)
                if args.smoke:
                    smoke_result = {"device":device,"generated":1,"smoke":True}
                    if dataset in {"livecodebench", "bigcodebench"}:
                        smoke_result["grader_passed"] = evaluate(run,dataset,file)
                    result["results"].append(smoke_result)
                else:
                    passed=evaluate(run,dataset,file)
                    result["results"].append({"device":device,"tasks":count,"passed":passed,"pass_at_1":round(100*passed/count,2)})
        result["status"]="completed"
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as error:
        result["failure"]={"stage":"standardized evaluation","type":type(error).__name__}
        result["local_error"]=str(error)
    path=save(REPORTS,result)
    print(path,flush=True)
    return 0 if result["status"]=="completed" else 1


if __name__=="__main__":
    if sys.argv[1:] == ["--grade-live"]:
        grade_live()
    elif sys.argv[1:] == ["--grade-bigcode"]:
        grade_bigcode()
    else:
        raise SystemExit(main())
