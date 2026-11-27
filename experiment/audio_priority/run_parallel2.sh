#!/bin/bash

set -Eeuo pipefail

ROOT=/home/shinya/moq/experiment/audio_priority
read -r -a RUNS <<<"${RUNS_OVERRIDE:-1 2 3 4 5}"
OUTPUT_TAG_OVERRIDE=${OUTPUT_TAG_OVERRIDE:-}
OUTPUT_BASE=${OUTPUT_BASE:-bg_parallel2_tbf1500k}
EXPECTED_MAX_IN_FLIGHT=${EXPECTED_MAX_IN_FLIGHT:-2}
SUBSCRIBER_TIMEOUT=120
PUBLISHER_TIMEOUT=120
RELAY_START_TIMEOUT=120

cd "$ROOT"

relay_pid=
subscriber_pid=

stop_group() {
	local pid=$1
	if [[ -n "$pid" ]] && kill -0 -- "-$pid" 2>/dev/null; then
		kill -- "-$pid" 2>/dev/null || true
		for _ in {1..50}; do
			kill -0 -- "-$pid" 2>/dev/null || break
			sleep 0.1
		done
		if kill -0 -- "-$pid" 2>/dev/null; then
			kill -KILL -- "-$pid" 2>/dev/null || true
		fi
		wait "$pid" 2>/dev/null || true
	fi
}

cleanup() {
	stop_group "$subscriber_pid"
	stop_group "$relay_pid"
}
trap cleanup EXIT INT TERM

fail() {
	echo "ERROR: $*" >&2
	exit 1
}

wait_for_exit() {
	local pid=$1
	local timeout=$2
	local elapsed=0
	while kill -0 "$pid" 2>/dev/null; do
		if (( elapsed >= timeout * 10 )); then
			return 124
		fi
		sleep 0.1
		((elapsed += 1)) || true
	done
	wait "$pid"
}

require_clean_processes() {
	local processes
	processes=$(.venv/bin/python - "$ROOT" <<'PY'
import os
import sys

root = os.path.realpath(sys.argv[1])
scripts = {
    os.path.join(root, "publisher.py"),
    os.path.join(root, "subscriber.py"),
}
found = []
for name in os.listdir("/proc"):
    if not name.isdigit() or int(name) == os.getpid():
        continue
    try:
        with open(f"/proc/{name}/cmdline", "rb") as source:
            argv = [part.decode(errors="replace") for part in source.read().split(b"\0") if part]
        exe = os.path.basename(os.readlink(f"/proc/{name}/exe"))
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        continue
    is_relay = exe == "moq-relay"
    is_experiment_python = exe.startswith("python") and any(
        os.path.realpath(arg) in scripts for arg in argv[1:]
    )
    if is_relay or is_experiment_python:
        found.append(f"{name} {' '.join(argv)}")
print("\n".join(found))
PY
	)
	[[ -z "$processes" ]] || fail "実験プロセスが残っています:\n$processes"
	if ss -H -lun 2>/dev/null | awk '{print $5}' | grep -Eq '(^|\]):4443$|(^|:)4443$'; then
		fail "UDP port 4443 がすでに使用されています"
	fi
}

