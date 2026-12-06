#!/usr/bin/env bash
# The Storyline Monitor: extract new storyline days, add ERA5, detect events, write lists, cards and bulletins.
#
#   nrt_monitor.sh [--plan] [--config FILE] [--profile P] [--climate C]... [--through YYYYMMDD]
#                  [--expid ID] [--no-extract]
#
# A tick of each experiment calls it with --climate and --through (the newest day the experiment has
# simulated and checked). Without --through nothing is extracted; the analysis runs on what is there.
#
# Exit codes:
#   0   new days extracted or analyzed; with --plan, there is something to do
#   1   bad arguments
#   3   config, site, experiments file or a source missing or not supported here
#   4   a stage failed
#   5   an extracted file breaks the contract
#   6   a transfer from the FDB host failed
#   10  nothing to do, inputs not complete yet, or a run is already in progress

set -uo pipefail

usage() {
    echo "usage: nrt_monitor.sh [--plan] [--config FILE] [--profile P] [--climate C]..." \
        "[--through YYYYMMDD] [--expid ID] [--no-extract]" >&2
    exit 1
}

CONF=${NRT_MONITOR_CONF:-}
PROFILE=""
CLIMATES=()
THROUGH=""
EXPID=${NRT_EXPID:-}
PLAN_ONLY=0
EXTRACT=1
while [ $# -gt 0 ]; do
    case $1 in
    --config)
        CONF=${2:-}
        shift 2 || usage
        ;;
    --profile)
        PROFILE=${2:-}
        shift 2 || usage
        ;;
    --climate)
        CLIMATES+=("${2:-}")
        shift 2 || usage
        ;;
    --through)
        THROUGH=${2:-}
        shift 2 || usage
        ;;
    --expid)
        EXPID=${2:-}
        shift 2 || usage
        ;;
    --plan)
        PLAN_ONLY=1
        shift
        ;;
    --no-extract)
        EXTRACT=0
        shift
        ;;
    --help | -h) usage ;;
    *)
        echo "ERROR: unknown argument $1" >&2
        usage
        ;;
    esac
done
for c in "${CLIMATES[@]}"; do
    case $c in hist | cont | p2k) ;; *)
        echo "ERROR: --climate is hist, cont or p2k (got '$c')" >&2
        exit 1
        ;;
    esac
