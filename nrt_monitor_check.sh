#!/usr/bin/env bash
# ok() always succeeds, so `test && ok || bad` is an if-then-else here.
# shellcheck disable=SC2015
# Check that this clone can run its part of the monitor, before a real day depends on it.
#
#   nrt_monitor_check.sh [--config FILE] [--extract-only]
#
# Exit codes: 0 all checks pass, 1 at least one failed, 3 config or site file missing.

set -uo pipefail

CONF=${NRT_MONITOR_CONF:-}
EXTRACT_ONLY=0
while [ $# -gt 0 ]; do
    case $1 in
    --config)
        CONF=${2:-}
        shift 2 || exit 1
        ;;
    --extract-only)
        EXTRACT_ONLY=1
        shift
        ;;
    *)
        echo "usage: nrt_monitor_check.sh [--config FILE] [--extract-only]" >&2
        exit 1
        ;;
    esac
done

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
CONF=${CONF:-${ROOT}/nrt_monitor.conf}
if [ ! -f "${CONF}" ]; then
    echo "ERROR: no config ${CONF}; run nrt_monitor_setup.sh" >&2
    exit 3
fi
# shellcheck source=/dev/null
. "${CONF}" || exit 3
SITE_FILE=${ROOT}/sites/${NRT_SITE:-}.conf
if [ -z "${NRT_SITE:-}" ] || [ ! -f "${SITE_FILE}" ]; then
    echo "ERROR: ${CONF} needs an NRT_SITE with a sites/<name>.conf" >&2
    exit 3
fi
# shellcheck source=/dev/null
. "${SITE_FILE}" || exit 3
PATH=${NRT_PIXI_BIN:+${NRT_PIXI_BIN}:}${PATH}
PROFILE=${NRT_PROFILE:-0.25deg}
WORK=${NRT_MONITOR_WORK:-${ROOT}/work}

FAILED=0
ok() { printf '  ok    %s\n' "$*"; }
warn() { printf '  warn  %s\n' "$*"; }
bad() {
    printf '  FAIL  %s\n' "$*"
    FAILED=1
}

echo "site ${NRT_SITE}, clone ${ROOT}, profile ${PROFILE}"

if [ "${EXTRACT_ONLY}" = 1 ]; then
    if [ -n "${NRT_SIF:-}" ] && [ -f "${NRT_SIF}" ]; then
        ok "container ${NRT_SIF}"
    else
        bad "container '${NRT_SIF:-}' not found; set NRT_SIF"
    fi
    [ -n "${NRT_CONTAINER_MODULE:-}" ] && module load "${NRT_CONTAINER_MODULE}" >/dev/null 2>&1
    if command -v "${NRT_CONTAINER_RUNTIME:-singularity}" >/dev/null 2>&1; then
        ok "${NRT_CONTAINER_RUNTIME:-singularity} available"
        if [ "${FAILED}" = 0 ] && SINGULARITYENV_PYTHONPATH=${ROOT}/src APPTAINERENV_PYTHONPATH=${ROOT}/src \
            "${NRT_CONTAINER_RUNTIME:-singularity}" exec -B "${NRT_CONTAINER_BIND:-/gpfs}" "${NRT_SIF}" \
            sh -c 'command -v fdb-read && python -c "import storyline_monitor.extract, eccodes, scipy.spatial"' \
            >/dev/null 2>&1; then
            ok "the container has fdb-read, ecCodes and scipy, and the extractor imports"
        else
            bad "the container lacks fdb-read, eccodes or scipy, or storyline_monitor.extract does not import"
        fi
    else
        bad "no ${NRT_CONTAINER_RUNTIME:-singularity} on PATH"
    fi
    [ "${FAILED}" = 0 ] && echo "all checks passed" || echo "checks FAILED"
    exit "${FAILED}"
fi

# 1. The CLI, the environment and the package fail separately.
if command -v pixi >/dev/null 2>&1; then
    ok "pixi CLI $(command -v pixi)"
else
    bad "no pixi on PATH; check NRT_PIXI_BIN in sites/${NRT_SITE}.conf"
fi
run() { PYTHONPATH=${ROOT}/src pixi run --manifest-path "${ROOT}/pixi.toml" "$@"; }
if run python -c "import storyline_monitor" >/dev/null 2>&1; then
    ok "pixi env imports storyline_monitor"
else
    bad "pixi env cannot import storyline_monitor; run nrt_monitor_setup.sh"
fi
if run cdo --version >/dev/null 2>&1 || command -v cdo >/dev/null 2>&1; then
    ok "cdo available"
else
    bad "cdo not found"
fi
command -v rsync >/dev/null 2>&1 && ok "rsync available" || bad "rsync not found"
if run python -c "import sys; from storyline_monitor.config import definitions; definitions(sys.argv[1])" "${PROFILE}" >/dev/null 2>&1; then
    ok "profile ${PROFILE} loads"
else
    bad "profile ${PROFILE} not in definitions/"
fi

