#!/bin/sh
# One trial on this machine: sh run1225/trial.sh TASK SEED PORT OUTDIR. A hub of its own, an operator (`claude -p`, only the shell, no settings, no memory, from an empty folder), the bench's grader.
set -u
unset UV_NATIVE_TLS; export UV_SYSTEM_CERTS=1
T=$1 S=$2 P=$3 O=$4/$1-$2; mkdir -p "$O"; export AGENTBENCH_KEPT="/tmp/kept-$1-$2"; mkdir -p "$AGENTBENCH_KEPT"
R=$PWD B="uv run python -m run1225.extra"
$B prepare "$T" --seed "$S" --port "$P" > "$O/prep.json" 2> "$O/prep.err" || { echo "$T $S: prepare failed"; tail -3 "$O/prep.err"; exit 1; }
$B start "$T" --seed "$S" --port "$P" > "$O/start.log" 2>&1 || { echo "$T $S: start failed"; tail -3 "$O/start.log"; exit 1; }
uv run python -c "import json,sys;print(json.loads(open(sys.argv[1]).read().strip().splitlines()[-1])['prompt'])" "$O/prep.json" > "$O/prompt"
id=$(cat /proc/sys/kernel/random/uuid) E=$(mktemp -d)
# (this cloud image sets a variable uv warns about on every call: not the machine's noise)
echo "unset UV_NATIVE_TLS; export UV_SYSTEM_CERTS=1" > "$O/env.sh"; export CLAUDE_ENV_FILE="$O/env.sh"
(cd "$E" && timeout 900 claude -p --model "${MODEL:-claude-opus-5-6}" --session-id "$id" --tools Bash --allowedTools Bash --add-dir "$R" --setting-sources '' --strict-mcp-config --output-format text < "$O/prompt" > "$O/answer.txt" 2> "$O/answer.err")
find "$HOME/.claude/projects" -name "$id.jsonl" -exec cp {} "$O/transcript.jsonl" \;
uv run python run1225/slim.py "$O/transcript.jsonl"
uv run python run1225/report_line.py "$O/answer.txt" > "$O/report.json"
$B grade "$T" --seed "$S" --port "$P" --local-replay --report "$O/report.json" --usage "$O/transcript.jsonl" > "$O/grade.json" 2> "$O/grade.err"; rc=$?
for k in "$AGENTBENCH_KEPT"/*/; do mkdir -p "$O/hub"; cp "$k"/meta.json "$k"/hub.log "$O/hub/" 2>/dev/null; cp -R "$k"/runs "$O/hub/" 2>/dev/null; done
cat "$AGENTBENCH_KEPT"/index.jsonl >> "$O/index.jsonl" 2>/dev/null
echo "$T $S rc=$rc $(tr -d '\n' < "$O/grade.json" | tr -s ' ' | cut -c1-160)"
