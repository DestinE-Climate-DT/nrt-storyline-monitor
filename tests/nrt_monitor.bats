# Driver interface: arguments, exit codes, the lock, remote extraction, the contract gate.

setup() {
    ROOT=${BATS_TEST_TMPDIR}/clone
    REPO=${BATS_TEST_DIRNAME}/..
    mkdir -p "${ROOT}/sites" "${ROOT}/remote"
    cp "${REPO}/nrt_monitor.sh" "${REPO}/pixi.toml" "${ROOT}/"
    cp -R "${REPO}/src" "${REPO}/definitions" "${ROOT}/"
    cp "${REPO}/sites/levante.conf" "${ROOT}/sites/"
    MOCKS=${BATS_TEST_DIRNAME}/mocks
    cp "${MOCKS}/nrt_monitor_extract.sh" "${ROOT}/remote/"
    export MOCK_ENV=${MOCK_ENV:-${REPO}/.pixi/envs/default}
    export PYTHONPATH=${ROOT}/src
    PATH=${MOCKS}:${PATH}
    WORK=${ROOT}/work
    cat >"${ROOT}/experiments.yml" <<YML
fdb_keys: "class=d1,dataset=climate-dt,activity=story-nudging,generation=2,model=IFS-FESOM"
members: [1, 2]
climates:
  hist: {expid: t0zz, experiment: hist, expver: t0zz, fdb_home: /fdb/hist}
  cont: {expid: t0zy, experiment: cont, expver: t0zy, fdb_home: /fdb/cont}
  p2k: {expid: t0zx, experiment: Tplus2.0K, expver: t0zx, fdb_home: /fdb/p2k}
YML
    cat >"${ROOT}/nrt_monitor.conf" <<CONF
NRT_SITE=levante
NRT_PIXI_BIN=${MOCKS}
NRT_PROFILE=1deg
NRT_RECORD_START=20260701
NRT_EXPERIMENTS=${ROOT}/experiments.yml
NRT_MAX_DAYS_PER_RUN=3
NRT_MONITOR_SOURCE=fdb-ssh
NRT_FDB_HOST=mn5
NRT_FDB_CLONE=${ROOT}/remote
NRT_FDB_WORK=${BATS_TEST_TMPDIR}/fdbwork
CONF
}

@test "no config: 3" {
    rm "${ROOT}/nrt_monitor.conf"
    run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 3 ]
}

@test "unknown climate or a malformed day: 1" {
    run "${ROOT}/nrt_monitor.sh" --climate future
    [ "${status}" -eq 1 ]
    run "${ROOT}/nrt_monitor.sh" --through 2026-07-01
    [ "${status}" -eq 1 ]
}

@test "no record start: 3" {
    sed -i.bak '/NRT_RECORD_START/d' "${ROOT}/nrt_monitor.conf"
    run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 3 ]
}

@test "pixi hook that does not evaluate: 3" {
    MOCK_BAD_HOOK=1 run "${ROOT}/nrt_monitor.sh" --plan
    [ "${status}" -eq 3 ]
}

@test "idle tick: 10, no run log left, start and end in events.jsonl" {
    run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 10 ]
    [ -z "$(find "${WORK}/logs" -name '*.log')" ]
    grep -q '"event":"start"' "${WORK}/logs/events.jsonl"
    grep -q '"event":"end".*"rc":10' "${WORK}/logs/events.jsonl"
}

@test "plan: capped at NRT_MAX_DAYS_PER_RUN from the record start, nothing extracted" {
    run "${ROOT}/nrt_monitor.sh" --plan --climate hist --through 20260710
    [ "${status}" -eq 0 ]
    [[ ${output} == *"plan: extract hist 20260701..20260703"* ]]
    [ ! -d "${WORK}/extract" ]
}

@test "unsupported model source: 3" {
    echo NRT_MONITOR_SOURCE=polytope >>"${ROOT}/nrt_monitor.conf"
    run "${ROOT}/nrt_monitor.sh" --climate hist --through 20260701
    [ "${status}" -eq 3 ]
}

@test "extract over ssh, pull back, validate; analysis waits for the other climates: 0" {
    export MOCK_ARGV=${BATS_TEST_TMPDIR}/argv
    run "${ROOT}/nrt_monitor.sh" --expid t0zz --climate hist --through 20260702
    [ "${status}" -eq 0 ]
    for m in 1 2; do
        [ -f "${WORK}/extract/hist/r${m}/2026/20260701.nc" ]
        [ -f "${WORK}/extract/hist/r${m}/2026/20260702.nc" ]
    done
    grep -qx /fdb/hist "${MOCK_ARGV}"
    grep -q '"event":"extracted"' "${WORK}/logs/events.jsonl"
    grep -q '"event":"analysis_waits"' "${WORK}/logs/events.jsonl"
    # The next tick starts after the newest complete day.
    run "${ROOT}/nrt_monitor.sh" --plan --climate hist --through 20260710
    [[ ${output} == *"plan: extract hist 20260703..20260705"* ]]
}

