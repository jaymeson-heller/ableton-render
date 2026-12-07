#!/bin/zsh
# Build the accessibility helper used by bin/worker-export.sh.
#
#   bin/build-ax.sh
#
# Produces bin/ax. Requires the Swift toolchain that ships with Xcode or the
# Command Line Tools; no other dependency.
set -euo pipefail

ROOT="${ROOT:-${0:A:h:h}}"
SRC="$ROOT/bin/ax.swift"
OUT="$ROOT/bin/ax"

if ! command -v swiftc >/dev/null 2>&1; then
  print -u2 -- "error: swiftc not found. Install the Xcode Command Line Tools."
  exit 1
fi

swiftc -O "$SRC" -o "$OUT"
print -r -- "built $OUT"
