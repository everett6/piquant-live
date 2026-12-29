#!/usr/bin/env bash
# Opt-in, fail-closed GCP ML burst runner for PiQuant.
#
# Runs an ML/research command on a GCP burst VM ONLY when:
#   1. scripts/gcp_credit_guard.py can-burst --hours <H> exits 0
#   2. GCP_BURST_VM (user@host) is configured and passes strict validation
# Otherwise automatically falls back to running locally (unless --gcp-only).
#
# Usage:
#   scripts/run_ml_burst.sh [--hours H] [--label NAME] [--gcp-only] [--dry-run] -- <cmd...>

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUARD_PY="${SCRIPT_DIR}/gcp_credit_guard.py"

CONFIG_PATH="${GCP_BUDGET_CONFIG:-${HOME}/.config/piquant/gcp_budget.env}"
LOG_PATH="${GCP_BURST_LOG:-${HOME}/.config/piquant/gcp_burst_log.jsonl}"

HOURS="1.0"
LABEL="ml_burst"
GCP_ONLY=0
DRY_RUN=0

usage() {
    cat <<'EOF'
Usage: scripts/run_ml_burst.sh [OPTIONS] -- <cmd...>

Options:
  --hours <H>      Estimated burst duration in hours (default: 1.0)
  --label <name>   Label for gcp_credit_guard.py log-burst (default: ml_burst)
  --gcp-only       Fail (exit 1) instead of falling back locally
  --dry-run        Print chosen target (GCP vs LOCAL) and command without running
  -h, --help       Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --hours)
            [[ $# -ge 2 ]] || { echo "error: --hours requires a value" >&2; exit 2; }
            HOURS="$2"
            shift 2
            ;;
        --label)
            [[ $# -ge 2 ]] || { echo "error: --label requires a value" >&2; exit 2; }
            LABEL="$2"
            shift 2
            ;;
        --gcp-only)
            GCP_ONLY=1
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            break
            ;;
        *)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ $# -eq 0 ]]; then
    echo "error: missing command after --" >&2
    usage >&2
    exit 2
fi

CMD=("$@")

# Safely parse allowlisted keys from CONFIG_PATH (never source or eval).
CFG_BURST_VM=""
CFG_BURST_RATE=""
CFG_COST_PER_HR=""
if [[ -f "${CONFIG_PATH}" ]]; then
    while IFS= read -r raw || [[ -n "${raw}" ]]; do
        # Strip leading/trailing whitespace
        line="${raw#"${raw%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        [[ -z "${line}" || "${line}" == \#* || "${line}" != *=* ]] && continue
        key="${line%%=*}"
        val="${line#*=}"
        # Strip optional leading "export "
        key="${key#export }"
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        val="${val#"${val%%[![:space:]]*}"}"
        val="${val%"${val##*[![:space:]]}"}"
        # Strip matching surrounding quotes
        if [[ "${val}" == \"*\" && "${val}" != \" ]]; then
            val="${val#\"}"
            val="${val%\"}"
        elif [[ "${val}" == \'*\' && "${val}" != \' ]]; then
            val="${val#\'}"
            val="${val%\'}"
        fi
        case "${key}" in
            GCP_BURST_VM) CFG_BURST_VM="${val}" ;;
            GCP_BURST_RATE) CFG_BURST_RATE="${val}" ;;
            GCP_BURST_COST_PER_HR_USD) CFG_COST_PER_HR="${val}" ;;
        esac
    done < "${CONFIG_PATH}"
fi

# Environment variables take precedence over config file values.
BURST_VM="${GCP_BURST_VM:-${CFG_BURST_VM}}"
BURST_RATE="${GCP_BURST_RATE:-${CFG_BURST_RATE:-${GCP_BURST_COST_PER_HR_USD:-${CFG_COST_PER_HR:-0.27}}}}"

# Check GCP credit guard (fail-closed).
GUARD_OUT=""
CAN_BURST=0
if [[ -f "${GUARD_PY}" ]]; then
    if GUARD_OUT="$(python3 "${GUARD_PY}" --config "${CONFIG_PATH}" --log "${LOG_PATH}" can-burst --hours "${HOURS}" 2>&1)"; then
        CAN_BURST=1
    fi
else
    GUARD_OUT="guard script not found at ${GUARD_PY}"
fi

# Decide target.
TARGET="LOCAL"
FALLBACK_REASON=""
if [[ "${CAN_BURST}" -ne 1 ]]; then
    FALLBACK_REASON="${GUARD_OUT}"
elif [[ -z "${BURST_VM}" ]]; then
    FALLBACK_REASON="GCP_BURST_VM is not configured"
else
    # Strictly validate GCP_BURST_VM before ever using it with ssh.
    if [[ ! "${BURST_VM}" =~ ^[A-Za-z0-9._@-]+$ || "${BURST_VM}" == -* ]]; then
        echo "error: invalid GCP_BURST_VM '${BURST_VM}' (must match ^[A-Za-z0-9._@-]+$ and not start with '-')" >&2
        exit 1
    fi
    TARGET="GCP"
fi

if [[ "${TARGET}" == "LOCAL" && "${GCP_ONLY}" -eq 1 ]]; then
    echo "run_ml_burst: refusing local fallback (--gcp-only): ${FALLBACK_REASON}" >&2
    exit 1
fi

# Format command safely for display / SSH.
CMD_STR=""
for arg in "${CMD[@]}"; do
    printf -v q '%q' "${arg}"
    CMD_STR+="${CMD_STR:+ }${q}"
done

if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "TARGET=${TARGET}"
    if [[ "${TARGET}" == "GCP" ]]; then
        echo "VM=${BURST_VM}"
        echo "HOURS=${HOURS}"
        echo "RATE=${BURST_RATE}"
        echo "LABEL=${LABEL}"
    else
        echo "REASON=${FALLBACK_REASON}"
    fi
    echo "COMMAND=${CMD_STR}"
    exit 0
fi

if [[ "${TARGET}" == "LOCAL" ]]; then
    echo "run_ml_burst: running LOCAL (${FALLBACK_REASON})" >&2
    exec "${CMD[@]}"
fi

# GCP execution with guaranteed wall-clock spend logging via EXIT trap.
START_TS="$(date +%s)"
log_spend() {
    local rc=$?
    local end_ts elapsed_s elapsed_hrs
    end_ts="$(date +%s)"
    elapsed_s=$(( end_ts - START_TS ))
    if (( elapsed_s < 1 )); then
        elapsed_s=1
    fi
    elapsed_hrs="$(python3 -c 'import sys; s=int(sys.argv[1]); print(f"{s/3600:.6f}")' "${elapsed_s}")"
    python3 "${GUARD_PY}" --config "${CONFIG_PATH}" --log "${LOG_PATH}" \
        log-burst --hours "${elapsed_hrs}" --rate "${BURST_RATE}" --label "${LABEL}" >/dev/null || \
        echo "run_ml_burst: WARNING failed to log burst spend (${elapsed_hrs}h @ ${BURST_RATE}/hr)" >&2
    exit "${rc}"
}
trap log_spend EXIT

echo "run_ml_burst: running GCP on ${BURST_VM} (est ${HOURS}h @ \$${BURST_RATE}/hr, label=${LABEL})" >&2
ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -- "${BURST_VM}" "${CMD_STR}"