validate_run() {
	local run=$1
	local csv=$2
	local relay_log=$3
	local subscriber_log=$4

	.venv/bin/python - "$run" "$csv" "$relay_log" "$subscriber_log" "$EXPECTED_MAX_IN_FLIGHT" <<'PY'
import csv
import re
import sys

run, csv_file, relay_file, subscriber_file, expected_max_in_flight = sys.argv[1:]
expected_max_in_flight = int(expected_max_in_flight)
ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

counts = {"audio": 0, "background": 0}
sequences = {"audio": [], "background": []}
with open(csv_file, newline="") as source:
    for row in csv.DictReader(source):
        track = row["track"]
        if track in counts:
            counts[track] += 1
            sequences[track].append(int(row["seq"]))

for track in counts:
    if counts[track] != 100 or sequences[track] != list(range(100)):
        raise SystemExit(
            f"run{run}: {track} が完全ではありません: count={counts[track]}, "
            f"sequences={sequences[track]}"
        )

with open(subscriber_file, errors="replace") as source:
    subscriber = ansi.sub("", source.read())
for marker in ("MoqError.Protocol", "MoqProtocolKind.OLD", "Error::Old", "Traceback"):
    if marker in subscriber:
        raise SystemExit(f"run{run}: Subscriberログに {marker} があります")
for track in ("audio", "background"):
    if f"{track}:受信完了" not in subscriber:
        raise SystemExit(f"run{run}: {track}:受信完了 がありません")

with open(relay_file, errors="replace") as source:
    relay = ansi.sub("", source.read())
release = []
in_flight = 0
max_in_flight = 0
started = set()
completed = set()
complete_order = []
initial_send_orders = {}
for line in relay.splitlines():
    if "background release" in line:
        match = re.search(r"sequence=(\d+)", line)
        if match:
            release.append(int(match.group(1)))
    if "track=background" not in line:
        continue
    match = re.search(r"sequence=(\d+)", line)
    if "serve group priority applied" in line and match:
        order = re.search(r"send_order=(\d+)", line)
        if order:
            initial_send_orders[int(match.group(1))] = int(order.group(1))
    if "serve group task poll/start" in line and match:
        sequence = int(match.group(1))
        if sequence in started:
            raise SystemExit(f"run{run}: Background sequence={sequence} が複数回startしました")
        started.add(sequence)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
    elif "serve group complete" in line and match:
        sequence = int(match.group(1))
        if sequence not in started or sequence in completed:
            raise SystemExit(f"run{run}: Background sequence={sequence} のcomplete順序が不正です")
        completed.add(sequence)
        complete_order.append(sequence)
        in_flight -= 1

if release != list(range(100)):
    raise SystemExit(f"run{run}: Background release順序が不正です: {release}")
if started != set(range(100)) or completed != set(range(100)) or in_flight != 0:
    raise SystemExit(
        f"run{run}: Background taskが完全ではありません: "
        f"started={len(started)}, completed={len(completed)}, in_flight={in_flight}"
    )
if max_in_flight != expected_max_in_flight:
    raise SystemExit(
        f"run{run}: Background最大in-flightが{expected_max_in_flight}ではありません: "
        f"{max_in_flight}"
    )
if expected_max_in_flight == 2 and (
    initial_send_orders.get(0) != 255 or initial_send_orders.get(1) != 254
):
    raise SystemExit(
        f"run{run}: Background先頭のsend_orderが不正です: "
        f"sequence0={initial_send_orders.get(0)}, sequence1={initial_send_orders.get(1)}"
    )
for line in relay.splitlines():
    if "serve group task dropped" in line and "track=background" in line:
        raise SystemExit(f"run{run}: Background送信taskがdropしました: {line}")

print(
    f"run{run}: Audio 100 / 100, Background 100 / 100, "
    f"release sequence 0..99, max in-flight {max_in_flight} OK, "
    f"complete order head={complete_order[:10]}"
)
PY
}

[[ -x .venv/bin/python ]] || fail ".venv/bin/python がありません"
[[ -x relay.sh ]] || fail "relay.sh が実行可能ではありません"
for file in publisher.py subscriber.py analyzed.py; do
	[[ -f "$file" ]] || fail "$file がありません"
done

sudo -n true 2>/dev/null || fail "sudo認証がありません。同じ端末で sudo -v を実行してから再実行してください"
tbf=$(sudo -n tc -s qdisc show dev veth-host) || fail "veth-host のqdiscを確認できません"
echo "$tbf"
grep -Eq '^qdisc tbf ' <<<"$tbf" || fail "veth-host のqdiscがtbfではありません"
grep -Eq 'rate 1500Kbit([[:space:]]|$)' <<<"$tbf" || fail "veth-host のTBF rateが1500Kbitではありません"

require_clean_processes

