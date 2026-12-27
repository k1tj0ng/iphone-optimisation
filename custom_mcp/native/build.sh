#!/usr/bin/env bash
# Compiles mirror_helper.swift into bin/mirror_helper, or into the path given as $1.
set -euo pipefail

out="${1:-bin/mirror_helper}"
# A path given by the caller is relative to the caller's directory, not this one.
if [[ $# -gt 0 && "$out" != /* ]]; then out="$PWD/$out"; fi

cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p "$(dirname "$out")"

# Build to a temporary name so a running or failed build never leaves a partial binary.
tmp="$out.$$"
trap 'rm -f "$tmp"' EXIT

swiftc -O mirror_helper.swift -o "$tmp" \
    -framework Cocoa \
    -framework CoreGraphics \
    -framework ScreenCaptureKit \
    -framework Vision \
    -framework ImageIO \
    -framework UniformTypeIdentifiers

mv -f "$tmp" "$out"

# Pay Vision's one-off model compilation now (up to ~40 s) instead of on the first real call.
"$out" warmup >/dev/null || echo "warning: Vision warmup failed" >&2
