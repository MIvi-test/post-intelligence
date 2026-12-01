#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
export PEI_ARCHIVE_HOST_FILE="${PEI_ARCHIVE_HOST_FILE:-$PWD/dataset/pei-demo-2026q3-v2.zip}"
export PEI_ARCHIVE_DB_SCHEMA="${PEI_ARCHIVE_DB_SCHEMA:-pei_stage_v2}"
export PEI_ARCHIVE_DATASET_ID=pei-demo-2026q3-v2
export PEI_DB_SCHEMA="${PEI_DB_SCHEMA:-pei_demo_v2}"

if [ ! -f "$PEI_ARCHIVE_HOST_FILE" ]; then
    python3 -B -m dataset.generator --output "$PEI_ARCHIVE_HOST_FILE"
fi
exec docker compose -p pei-demo-v2 up --build -d --wait --wait-timeout 600 "$@"