@test "a file that breaks the contract: 5" {
    MOCK_BAD_UNITS=1 run "${ROOT}/nrt_monitor.sh" --climate hist --through 20260701
    [ "${status}" -eq 5 ]
    grep -q '"event":"contract_failed"' "${WORK}/logs/events.jsonl"
}

@test "a failed read on the FDB host: 4" {
    MOCK_EXTRACT_RC=4 run "${ROOT}/nrt_monitor.sh" --climate hist --through 20260701
    [ "${status}" -eq 4 ]
}

@test "a failed pull: 6" {
    MOCK_RSYNC_RC=23 run "${ROOT}/nrt_monitor.sh" --climate hist --through 20260701
    [ "${status}" -eq 6 ]
}

@test "a live run holds the lock: 10" {
    mkdir -p "${WORK}/.lock"
    echo "$(hostname -s) $$" >"${WORK}/.lock/owner"
    run "${ROOT}/nrt_monitor.sh" --climate hist --through 20260701
    [ "${status}" -eq 10 ]
    grep -q '"event":"already_running"' "${WORK}/logs/events.jsonl"
    [ -d "${WORK}/.lock" ]
}

@test "a dead run's lock on this host is taken over" {
    mkdir -p "${WORK}/.lock"
    echo "$(hostname -s) 999999" >"${WORK}/.lock/owner"
    run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 10 ]
    grep -q '"event":"stale_lock"' "${WORK}/logs/events.jsonl"
    [ ! -d "${WORK}/.lock" ]
}

@test "all three climates through a day: the analysis starts, and needs the reference: 3" {
    for c in hist cont; do
        run "${ROOT}/nrt_monitor.sh" --climate "${c}" --through 20260701
        [ "${status}" -eq 0 ]
        [[ ${output} == *"analysis: nothing new"* ]]
    done
    run "${ROOT}/nrt_monitor.sh" --climate p2k --through 20260701
    [ "${status}" -eq 3 ]
    [[ ${output} == *"no reference"* ]]
    mkdir -p "${WORK}/reference" && touch "${WORK}/reference/thresholds_1deg.nc"
    echo NRT_ERA5_SOURCE=mars >>"${ROOT}/nrt_monitor.conf"
    run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 3 ]
    [[ ${output} == *"ERA5 source 'mars' is not supported"* ]]
}

@test "ERA5 from the CDS: the cache and --no-keep reach the era5 stage; no credential, no download: 4" {
    for c in hist cont p2k; do
        "${ROOT}/nrt_monitor.sh" --climate "${c}" --through 20260701 || true
    done
    mkdir -p "${WORK}/reference" && touch "${WORK}/reference/thresholds_1deg.nc"
    printf 'NRT_ERA5_SOURCE=cds\nNRT_ERA5_DIR=%s\nNRT_ERA5_KEEP=0\n' "${BATS_TEST_TMPDIR}/cache" >>"${ROOT}/nrt_monitor.conf"
    HOME=${BATS_TEST_TMPDIR} CDSAPI_URL="" CDSAPI_KEY="" run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 4 ]
    [[ ${output} == *"era5: 20260701..20260701 --source cds --pool ${BATS_TEST_TMPDIR}/cache --no-keep"* ]]
    grep -q '"event":"era5_failed"' "${WORK}/logs/events.jsonl"
}

@test "the analysis gets the experiments' members and every day since the last one analyzed" {
    for c in hist cont p2k; do
        "${ROOT}/nrt_monitor.sh" --climate "${c}" --through 20260701 || true
    done
    mkdir -p "${WORK}/reference" "${BATS_TEST_TMPDIR}/env/bin" && touch "${WORK}/reference/thresholds_1deg.nc"
    # The era5 and run stages only record their arguments; everything else is the real python.
    cat >"${BATS_TEST_TMPDIR}/env/bin/python" <<SH
#!/usr/bin/env bash
case " \$* " in
*" storyline_monitor "*" era5 "* | *" storyline_monitor "*" run "*)
    echo "\$*" >>"${BATS_TEST_TMPDIR}/calls"
    echo '{"event": "monitor_run"}' ;;
*) exec "${MOCK_ENV}/bin/python" "\$@" ;;
esac
SH
    chmod +x "${BATS_TEST_TMPDIR}/env/bin/python"
    MOCK_ENV=${BATS_TEST_TMPDIR}/env run "${ROOT}/nrt_monitor.sh"
    [ "${status}" -eq 0 ]
    grep -q -- "run --through 20260701 --since 20260701 --record-start 20260701 --members 1 2$" "${BATS_TEST_TMPDIR}/calls"
    [ "$(cat "${WORK}/products/1deg/analyzed_through")" = 20260701 ]
}