for run in "${RUNS[@]}"; do
	if [[ -n "$OUTPUT_TAG_OVERRIDE" ]]; then
		tag=$OUTPUT_TAG_OVERRIDE
	else
		tag=run${run}
	fi
	prefix=${OUTPUT_BASE}_${tag}
	relay_log=relay_${prefix}.txt
	subscriber_log=subscriber_${prefix}.txt
	publisher_log=publisher_${prefix}.txt
	csv_file=${prefix}.csv
	analysis_log=analysis_${prefix}.txt

	for output in "$relay_log" "$subscriber_log" "$publisher_log" "$csv_file" "$analysis_log"; do
		[[ ! -e "$output" ]] || fail "既存ファイルを上書きしません: $output"
	done

	require_clean_processes
	before=$(mktemp)
	after=$(mktemp)
	find "$ROOT" -maxdepth 1 -type f -name 'results_*.csv' -printf '%f\n' | sort >"$before"

	echo "===== run${run}: Relay開始 ====="
	setsid env RUST_LOG=moq_net::lite::publisher=debug,moq_relay=info ./relay.sh \
		> >(tee "$relay_log") 2>&1 &
	relay_pid=$!

	ready=0
	for ((second = 0; second < RELAY_START_TIMEOUT; second++)); do
		kill -0 "$relay_pid" 2>/dev/null || fail "run${run}: Relayが起動中に異常終了しました"
		if grep -q 'listening' "$relay_log" 2>/dev/null; then
			ready=1
			break
		fi
		sleep 1
	done
	(( ready == 1 )) || fail "run${run}: Relay起動timeout"

	echo "===== run${run}: Subscriber開始 ====="
	sudo -n setsid --wait ip netns exec subscriber_ns \
		"$ROOT/.venv/bin/python" "$ROOT/subscriber.py" \
		> >(tee "$subscriber_log") 2>&1 &
	subscriber_pid=$!
	sleep 5
	kill -0 "$subscriber_pid" 2>/dev/null || fail "run${run}: Subscriberが購読待ち前に異常終了しました"
	kill -0 "$relay_pid" 2>/dev/null || fail "run${run}: Relayが異常終了しました"

	echo "===== run${run}: Publisher開始 ====="
	set +e
	timeout --signal=TERM --kill-after=5s "${PUBLISHER_TIMEOUT}s" \
		"$ROOT/.venv/bin/python" "$ROOT/publisher.py" 2>&1 | tee "$publisher_log"
	publisher_status=${PIPESTATUS[0]}
	set -e
	(( publisher_status == 0 )) || fail "run${run}: Publisher異常終了 (status=$publisher_status)"
	kill -0 "$relay_pid" 2>/dev/null || fail "run${run}: Relayが異常終了しました"

	echo "===== run${run}: Subscriber完了待ち ====="
	set +e
	wait_for_exit "$subscriber_pid" "$SUBSCRIBER_TIMEOUT"
	subscriber_status=$?
	set -e
	if (( subscriber_status == 124 )); then
		fail "run${run}: Subscriber timeout (${SUBSCRIBER_TIMEOUT}s)"
	fi
	(( subscriber_status == 0 )) || fail "run${run}: Subscriber異常終了 (status=$subscriber_status)"
	subscriber_pid=
	sleep 1

	stop_group "$relay_pid"
	relay_pid=
	sleep 1

	find "$ROOT" -maxdepth 1 -type f -name 'results_*.csv' -printf '%f\n' | sort >"$after"
	mapfile -t new_csv < <(comm -13 "$before" "$after")
	rm -f "$before" "$after"
	(( ${#new_csv[@]} == 1 )) || fail "run${run}: 新規results CSVが1個ではありません: ${new_csv[*]:-なし}"
	mv -- "${new_csv[0]}" "$csv_file"

	validate_run "$run" "$csv_file" "$relay_log" "$subscriber_log"
	.venv/bin/python analyzed.py "$csv_file" | tee "$analysis_log"
	echo "===== run${run}: 成功 ====="
done

echo "指定されたBackground parallel実験がすべて成功しました"
