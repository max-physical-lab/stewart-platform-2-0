#!/bin/sh
# One trial on this machine: sh run1225/trial.sh TASK SEED PORT OUTDIR. A hub of its own, an operator (`claude -p`, only the shell, no settings, no memory, from an empty folder), the bench's grader.
set -u
T=$1 S=$2 P=$3 O=$4/$1-$2; mkdir -p "$O"; export AGENTBENCH_KEPT="$4/kept"; mkdir -p "$AGENTBENCH_KEPT"
B="uv run python -m run1225.extra"
$B prepare "$T" --seed "$S" --port "$P" > "$O/prep.json" 2> "$O/prep.err" || { echo "$T $S: prepare failed"; tail -3 "$O/prep.err"; exit 1; }
$B start "$T" --seed "$S" --port "$P" > "$O/start.log" 2>&1 || { echo "$T $S: start failed"; tail -3 "$O/start.log"; exit 1; }
uv run python -c "import json,sys;print(json.loads(open(sys.argv[1]).read().strip().splitlines()[-1])['prompt'])" "$O/prep.json" > "$O/prompt"
id=$(uv run python -c 'import uuid;print(uuid.uuid4())'); E=$(mktemp -d)
(cd "$E" && timeout 900 claude -p --model "${MODEL:-claude-opus-5-6}" --session-id "$id" --tools Bash --allowedTools Bash --setting-sources '' --strict-mcp-config --output-format json < "$O/prompt" > "$O/answer.json" 2> "$O/answer.err")
find "$HOME/.claude/projects" -name "$id.jsonl" -exec cp {} "$O/transcript.jsonl" \;
uv run python -m run1225.report_line "$O/answer.json" > "$O/report.json"
$B grade "$T" --seed "$S" --port "$P" --local-replay --report "$O/report.json" --usage "$O/transcript.jsonl" > "$O/grade.json" 2> "$O/grade.err"
echo "$T $S rc=$? $(tr -d '\n ' < "$O/grade.json" | cut -c1-200)"
