#!/bin/bash
# Copyright 2026 The Globenet Authors
# SPDX-License-Identifier: BSD-3-Clause
#
# Prints what Globenet needs to know about a test Mac: model, macOS version,
# CPU features, GPU and Metal support, memory and disk. Paste the output into
# an issue. Needs only the stock bash 3.2 and tools of Mac OS X; no Python.
#
#   bash mac-sysinfo.sh

set -u

if [ "$(uname -s)" != "Darwin" ]; then
  echo "Run this on the Mac you want to test Globenet on." >&2
  exit 1
fi

CPU_FEATURES=" $(sysctl -n machdep.cpu.features 2>/dev/null) $(sysctl -n machdep.cpu.leaf7_features 2>/dev/null) "
has() {
  case "$CPU_FEATURES" in *" $1 "*) echo yes ;; *) echo no ;; esac
}

MEM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
GPU_INFO="$(system_profiler SPDisplaysDataType 2>/dev/null)"
METAL_LINES="$(printf '%s\n' "$GPU_INFO" | sed -n -E 's/^ *(Metal|Metal Family|Metal Support): (.*)$/\1: \2/p')"
SSD="$(diskutil info / 2>/dev/null | sed -n -E 's/^ *Solid State: *(.*)$/\1/p')"

echo "## Globenet system report"
echo
echo '```'
echo "Model:     $(sysctl -n hw.model)"
echo "macOS:     $(sw_vers -productVersion) ($(sw_vers -buildVersion))"
echo "CPU:       $(sysctl -n machdep.cpu.brand_string), $(sysctl -n hw.physicalcpu) cores, $(uname -m)"
echo "CPU flags: SSE4.1=$(has SSE4.1) SSE4.2=$(has SSE4.2) POPCNT=$(has POPCNT) AVX=$(has AVX1.0) AVX2=$(has AVX2)"
echo "Memory:    ${MEM_GB} GB"
printf '%s\n' "$GPU_INFO" | sed -n -E 's/^ *(Chipset Model|VRAM \(Total\)|VRAM \(Dynamic, Max\)): (.*)$/GPU:       \1: \2/p'
if [ -n "$METAL_LINES" ]; then
  printf '%s\n' "$METAL_LINES" | sed 's/^/GPU:       /'
else
  echo "GPU:       Metal: not supported"
fi
echo "Disk:      $(df -h / | awk 'NR==2 {print $4 " free of " $2}'), solid state: ${SSD:-unknown}"
echo '```'
echo
echo "What this means for Globenet:"
if [ "$(has SSE4.1)" = no ]; then
  echo "- No SSE4.1: this CPU is older than the 45 nm Core 2 Duo. Globenet, like anything built for macOS 10.12 or later, will not run on it."
fi
if [ -z "$METAL_LINES" ]; then
  echo "- No Metal: Globenet has to draw on the CPU (software rendering). Expect it to be slower than on a Metal Mac."
fi
if [ "$MEM_GB" -lt 4 ]; then
  echo "- Less than 4 GB of memory: expect heavy swapping with more than a few tabs open."
fi
if [ "$SSD" = "No" ]; then
  echo "- Spinning hard disk: startup and switching tabs will be slow. An SSD is the single biggest upgrade for this Mac."
fi
echo "- Report generated $(date -u '+%Y-%m-%d %H:%M UTC')."
