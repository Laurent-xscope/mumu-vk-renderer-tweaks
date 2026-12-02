#!/usr/bin/env python3
"""
Summarizes saved benchmark JSON files in ../results/ into a comparison table.
"""
import glob
import json
import os

RESULTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results")


def main():
    rows = []
    for path in sorted(glob.glob(os.path.join(RESULTS_DIR, "batch*_results.json"))):
        with open(path, "r", encoding="utf-8") as f:
            rows.extend(json.load(f))
    if not rows:
        print("No batch*_results.json files found.")
        return

    base = rows[0]["webgl"]["metrics"]
    header = (
        f"{'Profile':<30} | {'T1_alu':>7} | {'T2_cmp':>7} | {'T2_drw':>7} | "
        f"{'T3_ubo':>7} | {'T4_sub':>7} | {'T5_mip':>7} | {'T6_mem':>7} | "
        f"{'UI p50/95/99':>12} | Err"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        m = r["webgl"]["metrics"]
        hw = r.get("ui_hwui", {})
        errs = len(r.get("console_errors", [])) + (0 if r["webgl"].get("glError") == 0 else 1)
        ui_str = f"{hw.get('p50_ms',0):.0f}/{hw.get('p95_ms',0):.0f}/{hw.get('p99_ms',0):.0f}"
        print(
            f"{r['tag']:<30} | "
            f"{m['t1_mediump_alu_ms']:7.1f} | "
            f"{m['t2_compile_ms']:7.1f} | "
            f"{m['t2_firstdraw_ms']:7.1f} | "
            f"{m['t3_drawcall_ubo_fbo_ms']:7.1f} | "
            f"{m['t4_buffer_subdata_ms']:7.1f} | "
            f"{m['t5_mipmap_ms']:7.1f} | "
            f"{m['t6_alloc_churn_ms']:7.1f} | "
            f"{ui_str:>12} | {errs}"
        )
    best = next((r for r in rows if r["tag"] == "B3_2_combined_with_fbo_64cmd"), None)
    if best:
        bm = best["webgl"]["metrics"]
        print("\nSpeedups (B3_2_combined_with_fbo_64cmd vs P0_stock):")
        for k, label in [
            ("t1_mediump_alu_ms", "T1 mediump ALU"),
            ("t2_firstdraw_ms", "T2 first-draw hitch"),
            ("t3_drawcall_ubo_fbo_ms", "T3 draw/UBO/FBO"),
            ("t4_buffer_subdata_ms", "T4 bufferSubData"),
            ("t5_mipmap_ms", "T5 compute mipmap"),
            ("t6_alloc_churn_ms", "T6 alloc churn"),
        ]:
            ratio = base[k] / bm[k]
            print(f"  - {label:<22}: {base[k]:6.1f} ms -> {bm[k]:6.1f} ms ({ratio:.2f}x)")


if __name__ == "__main__":
    main()