# 2. The record and the experiments.
[[ ${NRT_RECORD_START:-} =~ ^[0-9]{8}$ ]] && ok "record starts ${NRT_RECORD_START}" ||
    bad "NRT_RECORD_START must be YYYYMMDD"
EXP=${NRT_EXPERIMENTS:-${ROOT}/experiments.yml}
if [ -f "${EXP}" ] && run python -c "import sys; from storyline_monitor.config import experiments; experiments(sys.argv[1])" "${EXP}" >/dev/null 2>&1; then
    ok "experiments ${EXP}"
else
    bad "experiments file ${EXP} missing or invalid; start from experiments.yml.example"
fi

# 3. ERA5 and the reference.
case ${NRT_ERA5_SOURCE:-pool} in
pool) [ -d "${NRT_ERA5_POOL:-/pool/data/ERA5}" ] && ok "ERA5 pool ${NRT_ERA5_POOL:-/pool/data/ERA5}" ||
    bad "ERA5 pool ${NRT_ERA5_POOL:-/pool/data/ERA5} not readable" ;;
cds)
    rc=${HOME}/.cdsapirc
    if [ ! -f "${rc}" ]; then
        bad "ERA5 source is cds but there is no ~/.cdsapirc"
    else
        grep -q '^url:' "${rc}" && grep -q '^key:' "${rc}" && ok "${rc} has a url and a key" ||
            bad "${rc} is missing its url or key line"
        mode=$(stat -c %a "${rc}" 2>/dev/null || stat -f %Lp "${rc}")
        case ${mode} in
        *00) ok "${rc} is owner-only" ;;
        *) warn "${rc} is mode ${mode}, readable beyond its owner" ;;
        esac
        run python -c 'import cdsapi; cdsapi.Client()' >/dev/null 2>&1 && ok "cdsapi accepts ~/.cdsapirc" ||
            bad "cdsapi cannot use ~/.cdsapirc"
        code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 \
            https://cds.climate.copernicus.eu/api/retrieve/v1/processes 2>/dev/null)
        case ${code} in
        000 | "") warn "CDS did not answer; check egress from this node" ;;
        *) ok "CDS reachable (${code}); the dataset licence is proven by the first retrieval, not here" ;;
        esac
    fi
    run grib_copy -V >/dev/null 2>&1 && ok "grib_copy available" || bad "grib_copy not found"
    mkdir -p "${NRT_ERA5_DIR:-${ROOT}/era5-cache}" 2>/dev/null && [ -w "${NRT_ERA5_DIR:-${ROOT}/era5-cache}" ] &&
        ok "ERA5 cache ${NRT_ERA5_DIR:-${ROOT}/era5-cache}" || bad "ERA5 cache ${NRT_ERA5_DIR:-${ROOT}/era5-cache} not writable"
    ;;
*) bad "ERA5 source '${NRT_ERA5_SOURCE}' not supported (pool, cds)" ;;
esac
if [ -f "${WORK}/reference/thresholds_${PROFILE}.nc" ]; then
    if run python -c "import sys; from storyline_monitor import config, io, reference
reference.load(io.Work(sys.argv[1]), config.definitions(sys.argv[2]))" "${WORK}" "${PROFILE}" >/dev/null 2>&1; then
        ok "reference ${WORK}/reference/thresholds_${PROFILE}.nc matches profile ${PROFILE}"
    else
        bad "reference ${WORK}/reference/thresholds_${PROFILE}.nc was built from other settings; build it again"
    fi
else
    warn "no reference yet; build it once, or copy it from a pool site (docs/deployment.md)"
fi

# 4. The FDB host, when extraction is remote.
case ${NRT_MONITOR_SOURCE:-fdb-ssh} in
fdb-ssh)
    if [ -z "${NRT_FDB_HOST:-}" ] || [ -z "${NRT_FDB_CLONE:-}" ] || [ -z "${NRT_FDB_WORK:-}" ]; then
        bad "fdb-ssh needs NRT_FDB_HOST, NRT_FDB_CLONE and NRT_FDB_WORK"
    elif ssh -o BatchMode=yes -o ConnectTimeout=30 "${NRT_FDB_HOST}" \
        "test -x '${NRT_FDB_CLONE}/nrt_monitor_extract.sh' && mkdir -p '${NRT_FDB_WORK}'" 2>/dev/null; then
        ok "FDB host ${NRT_FDB_HOST}: clone and work directory"
    else
        bad "FDB host ${NRT_FDB_HOST}: no ssh, no clone at ${NRT_FDB_CLONE}, or ${NRT_FDB_WORK} not writable"
    fi
    ;;
fdb-local) ok "extracting on this machine" ;;
*) bad "model source '${NRT_MONITOR_SOURCE}' not supported (fdb-ssh, fdb-local)" ;;
esac

# 5. Where the products go.
mkdir -p "${WORK}/logs" 2>/dev/null && [ -w "${WORK}" ] && ok "work ${WORK} writable" || bad "work ${WORK} not writable"

[ "${FAILED}" = 0 ] && echo "all checks passed" || echo "checks FAILED"
exit "${FAILED}"
