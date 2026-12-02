#!/usr/bin/env python3
"""
Automated Batch 1 A/B sweep runner for MuMuPlayer Pro renderer optimization.
Tests stock baseline against core MoltenVK toggles, argument buffers, MTLHeap, and fast-math.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(BENCH_DIR)
APP_BUNDLE = os.environ.get("MUMU_APP_BUNDLE", "/Applications/MuMuPlayer Pro.app")
MUMU_CLI = os.path.join(APP_BUNDLE, "Contents/MacOS/mumu-cli")
ADB = os.path.join(APP_BUNDLE, "Contents/MacOS/MuMu Android Device.app/Contents/MacOS/tools/adb")
TUNE_SH = os.path.join(REPO_ROOT, "scripts", "tune_mumu_renderer.sh")
BENCH_PY = os.path.join(BENCH_DIR, "bench_renderer.py")
DEFAULT_ADB_SERIAL = os.environ.get("MUMU_ADB_SERIAL", "127.0.0.1:26656")

ALL_KEYS = [
    "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS",
    "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION",
    "MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS",
    "MVK_CONFIG_USE_MTLHEAP",
    "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS",
    "MVK_CONFIG_FAST_MATH_ENABLED",
    "MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE",
    "MVK_CONFIG_TRACE_VULKAN_CALLS",
    "MVK_CONFIG_LOG_LEVEL",
    "MVK_CONFIG_PERFORMANCE_TRACKING",
    "MVK_CONFIG_PERFORMANCE_LOGGING_FRAME_COUNT",
    "MVK_CONFIG_PERFORMANCE_LOGGING_INLINE",
    "ANGLE_FEATURE_OVERRIDES_ENABLED",
    "ANGLE_FEATURE_OVERRIDES_DISABLED",
]

BATCH1 = [
    {
        "name": "P0_stock",
        "env": {},
        "vm_fastmath": False,
        "reuse_running": True,
    },
    {
        "name": "P1_mvk_core_prefill1",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
        },
        "vm_fastmath": False,
    },
    {
        "name": "P2_mvk_core_prefill2",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "2",
        },
        "vm_fastmath": False,
    },
    {
        "name": "P3_mvk_argbuf1",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
            "MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS": "1",
        },
        "vm_fastmath": False,
    },
    {
        "name": "P4_mvk_mtlheap1",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
            "MVK_CONFIG_USE_MTLHEAP": "1",
        },
        "vm_fastmath": False,
    },
    {
        "name": "P5_mvk_fastmath_true",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
            "MVK_CONFIG_FAST_MATH_ENABLED": "1",
            "MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE": "128",
        },
        "vm_fastmath": True,
    },
]


def run(cmd, check=True):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def stop_vm(vm_index="1"):
    run([MUMU_CLI, "close", str(vm_index)], check=False)
    for _ in range(30):
        r = run(["pgrep", "-x", "MuMu Android Device"], check=False)
        if r.returncode != 0:
            return
        time.sleep(0.5)
    raise RuntimeError(f"VM {vm_index} did not stop cleanly")


def set_launchctl_env(env_dict):
    for k in ALL_KEYS:
        run(["/bin/launchctl", "unsetenv", k], check=False)
    for k, v in env_dict.items():
        run(["/bin/launchctl", "setenv", k, str(v)])


def start_vm(vm_index="1"):
    for _ in range(30):
        if run([MUMU_CLI, "port"], check=False).returncode == 0:
            break
        time.sleep(0.5)
    time.sleep(1.5)
    last_err = ""
    for attempt in range(1, 8):
        r = run([MUMU_CLI, "open", str(vm_index)], check=False)
        if r.returncode == 0:
            break
        last_err = f"rc={r.returncode} stdout={r.stdout.strip()} stderr={r.stderr.strip()}"
        info = run([MUMU_CLI, "info", str(vm_index)], check=False).stdout
        if '"running"' in info or '"starting"' in info:
            break
        print(f"  [retry open {vm_index} attempt {attempt}] {last_err}", flush=True)
        time.sleep(1.5)
    else:
        raise RuntimeError(f"VM {vm_index} open failed: {last_err}")

    for _ in range(60):
        info_r = run([MUMU_CLI, "info", str(vm_index)], check=False)
        serial = DEFAULT_ADB_SERIAL
        try:
            p = json.loads(info_r.stdout).get("return", {}).get("adb_port")
            if p:
                serial = f"127.0.0.1:{p}"
        except Exception:
            pass
        run([ADB, "connect", serial], check=False)
        r = run([ADB, "-s", serial, "shell", "getprop", "sys.boot_completed"], check=False)
        if r.stdout.strip() == "1":
            time.sleep(2.5)
            return
        time.sleep(1.0)
    raise RuntimeError(f"VM {vm_index} boot timeout")


def run_profile(prof, vm_index="1"):
    name = prof["name"]
    print(f"\n>>> Running profile: {name}", flush=True)
    if not prof.get("reuse_running"):
        stop_vm(vm_index)
        set_launchctl_env(prof["env"])
        if "vm_fastmath" in prof and prof["vm_fastmath"] is not None:
            val = "true" if prof["vm_fastmath"] else "false"
            run([MUMU_CLI, "config", str(vm_index), "--setting", f'{{"gpuFastMathEnable":{val}}}'])
        run([TUNE_SH, "restart-app"])
        start_vm(vm_index)

    r = run([sys.executable, BENCH_PY, "--vm", str(vm_index), "--tag", name, "--timeout", "90"], check=False)
    if r.returncode != 0:
        print(f"!!! FAILED {name}: rc={r.returncode}\n{r.stdout}\n{r.stderr}", flush=True)
        return {"tag": name, "error": r.stderr or r.stdout}
    m = re.search(r"=== BENCH_JSON_START ===\s*(\{.*?\})\s*=== BENCH_JSON_END ===", r.stdout, re.S)
    if not m:
        print(f"!!! NO JSON for {name}:\n{r.stdout}", flush=True)
        return {"tag": name, "error": "no json"}
    data = json.loads(m.group(1))
    met = data.get("webgl", {}).get("metrics", {})
    hw = data.get("ui_hwui", {})
    errs = data.get("console_errors", [])
    print(
        f"  [OK {name}] T1={met.get('t1_mediump_alu_ms',0):.1f} "
        f"T2c={met.get('t2_compile_ms',0):.1f} T2d={met.get('t2_firstdraw_ms',0):.1f} "
        f"T3={met.get('t3_drawcall_ubo_fbo_ms',0):.1f} T4={met.get('t4_buffer_subdata_ms',0):.1f} "
        f"T5={met.get('t5_mipmap_ms',0):.1f} T6={met.get('t6_alloc_churn_ms',0):.1f} "
        f"| UI p50/p95={hw.get('p50_ms')}/{hw.get('p95_ms')} | errs={len(errs)}",
        flush=True,
    )
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm", default="1", help="Target MuMu VM index (default: 1)")
    ap.add_argument("--out", default=os.path.join(REPO_ROOT, "results", "batch1_results.json"))
    args = ap.parse_args()
    results = []
    for p in BATCH1:
        results.append(run_profile(p, vm_index=args.vm))
        with open(args.out, "w") as f:
            json.dump(results, f, indent=2)
    stop_vm(args.vm)


if __name__ == "__main__":
    main()
