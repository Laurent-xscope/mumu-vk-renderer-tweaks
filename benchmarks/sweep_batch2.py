#!/usr/bin/env python3
"""
Batch 2 A/B sweep: isolates fastmath, prefill=0 vs 1, command buffers 64 vs 128,
and individual ANGLE FeaturesVk flags.
"""
import argparse
import json
import os
import sys

BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(BENCH_DIR)
sys.path.insert(0, BENCH_DIR)
import sweep_profiles as sp

DEFAULT_OUT = os.path.join(REPO_ROOT, "results", "batch2_results.json")

MVK_BASE = {
    "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
    "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
    "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "1",
    "MVK_CONFIG_FAST_MATH_ENABLED": "1",
}

BATCH2 = [
    {
        "name": "B2_1_mvk_fastmath_64cmd",
        "env": {**MVK_BASE},
        "vm_fastmath": True,
    },
    {
        "name": "B2_2_mvk_fastmath_prefill0",
        "env": {
            "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
            "MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION": "1",
            "MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS": "0",
            "MVK_CONFIG_FAST_MATH_ENABLED": "1",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_3_angle_fp16_warmup_async",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_4_angle_plus_fbo_submit",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferSubmitAtFBOBoundary",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_5_angle_plus_cpu_subdata",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferCPUForBufferSubData",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_6_angle_plus_mip_compute",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:allowGenerateMipmapWithCompute",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_7_angle_plus_agg_barrier",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferAggregateBarrierCalls",
        },
        "vm_fastmath": True,
    },
    {
        "name": "B2_8_angle_nocompress",
        "env": {
            **MVK_BASE,
            "ANGLE_FEATURE_OVERRIDES_ENABLED": "explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue",
            "ANGLE_FEATURE_OVERRIDES_DISABLED": "enablePipelineCacheDataCompression",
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
    for p in BATCH2:
        results.append(sp.run_profile(p, vm_index=args.vm))
        with open(args.out, "w") as f:
            json.dump(results, f, indent=2)
    sp.stop_vm(args.vm)


if __name__ == "__main__":
    main()