done
[ ${#CLIMATES[@]} -gt 0 ] || CLIMATES=(hist cont p2k)
if [ -n "${THROUGH}" ] && ! [[ ${THROUGH} =~ ^[0-9]{8}$ ]]; then
    echo "ERROR: --through must be YYYYMMDD (got '${THROUGH}')" >&2
    exit 1
fi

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
PROFILE=${PROFILE:-${NRT_PROFILE:-0.25deg}}
WORK=${NRT_MONITOR_WORK:-${ROOT}/work}
EXPERIMENTS=${NRT_EXPERIMENTS:-${ROOT}/experiments.yml}
RECORD_START=${NRT_RECORD_START:-}
MAX_DAYS=${NRT_MAX_DAYS_PER_RUN:-7}
SOURCE=${NRT_MONITOR_SOURCE:-fdb-ssh}
STALE_LOCK_MINUTES=${NRT_STALE_LOCK_MINUTES:-360}
if [ ! -f "${EXPERIMENTS}" ] || ! [[ ${RECORD_START} =~ ^[0-9]{8}$ ]]; then
    echo "ERROR: need ${EXPERIMENTS} and NRT_RECORD_START=YYYYMMDD in ${CONF}" >&2
    exit 3
fi
PATH=${NRT_PIXI_BIN:+${NRT_PIXI_BIN}:}${PATH}
VERSION=$(git -C "${ROOT}" describe --tags --always --dirty 2>/dev/null || echo unknown)

RUN_ID=$(date -u +%Y%m%dT%H%M%SZ)-$$
START_EPOCH=$(date -u +%s)
RUN_USER=$(id -un)
RUN_HOST=$(hostname -s)
CALLER=${SSH_CLIENT:+ssh:${SSH_CLIENT%% *}}
CALLER=${CALLER:-local}
LOG_DIR=${WORK}/logs
mkdir -p "${LOG_DIR}" || exit 3
EVENTS=${LOG_DIR}/events.jsonl
LOGFILE=${LOG_DIR}/${RUN_ID}.log
exec > >(tee -a "${LOGFILE}") 2>&1

# A JSON string of $1.
js() {
    local s=${1//\\/\\\\}
    s=${s//\"/\\\"}
    printf '"%s"' "${s}"
}

# One flat JSON object per line, identity on every line, as the forcing driver writes them.
log_event() {
    local event=$1 extra=""
    shift
    while [ $# -gt 0 ]; do
        extra="${extra},\"$1\":$2"
        shift 2
    done
    printf '{"ts":"%s","run_id":%s,"event":"%s","expid":%s,"profile":%s,"through":%s,"user":%s,"host":%s%s}\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(js "${RUN_ID}")" "${event}" "$(js "${EXPID}")" "$(js "${PROFILE}")" \
        "$(js "${THROUGH}")" "$(js "${RUN_USER}")" "$(js "${RUN_HOST}")" "${extra}" >>"${EVENTS}"
}

LOCK=${WORK}/.lock
# shellcheck disable=SC2329  # called by the trap
on_exit() {
    local rc=$?
    log_event end rc "${rc}" duration_seconds "$(($(date -u +%s) - START_EPOCH))"
    [ "${HAVE_LOCK:-0}" = 1 ] && rm -rf "${LOCK}"
    # An idle tick is the common case; events.jsonl records it, a log per tick would add nothing.
    [ "${rc}" -eq 10 ] && rm -f "${LOGFILE}"
}
trap on_exit EXIT

# mkdir is atomic everywhere, flock is not. A lock from a dead run on this host, or an old one from another, goes.
if ! mkdir "${LOCK}" 2>/dev/null; then
    read -r lock_host lock_pid <"${LOCK}/owner" 2>/dev/null
    lock_mtime=$(stat -c %Y "${LOCK}" 2>/dev/null || stat -f %m "${LOCK}")
    lock_age=$((($(date +%s) - lock_mtime) / 60))
    if { [ "${lock_host:-}" = "${RUN_HOST}" ] && kill -0 "${lock_pid:-0}" 2>/dev/null; } ||
        { [ "${lock_host:-}" != "${RUN_HOST}" ] && [ "${lock_age}" -lt "${STALE_LOCK_MINUTES}" ]; }; then
        log_event already_running
        exit 10
    fi
    log_event stale_lock lock_host "$(js "${lock_host:-}")" age_minutes "${lock_age}"
    rm -rf "${LOCK}" && mkdir "${LOCK}" || exit 10
fi
HAVE_LOCK=1
echo "${RUN_HOST} $$" >"${LOCK}/owner"

if ! hook=$(pixi shell-hook --manifest-path "${ROOT}/pixi.toml") || ! eval "${hook}"; then
    echo "ERROR: pixi env not usable; run nrt_monitor_setup.sh" >&2
    exit 3
fi
export PYTHONPATH=${ROOT}/src${PYTHONPATH:+:${PYTHONPATH}}
PY=(python -m storyline_monitor --work "${WORK}" --profile "${PROFILE}")
pyval() { python -c "$@"; }

log_event start root "$(js "${ROOT}")" work "$(js "${WORK}")" site "$(js "${NRT_SITE}")" source "$(js "${SOURCE}")" \
    climates "$(js "${CLIMATES[*]}")" caller "$(js "${CALLER}")" driver_version "$(js "${VERSION}")" pid "$$"
echo "=============================================================="
echo " Storyline Monitor   run_id ${RUN_ID}   (driver ${VERSION}, profile ${PROFILE})"
echo "   expid ${EXPID:-<none>}   climates ${CLIMATES[*]}   through ${THROUGH:-<not given>}"
echo "   who ${RUN_USER}@${RUN_HOST}  caller ${CALLER}   site ${NRT_SITE}  source ${SOURCE}"
echo "   work ${WORK}"
echo "=============================================================="

read -ra MEMBERS <<<"$(pyval "import sys; from storyline_monitor.config import experiments as e; print(*e(sys.argv[1])['members'])" "${EXPERIMENTS}")"
[ ${#MEMBERS[@]} -gt 0 ] || exit 3
STATUS=$("${PY[@]}" status --record-start "${RECORD_START}" --members "${MEMBERS[@]}") || exit 4
newest() { pyval "import json,sys; print(json.loads(sys.argv[1]).get(sys.argv[2],''))" "${STATUS}" "$1"; }
next_day() { pyval "import pandas as p,sys; print((p.Timestamp(sys.argv[1])+p.Timedelta(days=1)).strftime('%Y%m%d'))" "$1"; }
min_day() { pyval "import sys; print(min(sys.argv[1:]))" "$@"; }
plus_days() { pyval "import pandas as p,sys; print((p.Timestamp(sys.argv[1])+p.Timedelta(days=int(sys.argv[2]))).strftime('%Y%m%d'))" "$1" "$2"; }

# Runs stdin as a bash script on the FDB host, or here for a local source.
on_fdb() {
    if [ "${SOURCE}" = fdb-ssh ]; then
        ssh -o BatchMode=yes -o ConnectTimeout=30 "${NRT_FDB_HOST}" bash -s
    else
        bash -s
    fi
}

WORKED=0
if [ "${EXTRACT}" = 1 ] && [ -n "${THROUGH}" ]; then
    case ${SOURCE} in
    fdb-ssh)
        if [ -z "${NRT_FDB_HOST:-}" ] || [ -z "${NRT_FDB_CLONE:-}" ] || [ -z "${NRT_FDB_WORK:-}" ]; then
            echo "ERROR: source fdb-ssh needs NRT_FDB_HOST, NRT_FDB_CLONE and NRT_FDB_WORK" >&2
            exit 3
        fi
        ;;
    fdb-local)
        NRT_FDB_CLONE=${ROOT}
        NRT_FDB_WORK=${WORK}
        ;;
    *)
        echo "ERROR: model source '${SOURCE}' is not supported in this version (fdb-ssh, fdb-local)" >&2
        exit 3
        ;;
    esac
    GRID=$(pyval "import sys; from storyline_monitor.config import definitions as d; print(d(sys.argv[1])['grid'])" "${PROFILE}")
    RES=$(pyval "import sys; from storyline_monitor.config import definitions as d; print(d(sys.argv[1])['model_resolution'])" "${PROFILE}")
    for c in "${CLIMATES[@]}"; do
        last=$(newest "${c}")
        first=${RECORD_START}
        [ -n "${last}" ] && [ "${last}" -ge "${RECORD_START}" ] && first=$(next_day "${last}")
        [ "${first}" -le "${THROUGH}" ] || continue
        upto=$(min_day "${THROUGH}" "$(plus_days "${first}" $((MAX_DAYS - 1)))")
        if [ "${PLAN_ONLY}" = 1 ]; then
            echo "plan: extract ${c} ${first}..${upto}"
            WORKED=1
            continue
        fi
        eval "$(pyval "import sys; from storyline_monitor.config import shell; print(shell(*sys.argv[1:]))" "${EXPERIMENTS}" "${c}")" || exit 3
        for m in "${MEMBERS[@]}"; do
            rdir=${NRT_FDB_WORK}/extract/${c}/r${m}
            log_event extract_start climate "$(js "${c}")" member "${m}" first "$(js "${first}")" last "$(js "${upto}")"
            args=(--experiment "${X_EXPERIMENT}" --member "${m}" --first "${first}" --last "${upto}" --out "${rdir}"
                --fdb-home "${X_FDB_HOME}" --expver "${X_EXPVER}" --keys "${X_FDB_KEYS}" --grid "${GRID}"
                --resolution "${RES}" --expid "${X_EXPID}")
            [ -n "${X_CDD_DIR}" ] && args+=(--cdd-dir "${X_CDD_DIR}")
            if ! on_fdb <<<"$(printf '%q ' "${NRT_FDB_CLONE}/nrt_monitor_extract.sh" "${args[@]}")"; then
                log_event extract_failed climate "$(js "${c}")" member "${m}"
                exit 4
            fi
            if [ "${SOURCE}" = fdb-ssh ]; then
                mkdir -p "${WORK}/extract/${c}/r${m}"
                if ! rsync -a --partial-dir=.rsync-partial --exclude='*.part' \
                    "${NRT_FDB_HOST}:${rdir}/" "${WORK}/extract/${c}/r${m}/"; then
                    log_event pull_failed climate "$(js "${c}")" member "${m}"
                    exit 6
                fi
            fi
        done
        if ! "${PY[@]}" validate --first "${first}" --last "${upto}" --members "${MEMBERS[@]}"; then
            log_event contract_failed climate "$(js "${c}")" first "$(js "${first}")" last "$(js "${upto}")"
            exit 5
        fi
        log_event extracted climate "$(js "${c}")" first "$(js "${first}")" last "$(js "${upto}")"
        WORKED=1
    done
fi

# The analysis moves only as far as all three climates have come.
STATUS=$("${PY[@]}" status --record-start "${RECORD_START}" --members "${MEMBERS[@]}") || exit 4
COMMON=$(pyval "import json,sys; d=json.loads(sys.argv[1]); v=list(d.values()); print(min(v) if all(v) else '')" "${STATUS}")
DONE_FILE=${WORK}/products/${PROFILE}/analyzed_through
DONE=$(cat "${DONE_FILE}" 2>/dev/null || echo "")
if [ -z "${COMMON}" ] || [ "${COMMON}" -lt "${RECORD_START}" ] || { [ -n "${DONE}" ] && [ "${COMMON}" -le "${DONE}" ]; }; then
    log_event analysis_waits common "$(js "${COMMON}")" analyzed "$(js "${DONE}")"
    echo "analysis: nothing new (all three climates through ${COMMON:-none}, analyzed through ${DONE:-none})"
    [ "${WORKED}" = 1 ] && exit 0
    exit 10
fi
if [ "${PLAN_ONLY}" = 1 ]; then
    echo "plan: analyze through ${COMMON}"
    exit 0
fi

if [ ! -f "${WORK}/reference/thresholds_${PROFILE}.nc" ]; then
    echo "ERROR: no reference ${WORK}/reference/thresholds_${PROFILE}.nc; build it once (docs/deployment.md)" >&2
    exit 3
fi
LOOKBACK=$(pyval "import sys; from storyline_monitor.config import definitions as d; print(max(d(sys.argv[1])['lookback_days'].values()))" "${PROFILE}")
# Every day since the last analysis is analyzed (in weekly steps), so ERA5 starts a lookback before the first.
SINCE=${RECORD_START}
[ -n "${DONE}" ] && SINCE=$(next_day "${DONE}")
ERA5_FIRST=$(pyval "import sys; print(max(sys.argv[1], sys.argv[2]))" "${RECORD_START}" "$(plus_days "${SINCE}" $((1 - LOOKBACK)))")
ERA5_ARGS=(--pool "${NRT_ERA5_POOL:-/pool/data/ERA5}")
case ${NRT_ERA5_SOURCE:-pool} in
pool) ;;
cds)
    ERA5_ARGS=(--source cds --pool "${NRT_ERA5_DIR:-${ROOT}/era5-cache}")
    [ "${NRT_ERA5_KEEP:-1}" = 1 ] || ERA5_ARGS+=(--no-keep)
    ;;
*)
    echo "ERROR: ERA5 source '${NRT_ERA5_SOURCE}' is not supported (pool, cds)" >&2
    exit 3
    ;;
esac
echo "era5: ${ERA5_FIRST}..${COMMON} ${ERA5_ARGS[*]}"
if ! "${PY[@]}" era5 --first "${ERA5_FIRST}" --last "${COMMON}" "${ERA5_ARGS[@]}" --cdo "${NRT_CDO:-cdo}"; then
    log_event era5_failed first "$(js "${ERA5_FIRST}")" last "$(js "${COMMON}")"
    exit 4
fi
if ! summary=$("${PY[@]}" run --through "${COMMON}" --since "${SINCE}" --record-start "${RECORD_START}" \
    --members "${MEMBERS[@]}"); then
    log_event analysis_failed common "$(js "${COMMON}")"
    exit 4
fi
printf '%s\n' "${summary}"
mkdir -p "${DONE_FILE%/*}" && echo "${COMMON}" >"${DONE_FILE}"
log_event analyzed common "$(js "${COMMON}")" summary "$(tail -1 <<<"${summary}")"
exit 0
