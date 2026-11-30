#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
dest="$PWD/build"
model="$PWD/../secure_sface"
mkdir -p "$dest"
case "${1:-}" in
  native)
    cc -O2 -ffp-contract=off -fno-strict-aliasing -DEXP_NATIVE -fPIC -shared \
      -I"$model/tests/stubs" -I"$model" -I"$model/generated" -IA -IC -Icamera \
      ta/experiment.c ta/kernels.c camera/frame.c -fno-math-errno -lcrypto -o "$dest/native.so"
    cc -O2 -ffp-contract=off -fPIC -shared -I"$model" -I"$model/generated" \
      A/test_oracle.c "$model/runtime.c" -o "$dest/test_oracle.so" ;;
  plain)
    cc -O2 -ffp-contract=off -fno-strict-aliasing -fno-math-errno -fPIC -shared \
      -I"$model" -I"$model/generated" A/test_oracle.c camera/frame.c "$model/runtime.c" -lm -o "$dest/plain_sface.so" ;;
  jetson|heap-probe)
    : "${TA_DEV_KIT_DIR:?Set TA_DEV_KIT_DIR to the R35.5 ARM64 TA dev kit}"
    : "${OPTEE_CLIENT_EXPORT:?Set OPTEE_CLIENT_EXPORT to the libteec include/lib prefix}"
    heap_stats=n
    if grep -qs '^#define CFG_WITH_STATS 1$' "$TA_DEV_KIT_DIR/host_include/conf.h"; then
      heap_stats=y
    fi
    ta_options=() bridge_options=()
    if [[ "$1" == heap-probe ]]; then
      [[ "$heap_stats" == y ]] || { echo "heap-probe needs an SDK with CFG_WITH_STATS=y" >&2; exit 1; }
      dest="$dest/heap-probe"
      ta_options=(BINARY=672c27e6-0a62-45fa-a2dd-bae30d340fac CPPFLAGS=-DEXP_PROTOCOL_HEAP)
      bridge_options=(-DEXP_PROTOCOL_HEAP)
    fi
    make -C ta "${ta_options[@]}" EXPERIMENT_HEAP_STATS="$heap_stats" O="$dest/ta" TA_DEV_KIT_DIR="$TA_DEV_KIT_DIR" CROSS_COMPILE="${CROSS_COMPILE:-}" PYTHON3="${PYTHON3:-python3}"
    "${CROSS_COMPILE:-}gcc" "${bridge_options[@]}" -fPIC -O2 -shared -I"$OPTEE_CLIENT_EXPORT/include" ta/bridge.c \
      -L"$OPTEE_CLIENT_EXPORT/lib" -lteec -o "$dest/bridge.so" ;;
  *) echo "Usage: $0 {native|plain|jetson|heap-probe}" >&2; exit 2 ;;
esac
