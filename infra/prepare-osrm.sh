#!/bin/sh
set -eu

image=ghcr.io/project-osrm/osrm-backend:v6.0.0
profile=/opt/car.lua

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

if [ "$#" -ne 3 ]; then
    fail "Usage: $0 SOURCE.osm[.pbf] GRAPH_DIRECTORY DATASET_LABEL"
fi

source_file=$1
destination=$2
dataset=$3

case "$source_file" in
    *.osm.pbf) input_name=network.osm.pbf ;;
    *.osm) input_name=network.osm ;;
    *) fail "Source must end in .osm or .osm.pbf" ;;
esac
[ -f "$source_file" ] && [ -r "$source_file" ] || fail "Cannot read source: $source_file"
case "$dataset" in
    ''|*'
'*) fail "Dataset label must be a nonempty single line" ;;
esac
if printf '%s\n' "$dataset" | LC_ALL=C grep -q '[[:cntrl:]]'; then
    fail "Dataset label must not contain control characters"
fi

parent=$(realpath -e -- "$(dirname -- "$destination")")
name=$(basename -- "$destination")
case "$name" in
    /|.|..) fail "Specify a new graph directory" ;;
esac
case "$parent" in
    *,*) fail "Graph directory parent must not contain commas" ;;
esac
destination=$parent/$name
if [ -e "$destination" ] || [ -L "$destination" ]; then
    fail "Graph destination already exists: $destination"
fi

staging=$(mktemp -d -- "$parent/.osrm-build.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT
trap 'exit 1' HUP INT TERM
mkdir -- "$staging/graph"
cp -- "$source_file" "$staging/$input_name"
checksum=$(sha256sum -- "$staging/$input_name")
checksum=${checksum%% *}
chmod 0444 "$staging/$input_name"

run_osrm() {
    docker run --rm --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges:true "$@"
}

# The read-only snapshot is overlaid on the writable directory where extract creates sidecars.
run_osrm --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$staging/graph,dst=/data" \
    --mount "type=bind,src=$staging/$input_name,dst=/data/$input_name,readonly" \
    "$image" osrm-extract --profile "$profile" "/data/$input_name"
rm -f -- "$staging/graph/$input_name"

for operation in osrm-partition osrm-customize; do
    run_osrm --user "$(id -u):$(id -g)" \
        --mount "type=bind,src=$staging/graph,dst=/data" \
        "$image" "$operation" /data/network.osrm
done

printf 'dataset=%s\nsource_sha256=%s\nimage=%s\nprofile=%s\nalgorithm=mld\n' \
    "$dataset" "$checksum" "$image" "$profile" > "$staging/graph/manifest.txt"
chmod -R a+rX -- "$staging/graph"

run_osrm --user 10003:10003 \
    --mount "type=bind,src=$staging/graph,dst=/data,readonly" \
    "$image" osrm-routed --algorithm mld --threads 2 --trial=on /data/network.osrm

mv -T --no-clobber -- "$staging/graph" "$destination"
[ ! -d "$staging/graph" ] || fail "Graph destination already exists: $destination"
printf 'Graph ready: %s\n' "$destination"
