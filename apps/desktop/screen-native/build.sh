#!/bin/bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
    printf '%s\n' 'Usage: build.sh <output-directory>' >&2
    exit 2
fi
if [[ "$(uname -s)" != Darwin ]]; then
    printf '%s\n' 'The Crucible screen helper requires macOS.' >&2
    exit 1
fi

source_dir="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$1"
output_dir="$(cd "$1" && pwd)"
build_dir="$(mktemp -d "${TMPDIR:-/tmp}/crucible-screen-build.XXXXXXXX")"
trap 'rm -rf "$build_dir"' EXIT

swift build -c release --package-path "$source_dir" --scratch-path "$build_dir/swift"
install -m 755 "$(swift build -c release --package-path "$source_dir" --scratch-path "$build_dir/swift" --show-bin-path)/crucible-screen" "$output_dir/crucible-screen"
