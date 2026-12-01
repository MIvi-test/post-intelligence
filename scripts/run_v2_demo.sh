#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
case "${PEI_V2_RELEASE:-base}" in
    base)
        release=pei-demo-2026q3-v2
        project=pei-demo-v2
        stage=pei_stage_v2
        workspace=pei_demo_v2
        ;;
    cold-wave)
        release=pei-demo-2026q3-v2-cold-wave
        project=pei-demo-v2-cold-wave
        stage=pei_stage_v2_cold_wave
        workspace=pei_demo_v2_cold_wave
        ;;
    resource-overruns)
        release=pei-demo-2026q3-v2-overruns
        project=pei-demo-v2-overruns
        stage=pei_stage_v2_overruns
        workspace=pei_demo_v2_overruns
        ;;
    *)
        printf '%s\n' 'PEI_V2_RELEASE: укажите base, cold-wave или resource-overruns.' >&2
        exit 2
        ;;
esac
export PEI_ARCHIVE_HOST_FILE="${PEI_ARCHIVE_HOST_FILE:-$PWD/dataset/$release.zip}"
export PEI_ARCHIVE_DB_SCHEMA="${PEI_ARCHIVE_DB_SCHEMA:-$stage}"
export PEI_ARCHIVE_DATASET_ID="$release"
export PEI_DB_SCHEMA="${PEI_DB_SCHEMA:-$workspace}"

if [ ! -f "$PEI_ARCHIVE_HOST_FILE" ]; then
    if [ "$project" = pei-demo-v2-cold-wave ]; then
        python3 -B -m dataset.generator --cold-wave --output "$PEI_ARCHIVE_HOST_FILE" \
            --truth-output "${PEI_V2_TRUTH_OUTPUT:-$PWD/dataset/$release.truth.json}"
    elif [ "$project" = pei-demo-v2-overruns ]; then
        python3 -B -m dataset.generator --resource-overruns --output "$PEI_ARCHIVE_HOST_FILE" \
            --truth-output "${PEI_V2_TRUTH_OUTPUT:-$PWD/dataset/$release.truth.json}"
    else
        python3 -B -m dataset.generator --output "$PEI_ARCHIVE_HOST_FILE"
    fi
fi
exec docker compose -p "$project" up --build -d --wait --wait-timeout 600 "$@"
