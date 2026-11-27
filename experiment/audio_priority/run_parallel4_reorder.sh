#!/bin/bash

set -Eeuo pipefail

ROOT=/home/shinya/moq/experiment/audio_priority

RUNS_OVERRIDE=${RUNS_OVERRIDE:-"1 2 3 4 5"} \
OUTPUT_BASE=bg_parallel4_reorder_tbf1500k \
EXPECTED_MAX_IN_FLIGHT=4 \
exec "$ROOT/run_parallel2.sh"
