#!/usr/bin/env bash
# Run a program with the project's own GNU Radio. Nothing outside gnuradio/.env is touched.
H="$(cd "$(dirname "$0")" && pwd)"; G="$H/.env/gr"
export PATH="$G:$G/Library/bin:$G/Library/usr/bin:$G/Scripts:$PATH" CONDA_PREFIX="$(cygpath -w "$G")" PYTHONUTF8=1
export PYTHONPATH="$(cygpath -w "$H/blocks")" GRC_BLOCKS_PATH="$(cygpath -w "$H/blocks")" GR_CONF_CONTROLPORT_ON=False GR_CONF_LOG_LOG_LEVEL=error GR_CONF_LOG_DEBUG_LEVEL=error XDG_CONFIG_HOME="$(cygpath -w "$H/.env/config")" XDG_STATE_HOME="$(cygpath -w "$H/.env/state")" XDG_CACHE_HOME="$(cygpath -w "$H/.env/cache")"
mkdir -p "$H/.env/config/gnuradio/prefs" "$H/.env/cache/grc_gnuradio"
exec "$@"
