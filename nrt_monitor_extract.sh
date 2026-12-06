#!/usr/bin/env bash
# Extract storyline days from the FDB of this machine, inside the container NRT_SIF (one with fdb-read and ecCodes).
# The driver calls it over ssh.
#
#   nrt_monitor_extract.sh --experiment E --member M --first YYYYMMDD --last YYYYMMDD --out DIR --fdb-home DIR
#                          [--expver X] [--keys K] [--grid G] [--resolution R] [--expid ID] [--cdd-dir DIR]
#                          [--box X0 X1 Y0 Y1]
#
# Exit codes: 0 done (incomplete days are listed and skipped), 1 bad arguments, 3 site or container missing,
# 4 the read failed.

set -uo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
FDB_HOME_ARG=""
ARGS=()
while [ $# -gt 0 ]; do
    case $1 in
    --fdb-home)
        FDB_HOME_ARG=${2:-}
        shift 2 || exit 1
        ;;
    --box)
        ARGS+=("$1" "${2:-}" "${3:-}" "${4:-}" "${5:-}")
        shift 5 || exit 1
        ;;
    --*)
        ARGS+=("$1" "${2:-}")
        shift 2 || exit 1
        ;;
    *)
        echo "ERROR: unknown argument $1" >&2
        exit 1
        ;;
    esac
done
[ -n "${FDB_HOME_ARG}" ] || {
    echo "ERROR: --fdb-home is required" >&2
    exit 1
}

CONF=${NRT_MONITOR_CONF:-${ROOT}/nrt_monitor.conf}
# shellcheck source=/dev/null
[ -f "${CONF}" ] && . "${CONF}"
SITE_FILE=${ROOT}/sites/${NRT_EXTRACT_SITE:-${NRT_SITE:-}}.conf
if [ ! -f "${SITE_FILE}" ]; then
    echo "ERROR: no site file ${SITE_FILE}; set NRT_SITE (or NRT_EXTRACT_SITE) in ${CONF}" >&2
    exit 3
fi
# shellcheck source=/dev/null
. "${SITE_FILE}"
if [ -z "${NRT_SIF:-}" ] || [ ! -f "${NRT_SIF}" ]; then
    echo "ERROR: container '${NRT_SIF:-}' not found; set NRT_SIF" >&2
    exit 3
fi
[ -n "${NRT_CONTAINER_MODULE:-}" ] && module load "${NRT_CONTAINER_MODULE}" >/dev/null 2>&1
RUNTIME=${NRT_CONTAINER_RUNTIME:-singularity}

export SINGULARITYENV_FDB_HOME=${FDB_HOME_ARG} APPTAINERENV_FDB_HOME=${FDB_HOME_ARG}
export SINGULARITYENV_PYTHONPATH=${ROOT}/src APPTAINERENV_PYTHONPATH=${ROOT}/src
nice -n 10 "${RUNTIME}" exec -B "${NRT_CONTAINER_BIND:-/gpfs}" "${NRT_SIF}" \
    python -m storyline_monitor.extract "${ARGS[@]}"
