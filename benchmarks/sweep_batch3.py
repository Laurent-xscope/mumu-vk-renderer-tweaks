#!/usr/bin/env python3
"""
Batch 3 A/B sweep: combined winners + FBO submit trade-off + 128 cmd buffers.
"""
import argparse
import json
import os
import sys

BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(BENCH_DIR)
sys.path.insert(0, BENCH_DIR)
import sweep_profiles as sp

DEFAULT_OUT = os.path.join(REPO_ROOT, "results", "batch3_results.json")

MVK_CORE = {
    "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
    "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
    "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
    "MVK_CONFIG_FAST_MATH_ENABLED": "1",
}

ANGLE_WINNERS = (
    "explicitlyCastMediumpFloatTo16Bit:"
    "warmUpPipelineCacheAtLink:"
    "asyncCommandQueue:"
    "preferCPUForBufferSubData:"
    "allowGenerateMipmapWithCompute:"
    "preferAggregateBarrierCalls"
)

BATCH3 = [
    {
        "name": "B3_1_combined_nofbo_64cmd",
        "env": {
            **MVK_CORE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": ANGLE_WINNERS,
        },
        "vm_fastmath": True,
    },
    {
        "name": "B3_2_combined_with_fbo_64cmd",
        "env": {
            **MVK_CORE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": ANGLE_WINNERS + ":preferSubmitAtFBOBoundary",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B3_3_combined_nofbo_128cmd",
        "env": {
            **MVK_CORE,
            "MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE": "128",
            "ANGLE_FEATURE_OVERRIDES_ENABLED": ANGLE_WINNERS,
        },
        "vm_fastmath": True,
    },
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm", default="1", help="Target MuMu VM index (default: 1)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    results = []
    for p in BATCH3:
        results.append(sp.run_profile(p, vm_index=args.vm))
        with open(args.out, "w") as f:
            json.dump(results, f, indent=2)
    sp.stop_vm(args.vm)


if __name__ == "__main__":
    main()
