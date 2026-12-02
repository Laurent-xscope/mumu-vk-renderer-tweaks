#!/usr/bin/env bash
set -euo pipefail

# Manages empirically verified MoltenVK (MVK_CONFIG_*) and ANGLE environment tweaks
# for MuMuPlayer Pro on Apple Silicon macOS without modifying signed app binaries.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"
SCRIPT_PATH="${SCRIPT_DIR}/${SCRIPT_NAME}"

APP_BUNDLE="${MUMU_APP_BUNDLE:-/Applications/MuMuPlayer Pro.app}"
APP_NAME="${MUMU_APP_NAME:-MuMuPlayer Pro}"
MUMU_CLI="${APP_BUNDLE}/Contents/MacOS/mumu-cli"
DEVICE_PROC="${MUMU_DEVICE_PROC:-MuMu Android Device}"
VMS_DIR="${MUMU_VMS_DIR:-${HOME}/Library/Application Support/com.netease.mumu.nemux-global/vms}"
PLIST_LABEL="${MUMU_TUNE_PLIST_LABEL:-com.mumu.renderer-tune}"
LAUNCH_AGENTS_DIR="${HOME}/Library/LaunchAgents"
PLIST_PATH="${LAUNCH_AGENTS_DIR}/${PLIST_LABEL}.plist"
GUI_DOMAIN="gui/$(/usr/bin/id -u)"

# Empirically optimal profile (verified across 3 A/B batches on Apple Silicon M1):
# - MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS=1 and MVK_CONFIG_USE_MTLHEAP=1 intentionally
#   omitted (benchmarked slower than default 0 on ANGLE + Apple Silicon Unified Memory).
# - MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE left at default 64 (128 regressed ALU).
PROD_PAIRS=(
  "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS=0"
  "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION=1"
  "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS=1"
  "MVK_CONFIG_FAST_MATH_ENABLED=1"
  "ANGLE_FEATURE_OVERRIDES_ENABLED=explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferSubmitAtFBOBoundary:preferCPUForBufferSubData:allowGenerateMipmapWithCompute:preferAggregateBarrierCalls"
)

# Deprecated / A/B-rejected / debug vars to keep clean in production
STALE_AND_DEBUG_KEYS=(
  "MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS"
  "MVK_CONFIG_USE_MTLHEAP"
  "MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE"
  "ANGLE_FEATURE_OVERRIDES_DISABLED"
  "MVK_CONFIG_TRACE_VULKAN_CALLS"
  "MVK_CONFIG_LOG_LEVEL"
  "MVK_CONFIG_PERFORMANCE_TRACKING"
  "MVK_CONFIG_PERFORMANCE_LOGGING_FRAME_COUNT"
  "MVK_CONFIG_PERFORMANCE_LOGGING_INLINE"
)

unset_stale_and_debug_vars() {
  local key
  for key in "${STALE_AND_DEBUG_KEYS[@]}"; do
    /bin/launchctl unsetenv "${key}"
  done
}

is_proc_running() {
  local proc_name="$1"
  /usr/bin/pgrep -x "${proc_name}" >/dev/null 2>&1
}

