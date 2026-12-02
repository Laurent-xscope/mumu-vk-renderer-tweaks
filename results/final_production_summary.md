# Post-Deployment Production Verification Summary

This file records the exact observed validation telemetry after installing the production `launchctl` profile + LaunchAgent + `gpuFastMathEnable: true` across the host system (Apple Silicon M1, macOS, MuMuPlayer Pro `1.10.3`, Android `12` VM `1`).

## Active Environment Profile

- `MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS=0`
- `MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION=1`
- `MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS=1`
- `MVK_CONFIG_FAST_MATH_ENABLED=1`
- `ANGLE_FEATURE_OVERRIDES_ENABLED=explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferSubmitAtFBOBoundary:preferCPUForBufferSubData:allowGenerateMipmapWithCompute:preferAggregateBarrierCalls`
- `vm.json`: `"gpuFastMathEnable": true`

## WebGL2 + HWUI End-to-End Verification Run

- `t1_mediump_alu_ms`: `21.1` ms median (3 runs: `[21.1, 25.2, 17.7]`)
- `t2_compile_ms`: `1593.3` ms
- `t2_firstdraw_ms`: `204.6` ms
- `t2_shader_total_ms`: `1797.9` ms
- `t3_drawcall_ubo_fbo_ms`: `242.0` ms median (3 runs: `[248.5, 242.0, 239.4]`)
- `t4_buffer_subdata_ms`: `43.3` ms median (3 runs: `[114.6, 43.3, 22.8]`)
- `t5_mipmap_ms`: `35.7` ms median (3 runs: `[40.5, 35.7, 32.3]`)
- `t6_alloc_churn_ms`: `64.9` ms median (3 runs: `[69.0, 64.3, 64.9]`)
- `ui_hwui`: `total_frames=218`, `janky_count=0`, `janky_pct=0.0%`, `p50_ms=8.0`, `p90_ms=19.0`, `p95_ms=19.0`, `p99_ms=20.0`

## `console.log` Audit

- `[mvk-trace]` count: `0`
- `[mvk-error]` count: `0`
- `[mvk-warn]` count: `0`
- `EGL error` count: `0`
- Vulkan initialization confirmed:
  - `Created VkDevice to run on GPU Apple M1 with the following 20 Vulkan extensions enabled:`
  - `setup main canvas completed code=0`
  - `finalize API done`
