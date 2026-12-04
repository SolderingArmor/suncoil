#!/usr/bin/env bash
# Build both counters with a given platform-tools version, time the builds,
# run the shared test suite and collect sizes and compute units.
# Usage: measure.sh [tools-version]   (default v1.54)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tools="${1:-v1.54}"
results="$here/results/$tools"
mkdir -p "$results"

now() { date +%s.%N; }
elapsed() { python3 -I -c "print(f'{$2 - $1:.2f}')"; }

# Rust: cold (clean target, crates already in the local cargo registry) and warm.
cd "$here/rust_counter"
cargo clean -q
t0=$(now); cargo build-sbf --tools-version "$tools" >"$results/rust-build.log" 2>&1; t1=$(now)
touch src/lib.rs
t2=$(now); cargo build-sbf --tools-version "$tools" >>"$results/rust-build.log" 2>&1; t3=$(now)
rust_cold=$(elapsed "$t0" "$t1"); rust_warm=$(elapsed "$t2" "$t3")
rust_so="$here/rust_counter/target/deploy/rust_counter.so"

# C: one translation unit, no cache to warm.
cd "$here"
t0=$(now); c_counter/build.sh "$tools" >"$results/c-build.log" 2>&1; t1=$(now)
c_time=$(elapsed "$t0" "$t1")
c_so="$here/c_counter/target/$tools/c_counter.so"

# Tests (both builds) + compute units.
set +e
SPIKE_TOOLS="$tools" SPIKE_CU_OUT="$results/cu.json" uv run pytest -q >"$results/pytest.log" 2>&1
status=$?
set -e

{
  echo "tools: $tools"
  echo "rust: cold ${rust_cold}s, warm ${rust_warm}s, size $(stat -c %s "$rust_so") bytes"
  echo "c:    build ${c_time}s, size $(stat -c %s "$c_so") bytes"
  echo "tests: $(tail -1 "$results/pytest.log") (exit $status)"
  echo "compute units:"; cat "$results/cu.json" 2>/dev/null || echo "  (none)"
} | tee "$results/summary.txt"