ensure_vm_fastmath() {
  # sub_7B8A00 inside ANGLE DisplayVkMac overwrites MVKConfiguration+0x48 (fastMathEnabled)
  # using (opt_flag & 8) from vm.json's gpuFastMathEnable. Ensure all VMs enable it.
  [[ -d "${VMS_DIR}" ]] || return 0
  /usr/bin/python3 - "${VMS_DIR}" "${MUMU_CLI}" << 'PYEOF'
import glob, json, os, subprocess, sys

vms_dir, mumu_cli = sys.argv[1], sys.argv[2]
for vm_json in sorted(glob.glob(os.path.join(vms_dir, "*", "setting", "vm.json"))):
    idx = os.path.basename(os.path.dirname(os.path.dirname(vm_json)))
    if not idx.isdigit():
        continue
    try:
        with open(vm_json, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        continue
    if cfg.get("gpuFastMathEnable") is True:
        continue
    if os.path.exists(mumu_cli):
        r = subprocess.run(
            [mumu_cli, "config", idx, "--setting", '{"gpuFastMathEnable":true}'],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0 and '"errcode" : 0' in r.stdout:
            print(f"Enabled gpuFastMathEnable=true on VM {idx} via mumu-cli.")
            continue
    cfg["gpuFastMathEnable"] = True
    with open(vm_json, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    print(f"Enabled gpuFastMathEnable=true on VM {idx} in {vm_json}.")
PYEOF
}

cmd_enable() {
  local pair key val
  for pair in "${PROD_PAIRS[@]}"; do
    key="${pair%%=*}"
    val="${pair#*=}"
    /bin/launchctl setenv "${key}" "${val}"
  done
  unset_stale_and_debug_vars
  ensure_vm_fastmath
  echo "Enabled optimal renderer profile (${#PROD_PAIRS[@]} env vars) and cleared stale/debug vars."
  if is_proc_running "${APP_NAME}"; then
    echo "NOTE: ${APP_NAME} is currently running; run '$0 restart-app' so the app reloads the updated environment."
  fi
}

cmd_disable() {
  local pair key
  for pair in "${PROD_PAIRS[@]}"; do
    key="${pair%%=*}"
    /bin/launchctl unsetenv "${key}"
  done
  unset_stale_and_debug_vars
  echo "Cleared all renderer tuning and debug env vars from launchctl."
  if [[ -f "${PLIST_PATH}" ]]; then
    echo "NOTE: Autostart plist still exists at ${PLIST_PATH}; run '$0 uninstall-autostart' to disable persistence across logins."
  fi
  if is_proc_running "${APP_NAME}"; then
    echo "NOTE: ${APP_NAME} is currently running; run '$0 restart-app' to drop cached env vars from the running app."
  fi
}

cmd_install_autostart() {
  /bin/mkdir -p "${LAUNCH_AGENTS_DIR}"
  /bin/cat >"${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${PLIST_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${SCRIPT_PATH}</string>
    <string>enable</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
EOF
  /usr/bin/plutil -lint "${PLIST_PATH}" >/dev/null
  /bin/launchctl bootout "${GUI_DOMAIN}/${PLIST_LABEL}" >/dev/null 2>&1 || true
  /bin/launchctl bootstrap "${GUI_DOMAIN}" "${PLIST_PATH}"
  echo "Installed and loaded LaunchAgent: ${PLIST_PATH}"
}

cmd_uninstall_autostart() {
  /bin/launchctl bootout "${GUI_DOMAIN}/${PLIST_LABEL}" >/dev/null 2>&1 || true
  if [[ -f "${PLIST_PATH}" ]]; then
    /bin/rm -f "${PLIST_PATH}"
    echo "Unloaded and removed LaunchAgent: ${PLIST_PATH}"
  else
    echo "LaunchAgent not present at ${PLIST_PATH} (bootout attempted if loaded)."
  fi
}

cmd_restart_app() {
  local force=0
  if [[ "${1:-}" == "--force" ]]; then
    force=1
  fi

  if is_proc_running "${DEVICE_PROC}" && [[ "${force}" -ne 1 ]]; then
    echo "ERROR: ${DEVICE_PROC} is running. Stop all VMs cleanly first, or pass --force." >&2
    exit 1
  fi

  if is_proc_running "${APP_NAME}"; then
    /usr/bin/osascript -e "tell application \"${APP_NAME}\" to quit" >/dev/null 2>&1 || true
    local tries=0
    while is_proc_running "${APP_NAME}" && [[ "${tries}" -lt 20 ]]; do
      /bin/sleep 0.5
      tries=$((tries + 1))
    done
    if is_proc_running "${APP_NAME}"; then
      if [[ "${force}" -eq 1 ]]; then
        /usr/bin/pkill -TERM -x "${APP_NAME}" >/dev/null 2>&1 || true
        /bin/sleep 1
      else
        echo "ERROR: ${APP_NAME} did not exit cleanly within 10s." >&2
        exit 1
      fi
    fi
  fi

  /bin/sleep 1
  /usr/bin/open -a "${APP_BUNDLE}"
  local wait_tries=0
  while ! is_proc_running "${APP_NAME}" && [[ "${wait_tries}" -lt 20 ]]; do
    /bin/sleep 0.5
    wait_tries=$((wait_tries + 1))
  done

  if ! is_proc_running "${APP_NAME}"; then
    echo "ERROR: Failed to relaunch ${APP_BUNDLE}." >&2
    exit 1
  fi

  local srv_tries=0
  while [[ "${srv_tries}" -lt 40 ]]; do
    local info_out=""
    info_out="$("${MUMU_CLI}" info 0 2>/dev/null || true)"
    if [[ "${info_out}" == *'"errcode" : 0'* ]]; then
      break
    fi
    /bin/sleep 0.5
    srv_tries=$((srv_tries + 1))
  done
  /bin/sleep 0.5
  echo "Restarted ${APP_BUNDLE} cleanly."
}

cmd_status() {
  local pair key val
  echo "=== Active Production Renderer Vars (launchctl getenv) ==="
  for pair in "${PROD_PAIRS[@]}"; do
    key="${pair%%=*}"
    val="$(/bin/launchctl getenv "${key}" 2>/dev/null || true)"
    printf "  %-48s = %s\n" "${key}" "${val:-<unset>}"
  done

  echo ""
  echo "=== Stale / Debug Vars (should be <unset>) ==="
  for key in "${STALE_AND_DEBUG_KEYS[@]}"; do
    val="$(/bin/launchctl getenv "${key}" 2>/dev/null || true)"
    printf "  %-48s = %s\n" "${key}" "${val:-<unset>}"
  done

  echo ""
  echo "=== VM gpuFastMathEnable (required for sub_7B8A00 fastMathEnabled=1) ==="
  if [[ -d "${VMS_DIR}" ]]; then
    for vm_json in "${VMS_DIR}"/*/setting/vm.json; do
      [[ -f "${vm_json}" ]] || continue
      local idx fast
      idx="$(basename "$(dirname "$(dirname "${vm_json}")")")"
      fast="$(/usr/bin/python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("gpuFastMathEnable"))' "${vm_json}" 2>/dev/null || echo "?")"
      printf "  VM %-3s gpuFastMathEnable                         = %s\n" "${idx}" "${fast}"
    done
  else
    echo "  VMs directory not found: ${VMS_DIR}"
  fi

  echo ""
  echo "=== Persistence & Processes ==="
  if [[ -f "${PLIST_PATH}" ]]; then
    echo "  LaunchAgent plist : present (${PLIST_PATH})"
  else
    echo "  LaunchAgent plist : not installed"
  fi
  if /bin/launchctl print "${GUI_DOMAIN}/${PLIST_LABEL}" >/dev/null 2>&1; then
    echo "  LaunchAgent state : loaded (${PLIST_LABEL})"
  else
    echo "  LaunchAgent state : not loaded"
  fi
  if is_proc_running "${APP_NAME}"; then
    echo "  ${APP_NAME}    : running (pid $(/usr/bin/pgrep -x "${APP_NAME}" | tr '\n' ' ' | sed 's/ $//'))"
  else
    echo "  ${APP_NAME}    : stopped"
  fi
  if is_proc_running "${DEVICE_PROC}"; then
    echo "  ${DEVICE_PROC} : running (pid $(/usr/bin/pgrep -x "${DEVICE_PROC}" | tr '\n' ' ' | sed 's/ $//'))"
  else
    echo "  ${DEVICE_PROC} : stopped"
  fi
}

usage() {
  cat <<EOF
Usage: ${SCRIPT_NAME} <command>

Commands:
  enable               Set optimal MoltenVK/ANGLE env vars, clear debug vars, enable gpuFastMathEnable
  disable              Unset all renderer tuning and debug env vars
  install-autostart    Install & load LaunchAgent (${PLIST_LABEL}) to persist on login
  uninstall-autostart  Unload & delete LaunchAgent (${PLIST_LABEL})
  restart-app [--force] Quit and reopen MuMuPlayer Pro so it picks up current launchctl env
  status               Show active launchctl env vars, gpuFastMathEnable, LaunchAgent, and processes
EOF
}

case "${1:-}" in
  enable)
    cmd_enable
    ;;
  disable)
    cmd_disable
    ;;
  install-autostart)
    cmd_install_autostart
    ;;
  uninstall-autostart)
    cmd_uninstall_autostart
    ;;
  restart-app)
    cmd_restart_app "${2:-}"
    ;;
  status)
    cmd_status
    ;;
  *)
    usage
    exit 1
    ;;
esac
