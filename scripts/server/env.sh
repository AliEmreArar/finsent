#!/usr/bin/env bash
# scripts/server/env.sh: the environment of the always-on host's jobs. Sourced, not run:
#
#     . "$(dirname "$0")/env.sh"
#
# It exports what the pipeline needs to run on this machine without Docker:
#   - the repository's .env (keys, models, modes), read as KEY=VALUE text, not executed;
#   - the target, i.e. the serving database the jobs write to:
#       ~/.finsent-cloud.env exists  -> the cloud database (TiDB) over TLS: MYSQL_* are taken from
#                                       its FINSENT_CLOUD_DB_* lines and MYSQL_TLS=1; FINSENT_TARGET=cloud
#       otherwise                    -> the local development MySQL (127.0.0.1:3307); FINSENT_TARGET=local
#   - where the data lives (all under ~/finsent-data): the price stores, takas.db, akd.db, world.db,
#     the lake as a folder (FINSENT_LAKE_DIR), logs/, status/, locks/;
#   - the honest User-Agent for KAP.
# The cloud file holds KEY=VALUE lines (FINSENT_CLOUD_DB_HOST, _PORT, _USER, _PASSWORD, _NAME and,
# optionally, FINSENT_CLOUD_URL), written by tidb-kur.sh with mode 600. It is read as text, not
# executed: a password may hold any character. Nothing here prints a value.

FINSENT_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FINSENT_PY="$FINSENT_REPO/pipeline/.venv/bin/python"

if [ ! -x "$FINSENT_PY" ]; then
    echo "finsent: pipeline/.venv is missing ($FINSENT_PY)" >&2
    return 1 2>/dev/null || exit 1
fi
_check="${FINSENT_CLOUD_ENV_CHECK:-}"       # tidb-kur.sh: the file it has just written and is about to test (the caller's, never .env's)
if [ -f "$FINSENT_REPO/.env" ]; then
    # Read as text, like the cloud file below, never run as shell code: a value may hold $, a
    # backtick, a space or < >, and a line that is not KEY=VALUE is skipped instead of ending the
    # reading (every key after it used to be lost without a word). As docker compose reads the same
    # file: quotes around a value are taken off, and so is a comment after an unquoted one.
    while IFS= read -r _line || [ -n "$_line" ]; do
        _line="${_line%$'\r'}"
        _line="${_line#"${_line%%[![:space:]]*}"}"
        case "$_line" in ''|'#'*) continue ;; esac
        case "$_line" in 'export '*) _line="${_line#export }" ;; esac
        case "$_line" in *=*) ;; *) continue ;; esac
        _key="${_line%%=*}"
        case "$_key" in ''|[0-9]*|*[!A-Za-z0-9_]*) continue ;; esac
        _val="${_line#*=}"
        case "$_val" in
            \"*) _val="${_val#\"}"; _val="${_val%%\"*}" ;;
            \'*) _val="${_val#\'}"; _val="${_val%%\'*}" ;;
            *)   _val="${_val%%[[:space:]]#*}"; _val="${_val%"${_val##*[![:space:]]}"}" ;;
        esac
        export "$_key=$_val"
    done < "$FINSENT_REPO/.env"
    unset _line _key _val
fi
# after .env, so that it may name them too (a value in .env replaces the caller's)
FINSENT_DATA="${FINSENT_DATA_DIR:-$HOME/finsent-data}"
FINSENT_CLOUD_ENV="${FINSENT_CLOUD_ENV:-$HOME/.finsent-cloud.env}"
if [ -n "$_check" ]; then FINSENT_CLOUD_ENV="$_check"; fi
unset _check FINSENT_CLOUD_ENV_CHECK

# the compose stack's object store and database names mean nothing outside Docker
unset AWS_ENDPOINT_URL MYSQL_HOST MYSQL_PORT MYSQL_TLS MYSQL_SSL_CA MYSQL_TIME_ZONE
unset FINSENT_CLOUD_DB_HOST FINSENT_CLOUD_DB_PORT FINSENT_CLOUD_DB_USER FINSENT_CLOUD_DB_PASSWORD FINSENT_CLOUD_DB_NAME

if [ -f "$FINSENT_CLOUD_ENV" ]; then
    chmod 600 "$FINSENT_CLOUD_ENV" 2>/dev/null || true
    while IFS= read -r _line || [ -n "$_line" ]; do
        _line="${_line%$'\r'}"
        case "$_line" in
            FINSENT_CLOUD_DB_HOST=*|FINSENT_CLOUD_DB_PORT=*|FINSENT_CLOUD_DB_USER=*|FINSENT_CLOUD_DB_PASSWORD=*|FINSENT_CLOUD_DB_NAME=*|FINSENT_CLOUD_URL=*)
                export "${_line%%=*}=${_line#*=}" ;;
        esac
    done < "$FINSENT_CLOUD_ENV"
    unset _line
    if [ -z "${FINSENT_CLOUD_DB_HOST:-}" ] || [ -z "${FINSENT_CLOUD_DB_USER:-}" ] || [ -z "${FINSENT_CLOUD_DB_PASSWORD:-}" ]; then
        echo "finsent: $FINSENT_CLOUD_ENV is there but has no host, user or password: run scripts/server/tidb-kur.sh again" >&2
        return 1 2>/dev/null || exit 1
    fi
    export FINSENT_TARGET=cloud
    export MYSQL_HOST="$FINSENT_CLOUD_DB_HOST" MYSQL_PORT="${FINSENT_CLOUD_DB_PORT:-4000}"
    export MYSQL_USER="$FINSENT_CLOUD_DB_USER" MYSQL_PASSWORD="$FINSENT_CLOUD_DB_PASSWORD"
    export MYSQL_DATABASE="${FINSENT_CLOUD_DB_NAME:-finsent}" MYSQL_TLS=1
else
    export FINSENT_TARGET=local
    export MYSQL_HOST="${FINSENT_LOCAL_DB_HOST:-127.0.0.1}" MYSQL_PORT="${FINSENT_LOCAL_DB_PORT:-3307}"
fi

export FINSENT_DATA_DIR="$FINSENT_DATA"
export FINSENT_MARKET_SQLITE="$FINSENT_DATA/market/bist_model_ready.db"
export FINSENT_MARKET_UPDATES="$FINSENT_DATA/market/bist_updates.db"
export FINSENT_WORLD_DB="$FINSENT_DATA/market/world.db"
export FINSENT_TAKAS_DB="$FINSENT_DATA/market/takas.db"
export FINSENT_AKD_DB="$FINSENT_DATA/market/akd.db"
export FINSENT_FUNDS_DB="$FINSENT_DATA/market/funds.db"
export FINSENT_FINANCIALS_DB="$FINSENT_DATA/market/financials.db"
export FINSENT_VIOP_DB="$FINSENT_DATA/market/viop.db"
export FINSENT_LAKE_DIR="$FINSENT_DATA/lake"
export FINSENT_STATUS_DIR="$FINSENT_DATA/status"
export FINSENT_KAP_USER_AGENT="finsent/1.0 (personal research project)"
export FINSENT_KAP_MODE=live
# disclosures are scored by Grok's fast model here; "auto" would prefer another provider's key if one is in the environment
if [ -n "${XAI_API_KEY:-}" ] && [ "${FINSENT_LLM_PROVIDER:-auto}" = "auto" ]; then
    export FINSENT_LLM_PROVIDER=xai
fi
export PYTHONUNBUFFERED=1
mkdir -p "$FINSENT_DATA/market" "$FINSENT_DATA/lake" "$FINSENT_DATA/logs" "$FINSENT_DATA/status" "$FINSENT_DATA/locks"
