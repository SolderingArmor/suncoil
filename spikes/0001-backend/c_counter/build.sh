#!/usr/bin/env bash
# Build counter.c to an SBF .so with Solana platform-tools clang + ld.lld.
# Usage: build.sh [tools-version]   (default v1.54)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tools="${1:-v1.54}"
llvm="$HOME/.cache/solana/$tools/platform-tools/llvm"
# Legacy C SDK headers: last shipped with Solana 2.3.x (removed in 3.x/4.x).
sdk="${SOLANA_C_SDK:-$HOME/.local/share/solana/install/releases/2.3.0/solana-release/bin/platform-tools-sdk/sbf/c}"
out="$here/target/$tools"
mkdir -p "$out"
"$llvm/bin/clang" -Werror -Wall -O2 -fno-builtin -std=c17 -target sbf -fPIC \
  -isystem "$sdk/inc" -I "$llvm/sbf/include" \
  -c "$here/counter.c" -o "$out/counter.o"
"$llvm/bin/ld.lld" -z notext -shared --Bdynamic "$sdk/sbf.ld" --entry entrypoint \
  -L "$llvm/lib/sbf" -z max-page-size=4096 \
  -o "$out/c_counter.so" "$out/counter.o"
echo "$out/c_counter.so"
