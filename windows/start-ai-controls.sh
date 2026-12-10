#!/usr/bin/env bash
script_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
engine=${AI_CONTROLS_LLAMA_BENCH:-$(command -v llama-bench)}
threads=$(lscpu -p=CORE,SOCKET | awk '!/^#/ { print }' | sort -u | wc -l)
if [ -z "$engine" ]; then
    printf '%s\n' 'Set AI_CONTROLS_LLAMA_BENCH to your reviewed llama-bench binary.' >&2
else
    python3 "$script_directory/benchmark_control.py" --engine "$engine" --threads "$threads" "$@"
fi
