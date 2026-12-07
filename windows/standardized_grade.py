"""Run inside the pinned offline EvalPlus container, with only one trial mounted."""

from contextlib import nullcontext
from email.message import Message
import json
from decimal import Decimal
from importlib import import_module
from itertools import islice
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from unittest.mock import patch
from urllib.request import urlopen
from urllib.response import addinfourl

def evalplus(dataset, version, subset, responses):
    from evalplus.sanitize import sanitize

    ids = {record["task_id"] for record in responses}
    with Path("samples.jsonl").open("w", encoding="utf-8") as target:
        for record in responses:
            solution = sanitize(record["solution"], record["entry_point"])
            target.write(json.dumps({"task_id": record["task_id"], "solution": solution}) + "\n")
    grader = import_module("evalplus.evaluate")
    if subset:
        getter = f"get_{'human_eval' if dataset == 'humaneval' else 'mbpp'}_plus"
        load = getattr(grader, getter)

        def requested_tasks(*args, **kwargs):
            return {task: problem for task, problem in load(*args, **kwargs).items() if task in ids}

        setattr(grader, getter, requested_tasks)
    grader.evaluate(dataset, samples="/work/samples.jsonl", parallel=4, version=version)
    results = json.loads(Path("samples_eval_results.json").read_text(encoding="utf-8"))["eval"]
    scored = [item[0] for item in results.values() if item]
    return sum(row["base_status"] == "pass" and row["plus_status"] == "pass" for row in scored), len(scored)


def boston_urlopen(request, *args, **kwargs):
    url = request if isinstance(request, str) else request.full_url
    if url in ("http://lib.stat.cmu.edu/datasets/boston", "https://lib.stat.cmu.edu/datasets/boston"):
        return addinfourl(Path("/boston-data").open("rb"), Message(), url, 200)
    return urlopen(request, *args, **kwargs)


def bigcodebench(responses):
    from bigcodebench.eval import PASS, untrusted_check
    from bigcodebench.sanitize import sanitize

    passed = 0
    with Path("dataset.jsonl").open(encoding="utf-8") as source:
        for record in responses:
            task = json.loads(next(source))
            if record["task_id"] != task["task_id"]:
                raise ValueError("BigCodeBench task and answer IDs differ")
            limits = (8 * 1024, 8 * 1024, 10)
            reference = task["complete_prompt"] + "\n" + task["canonical_solution"]
            fixture = patch("urllib.request.urlopen", boston_urlopen) if task["task_id"] == "BigCodeBench/101" else nullcontext()
            with fixture:
                status, failures = untrusted_check(reference, task["test"], task["entry_point"], *limits)
                if status != PASS:
                    trace = next(iter(failures.values()), "") if isinstance(failures, dict) else ""
                    reason = str(trace).strip().splitlines()[-1:] or [str(status)]
                    raise RuntimeError(f"BigCodeBench reference failed on {task['task_id']}: {reason[0][:300]}")
                solution = sanitize(record["solution"], task["entry_point"])
                status, _ = untrusted_check(solution, task["test"], task["entry_point"], *limits)
            passed += status == PASS
    return passed, len(responses)


def livecodebench(responses):
    from lcb_runner.benchmarks.code_generation import CodeGenerationProblem
    from lcb_runner.evaluation import codegen_metrics
    from lcb_runner.lm_styles import LMStyle
    from lcb_runner.utils.extraction_utils import extract_code

    def tasks():
        for suffix in ("", "2", "3", "4", "5", "6"):
            with Path(f"/dataset/test{suffix}.jsonl").open(encoding="utf-8") as source:
                for line in source:
                    yield json.loads(line)

    passed = 0
    input_rows = tasks()
    answers = iter(responses)
    while batch := list(islice(answers, 4)):
        samples, generated = [], []
        for response in batch:
            task = next(input_rows)
            if task["question_id"] != response["task_id"]:
                raise ValueError("LiveCodeBench task and answer IDs differ")
            samples.append(CodeGenerationProblem(**task).get_evaluation_sample())
            generated.append([extract_code(response["solution"], LMStyle.OpenAIChat)])
        _, result, _ = codegen_metrics(samples, generated, k_list=[1], num_process_evaluate=4)
        if len(result) != len(batch):
            raise ValueError("LiveCodeBench returned an incomplete result batch")
        passed += sum(bool(row[0]) and all(value == 1 for value in row[0]) for row in result.values())
    return passed, len(responses)


def number(text):
    matches = re.findall(r"[-+]?\d[\d,]*(?:\.\d+)?", text)
    return Decimal(matches[-1].replace(",", "")).normalize() if matches else None


def quality_passes(case, answer):
    if case["kind"] == "reasoning":
        actual = number(answer.rsplit("####", 1)[-1])
        return actual is not None and actual == number(case["expected"])
    if case["kind"] == "tools":
        body = re.search(r"\{.*\}", answer, re.S)
        try:
            calls = json.loads(body[0] if body else answer)["tool_calls"]
        except (ValueError, KeyError, TypeError):
            return False
        return calls == case["expected"]
    block = re.search(r"```(?:python|py)?\s*\n(.*?)```", answer, re.S)
    candidate = block[1] if block else answer
    try:
        result = subprocess.run([sys.executable, "-I", "-"], input=candidate + "\n" + "\n".join(case["tests"]),
                                text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/tmp",
                                timeout=5, check=False)
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def fixed_workload(responses):
    tasks = json.loads(Path("workload.json").read_text(encoding="utf-8"))
    cases = {case["task_id"]: case for case in tasks}
    quality = {name: {"tested": 0, "passed": 0} for name in ("coding", "reasoning", "tools")}
    speed = []
    covered = set()
    for response in responses:
        key = response["task_id"]
        case = cases[key]
        if case["kind"] == "speed":
            rate = response["timings"].get("predicted_per_second")
            if type(rate) in (int, float) and rate > 0:
                speed.append(rate)
        elif key not in covered:
            value = quality[case["kind"]]
            value["tested"] += 1
            value["passed"] += quality_passes(case, response["solution"])
        covered.add(key)
    return {"passed": sum(value["passed"] for value in quality.values()),
            "scored": sum(value["tested"] for value in quality.values()),
            "coverage": len(covered), "quality": quality, "completed_requests": len(responses),
            "speed": {"generation_tokens_per_second": median(speed) if speed else None, "samples": len(speed)}}


if __name__ == "__main__":
    dataset, version, subset = sys.argv[1:]
    responses = [json.loads(line) for line in Path("responses.jsonl").read_text(encoding="utf-8").splitlines()]
    if dataset in ("fixed", "timed"):
        result = fixed_workload(responses)
    else:
        if dataset == "bigcodebench":
            passed, scored = bigcodebench(responses)
        elif dataset == "livecodebench":
            passed, scored = livecodebench(responses)
        else:
            passed, scored = evalplus(dataset, version, subset == "true", responses)
        if scored != len(responses):
            raise ValueError("The grader did not score all generated answers")
        result = {"passed": passed, "scored": scored}
    Path("graded.json").write_text(json.dumps(result), encoding="utf-8")
