#!/bin/bash

set -Eeuo pipefail

ROOT=/home/shinya/moq/experiment/audio_priority

RUNS_OVERRIDE=1 OUTPUT_TAG_OVERRIDE=retry1 exec "$ROOT/run_parallel2.sh"
