#!/usr/bin/env bash
# Prepare this clone to run: the work directory, the pixi env (analysis sites) and nrt_monitor.conf.
#
#   nrt_monitor_setup.sh --site NAME [--extract-only]
#
# --extract-only sets up a clone on the FDB host, which needs the container and no pixi env.
# Re-runnable: an existing nrt_monitor.conf is never overwritten.
# Exit codes: 0 ready, 1 bad arguments or a failed step, 3 no sites/NAME.conf.

set -uo pipefail

usage() {
    echo "usage: nrt_monitor_setup.sh --site NAME [--extract-only]" >&2
    exit 1
}

SITE=""
EXTRACT_ONLY=0
while [ $# -gt 0 ]; do
    case $1 in
    --site)
        SITE=${2:-}
        shift 2 || usage
        ;;
    --extract-only)
        EXTRACT_ONLY=1
        shift
        ;;
    *) usage ;;
    esac
done
[ -n "${SITE}" ] || usage

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [ ! -f "${ROOT}/sites/${SITE}.conf" ]; then
    echo "ERROR: no sites/${SITE}.conf" >&2
    exit 3
fi
# shellcheck source=/dev/null
. "${ROOT}/sites/${SITE}.conf"
PATH=${NRT_PIXI_BIN:+${NRT_PIXI_BIN}:}${PATH}

mkdir -p "${ROOT}/work/logs" || exit 1
chmod 2750 "${ROOT}" "${ROOT}/work" "${ROOT}/work/logs"

if [ "${EXTRACT_ONLY}" = 0 ]; then
    if ! command -v pixi >/dev/null 2>&1; then
        echo "ERROR: no pixi on PATH; NRT_PIXI_BIN is '${NRT_PIXI_BIN:-unset}'" >&2
        exit 1
    fi
    env_ok() {
        pixi run --manifest-path "${ROOT}/pixi.toml" python -c "import storyline_monitor" >/dev/null 2>&1
    }
    export PYTHONPATH=${ROOT}/src${PYTHONPATH:+:${PYTHONPATH}}
    if env_ok; then
        echo "pixi env ready"
    else
        # `pixi install` does not repair a moved env (its shebangs keep the old prefix), so solve afresh.
        if [ -d "${ROOT}/.pixi" ]; then
            broken=${ROOT}/.pixi.broken-$(date -u +%Y%m%dT%H%M%SZ)
            echo "env not runnable, moving it to ${broken}"
            mv "${ROOT}/.pixi" "${broken}" || exit 1
        fi
        pixi install --manifest-path "${ROOT}/pixi.toml" || exit 1
        if ! env_ok; then
            echo "ERROR: storyline_monitor still not importable from ${ROOT}/pixi.toml" >&2
            exit 1
        fi
    fi
fi

CONF=${ROOT}/nrt_monitor.conf
if [ -f "${CONF}" ]; then
    echo "config present, left alone: ${CONF}"
else
    sed -e "s|^NRT_SITE=.*|NRT_SITE=${SITE}|" "${ROOT}/nrt_monitor.conf.example" >"${CONF}" || exit 1
    echo "wrote ${CONF}; set NRT_RECORD_START and NRT_EXPERIMENTS, and the NRT_FDB_* values for fdb-ssh"
fi
args=()
[ "${EXTRACT_ONLY}" = 1 ] && args=(--extract-only)
if ! "${ROOT}/nrt_monitor_check.sh" "${args[@]}"; then
    echo "not ready yet: fix the FAIL lines above and re-run" >&2
    exit 1
fi
echo "ready: ${ROOT}"
