"""Fixed and timed portable workloads using the administrator's reviewed fixtures."""

import hashlib
import json
import re


PROFILES = {"fixed": ("Fixed work · 99 cases", "fixed-work-v1", 99),
            "timed": ("Timed workload", "timed-work-v1", 95)}
FILES = {
    "mbpp20.json": "0d36f95c168923f0c9a78836b93388f21191b551b8e7742d6af22aa1c51b0497",
    "gsm8k50.json": "f5b8e8c6e67eb8a74ef0719b124be7be6f644c7278134f131811a510c4ff5f96",
    "hal-tool20.json": "26fd7bd700bdb1c6e91bd502b43bc631654917d322d0dd6d05a8917382994498",
}
PASSAGE = ("An instrumentation station records humidity, fan speed, and inlet temperature. "
           "Each reading has a monotonic sample number and is published only after validation. ")


def load(folder):
    fixtures = {}
    for name, expected in FILES.items():
        raw = (folder / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Local workload fixture digest mismatch: {name}")
        fixtures[name] = json.loads(raw)
    return fixtures


def tasks(folder, suite):
    fixtures = load(folder)
    coding = fixtures["mbpp20.json"]
    reasoning = fixtures["gsm8k50.json"]
    tools = fixtures["hal-tool20.json"]
    schema = json.dumps(tools["tools"])
    cases = {}
    for index, fixture in enumerate(coding):
        tests = fixture["test_list"]
        test = re.search(r"\bassert\s+([A-Za-z_]\w*)\s*\(", tests[0])
        cases["coding", index] = {"prompt": "Write a Python function and return only Python source code.\n"
                                          + fixture["prompt"] + "\nExample test:\n" + tests[0],
                                  "entry_point": test[1] if test else "", "max_tokens": 1536,
                                  "tests": fixture["test_imports"] + tests}
    for index, fixture in enumerate(reasoning):
        cases["reasoning", index] = {"prompt": fixture["question"] + "\nEnd with #### followed by the numeric answer.",
                                     "max_tokens": 2048, "expected": fixture["answer"].rsplit("####", 1)[-1].strip()}
    for index, fixture in enumerate(tools["cases"]):
        cases["tools", index] = {"prompt": fixture["prompt"] + "\nThis is a non-executing tool-call test. The "
                                'only allowed response is JSON {"tool_calls":[{"name":"function","arguments":{}}]}.\n'
                                + schema, "max_tokens": 512, "expected": fixture["expected"]}
    sequence = []
    if suite == "fixed":
        for label, copies in (("short", 2), ("medium", 24), ("long", 72)):
            for index in range(3):
                cases["speed", len(sequence)] = {"prompt": f"Case {index + 1}. Read the following neutral background.\n"
                     + PASSAGE * copies + "\nWrite a complete technical guide for a reliable instrument data logger.",
                     "max_tokens": 256, "scenario": label}
                sequence.append(("speed", len(sequence)))
    for index in range(50):
        if suite == "timed" and index % 10 == 0:
            cases["speed", index] = {"prompt": "Write a detailed Python implementation and explanation of a "
                                       "thread-safe bounded work queue with cancellation, retries and backpressure. "
                                       f"Benchmark variant {index} on GPU 0.", "max_tokens": 512}
            sequence.append(("speed", index))
        if index < 20:
            sequence.append(("coding", index))
        sequence.append(("reasoning", index))
        if index < 20:
            sequence.append(("tools", index))
    return [{"task_id": f"{kind}-{index}", "kind": kind, "entry_point": "", **cases[kind, index]}
            for kind, index in sequence]
