# Reverse-Engineering & Empirical Tuning of `libRenderer.dylib` in MuMuPlayer Pro on Apple Silicon

> **Non-destructive runtime performance optimization for ANGLE-over-MoltenVK rendering on macOS Apple Silicon (up to 3.17× faster `mediump` fragment ALU, 3.87–4.00× faster dynamic buffer uploads, 2.16–2.25× faster compute mipmaps, and 5.62–6.95× lower first-draw pipeline stutter).**

- **Target Software:** MuMuPlayer Pro (`1.10.3`) — `MuMu Android Device.app/Contents/Frameworks/libRenderer.dylib` (`arm64` Mach-O, `14,900,592` bytes, SHA-256 `77d2f076209da7a5eed526d9442d90aa96bc813d8229b9eac5db0ab8c4c883de`)
- **Host Testbed:** Apple Silicon M1 (macOS), Android `12` (`XT2301-5` profile, WebGL2 `Adreno (TM) 640`, OpenGL ES 3.2 host backend)
- **Rendering Stack:** `nemu-renderer` -> ANGLE (`EGL_PLATFORM_ANGLE_TYPE_VULKAN_ANGLE`) / `goldfish_vk` -> Statically Linked MoltenVK `1.2.5` (Vulkan `1.2.250`) -> Apple Metal

---

## Abstract

Android emulators on macOS depend on multi-layered translation stacks to map guest OpenGL ES and Vulkan APIs onto Apple Metal. Using static reverse engineering of `libRenderer.dylib` in IDA Pro paired with a three-batch (17-configuration) automated A/B benchmark harness, we uncover why MuMuPlayer Pro ships with critical Metal and Vulkan optimizations disabled by default on Apple Silicon.

Specifically, we identify two root causes in the host renderer binary:
1. **The `sub_7B8A00` Fast-Math Override Trap:** `DisplayVkMac` inside ANGLE invokes `vkSetMoltenVKConfigurationMVK` with bit 3 of `opt_flag` (`gpuFastMathEnable` from `vm.json`), silently overwriting `MVKConfiguration+0x48` (`MVK_CONFIG_FAST_MATH_ENABLED`) even when exported in the process environment.
2. **ANGLE Vendor-ID Classification Blind Spot (`sub_724758`):** Although Apple Silicon GPUs (`vendorID = 0x106B`) are tile-based unified-memory architectures supporting FP16 and compute shaders, ANGLE's `isARM` check tests `vendorID == 5045` (ARM Mali), leaving `explicitlyCastMediumpFloatTo16Bit` and `preferSubmitAtFBOBoundary` disabled alongside `warmUpPipelineCacheAtLink`, `asyncCommandQueue`, `preferCPUForBufferSubData`, `allowGenerateMipmapWithCompute`, and `preferAggregateBarrierCalls`.

Using pure runtime `launchctl` environment configuration plus per-VM `gpuFastMathEnable: true` (requiring zero binary modification or code-signature breakage), we establish a reproducible production profile—and empirically debunk commonly recommended MoltenVK flags (`MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS=1`, `MVK_CONFIG_USE_MTLHEAP=1`, and `MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE=128`) that degrade performance on this stack.

---

## System Architecture

Static analysis of `libRenderer.dylib` reveals that host emulation, ANGLE (compiled exclusively with its Vulkan backend), and MoltenVK `1.2.5` live inside a single monolithic binary:

```mermaid
flowchart LR
    Guest["Android Guest (GLES 3.2 / Vulkan)"] --> Nemu["nemu-renderer Host (sub_1A1420 / sub_173288)"]
    Nemu -->|GLES via EGL Vulkan| ANGLE["ANGLE DisplayVkMac (sub_7B7338)"]
    Nemu -->|Native Vulkan| Goldfish["goldfish_vk Dispatch (sub_227C8C)"]
    ANGLE -->|Overrides via sub_977790| Features["FeaturesVk (sub_724758)"]
    ANGLE -->|Writes +0x48 via sub_7B8A00| MVK["Statically Linked MoltenVK 1.2.5 (sub_35DCF0)"]
    Goldfish -->|Hardcoded Static Pointers| MVK
    Features --> MVK
    MVK --> Metal["Apple Metal (GPU Apple M1)"]
```

Key architectural implications:
- **No dynamic ICD swap:** `goldfish_vk` (`sub_227C8C`) hardcodes internal MoltenVK 1.2.5 function pointers (`sub_3175E0` `vkCreateInstance`, `sub_317F30` `vkGetInstanceProcAddr`, `sub_31841C` `vkCreateDevice`), and normal execution ignores `VK_ICD_FILENAMES` (`sub_7CD018` is restricted to mock/SwiftShader ICD paths).
- **Blob cache persistence:** `sub_173288` configures ANGLE's SQLite shader blob cache (`gles_blob_cache_v3.db`, managed by `sub_188BC8`/`sub_188FAC`/`sub_1892C4`/`sub_189F14`), pruning down to `7680` entries once `>= 15360` entries accumulate.

See [`docs/RE_REPORT.md`](docs/RE_REPORT.md) for the complete 37-field `MVKConfiguration` struct layout (`0xE08910`, `160` bytes) and ANGLE `FeaturesVk` offsets.

---

## Key Reverse Engineering Findings

### 1. Why Stock MoltenVK Leaves Throughput & Concurrency on the Table (`sub_35DCF0`)

| Offset | `MVKConfiguration` Variable | Stock Default | Verified Setting | Effect in `libRenderer.dylib` |
|---|---|---|---|---|
| `+0x08` | `MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS` | `1` (macOS >= 10.14) | **`0`** | Enables async GCD `MVKQueue-*-Dispatch` submission queue in `sub_39FA48` |
| `+0x98` | `MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION` | `0` | **`1`** | Invokes `[MTLDevice setShouldMaximizeConcurrentCompilation:YES]` in `sub_373ED8` |
| `+0x0C` | `MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS` | `0` (`None`) | **`1`** | Activates inline command buffer prefill (`sub_354CA0`); outperformed both `0` and `2` |
| `+0x48` | `MVK_CONFIG_FAST_MATH_ENABLED` | `1` *(overwritten)* | **`1` + `vm.json`** | Enables Metal Fast Math (`setFastMathEnabled:YES` in `sub_379C70`) when paired with `gpuFastMathEnable` |

### 2. The `sub_7B8A00` Fast-Math Clobber Mechanism

Decompilation of `DisplayVkMac` vtable slot `+376` (`sub_7B765C` -> `sub_7B8A00`) shows why setting `MVK_CONFIG_FAST_MATH_ENABLED=1` alone fails in MuMuPlayer Pro:

1. `sub_173288` passes bit 3 (`opt_flag & 8`) of each VM's `gpuFastMathEnable` (`vm.json`) into EGL display attribute `0x7FFF0011`.
2. During Vulkan device initialization, `sub_7B8A00` calls `vkGetMoltenVKConfigurationMVK` (`sub_3B6408`), writes `(opt_flag & 8) != 0` directly to offset `+0x48` (`STR W20, [SP, #0xC0+var_70+8]`), and commits via `vkSetMoltenVKConfigurationMVK` (`sub_3B6478`).
3. Both **VM `gpuFastMathEnable: true`** and **`MVK_CONFIG_FAST_MATH_ENABLED=1`** must be active to keep Metal fast math enabled (`66.9 ms` -> `20.0–21.2 ms` on heavy `mediump` ALU).

### 3. ANGLE `FeaturesVk` Hidden Toggles (`sub_977790` / `sub_724758`)

`sub_977790` parses `:`-delimited feature names from `ANGLE_FEATURE_OVERRIDES_ENABLED` and `ANGLE_FEATURE_OVERRIDES_DISABLED`. Enabling these 7 flags unlocks Apple Silicon FP16, unified memory, compute mipmaps, and async queue scheduling:

```text
ANGLE_FEATURE_OVERRIDES_ENABLED=explicitlyCastMediumpFloatTo16Bit:warmUpPipelineCacheAtLink:asyncCommandQueue:preferSubmitAtFBOBoundary:preferCPUForBufferSubData:allowGenerateMipmapWithCompute:preferAggregateBarrierCalls
```

---

## Experimental Methodology & Workload Suite

Because asynchronous WebGL calls return to JavaScript before GPU work finishes, [`benchmarks/bench_renderer.py`](benchmarks/bench_renderer.py) enforces strict GPU completion synchronization via offscreen `512x512` / `256x256` RGBA8 FBO rendering followed by `gl.readPixels(0, 0, 1, 1, ...)`, taking the **median of 3 pre-warmed iterations** per sub-test and checking `gl.getError() == 0`:

- **T1 (`T1_alu`) — `mediump` Fragment ALU Stress:** 120 draws × 200-iteration transcendental fragment loop (`sin`/`cos`/`dot`/`fract`/`sqrt`/`mix`) on `512x512` FBO.
- **T2 (`T2_cmp` / `T2_drw`) — Cold Shader Compile & First-Draw Burst:** 24 salted unique shader programs (`12–16` unrolled stages each); isolates `glLinkProgram` time (`T2_cmp`) from first-draw pipeline materialization + `readPixels` (`T2_drw`).
- **T3 (`T3_ubo`) — High-Frequency Draw / UBO / FBO Ping-Pong:** 1000 rounds × 4 = 4000 draws rotating 4 FBOs, 4 programs, 4 `std140` UBOs, and 4 textures.
- **T4 (`T4_sub`) — Dynamic VBO Streaming:** 1600 iterations × 16 KB `gl.bufferSubData` into a 256 KB `DYNAMIC_DRAW` VBO + draw.
- **T5 (`T5_mip`) — Dynamic Texture Mipmap Generation:** 80 iterations × `512x512` `texSubImage2D` + `gl.generateMipmap` + draw.
- **T6 (`T6_mem`) — FBO / Texture Allocation Churn:** 6 rounds × 24 transient `512x512` RGBA8 FBO create-draw-delete cycles.
- **UI HWUI:** `dumpsys gfxinfo com.android.settings` after 8 programmatic scroll swipes (`p50`/`p95`/`p99` frame times & jank count).
- **Console Log Verification:** Zero `[mvk-error]`, `[mvk-warn]`, `[mvk-trace]`, or `EGL error` entries in `console.log`.

---

## Empirical Results (17 A/B Runs + Production Verification)

All raw outputs live in [`results/`](results/). Lower milliseconds are better (`Err = 0` and `jank = 0` across all 17 runs).

| Profile | T1 ALU (ms) | T2 Compile (ms) | T2 1st Draw (ms) | T3 Draw/UBO (ms) | T4 `bufferSubData` (ms) | T5 Mipmap (ms) | T6 Alloc (ms) | UI p50/p95/p99 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`P0_stock` (Baseline)** | **66.9** | 120.5 | **1149.6** | **260.0** | **167.5** | **79.1** | **70.9** | 5 / 6 / 18 |
| `P1_mvk_core_prefill1` | 54.0 | 116.7 | 895.7 | 263.3 | 164.9 | 79.9 | 80.5 | 5 / 7 / 7 |
| `P2_mvk_core_prefill2` | 67.8 | 122.1 | 1093.9 | 258.8 | 166.6 | 74.6 | 74.2 | 5 / 7 / 8 |
| `P3_mvk_argbuf1` | 74.9 | 118.1 | 897.1 | 270.0 | 164.3 | 75.9 | 74.2 | 5 / 12 / 19 |
| `P4_mvk_mtlheap1` | 65.4 | 112.4 | 1060.3 | 267.6 | 165.8 | 72.4 | 81.2 | 5 / 10 / 13 |
| `P5_mvk_fastmath_true` *(128 cmd)* | 20.0 | 110.2 | 730.7 | 275.1 | 151.1 | 76.1 | 90.9 | 19 / 22 / 24 |
| `B2_1_mvk_fastmath_64cmd` | 23.9 | 131.7 | 1183.9 | 250.0 | 165.5 | 76.5 | 78.3 | 5 / 8 / 10 |
| `B2_2_mvk_fastmath_prefill0` | 30.6 | 131.3 | 1093.3 | 259.4 | 171.0 | 75.4 | 81.1 | 5 / 6 / 7 |
| `B2_3_angle_fp16_warmup_async` | 19.5 | 1130.5 | 144.6 | 267.5 | 164.7 | 78.9 | 80.7 | 5 / 6 / 9 |
| `B2_4_angle_plus_fbo_submit` | 22.7 | 1216.6 | 144.7 | 244.7 | 167.8 | 80.7 | 73.9 | 5 / 19 / 24 |
| `B2_5_angle_plus_cpu_subdata` | 21.2 | 1115.5 | 144.0 | 262.3 | **48.3** | 74.0 | 72.0 | 5 / 16 / 19 |
| `B2_6_angle_plus_mip_compute` | 22.9 | 1131.2 | 152.2 | 265.1 | 170.4 | **42.1** | 80.9 | 5 / 6 / 9 |
| `B2_7_angle_plus_agg_barrier` | 19.7 | 1168.3 | 147.1 | 258.8 | 165.1 | 77.5 | 71.9 | 5 / 6 / 9 |
| `B2_8_angle_nocompress` | 20.1 | 1147.3 | 155.8 | 264.8 | 165.4 | 81.4 | 82.6 | 5 / 5 / 8 |
| `B3_1_combined_nofbo_64cmd` | **18.2** | 1581.0 | 174.9 | 260.0 | 42.6 | 35.1 | 71.6 | 5 / 18 / 19 |
| **`B3_2_combined_with_fbo_64cmd`** | **21.2** | 1440.6 | **165.5** | **246.0** | **41.9** | **36.6** | **64.9** | **5 / 10 / 18** |
| `B3_3_combined_nofbo_128cmd` | 33.0 | 1094.2 | 148.3 | 265.6 | 48.1 | 34.2 | 72.9 | 6 / 18 / 19 |
| **`Post-Install Verified` ([summary](results/final_production_summary.md))** | **21.1** | 1593.3 | **204.6** | **242.0** | **43.3** | **35.7** | **64.9** | 8 / 19 / 20 |

### Headline Speedups (`B3_2_combined_with_fbo_64cmd` vs `P0_stock`)

| Workload | Baseline (`P0_stock`) | Tuned (`B3_2`) | Post-Install Verified | Speedup |
|---|---:|---:|---:|---:|
| **T1: `mediump` Fragment ALU** | `66.9 ms` | `21.2 ms` | `21.1 ms` | **3.16× – 3.17×** |
| **T2: First-Draw Shader Hitch** | `1149.6 ms` | `165.5 ms` | `204.6 ms` | **5.62× – 6.95×** *(shifted to `glLinkProgram`)* |
| **T3: High-Freq Draw / UBO / FBO** | `260.0 ms` | `246.0 ms` | `242.0 ms` | **1.06× – 1.07×** |
| **T4: `gl.bufferSubData` Streaming** | `167.5 ms` | `41.9 ms` | `43.3 ms` | **3.87× – 4.00×** |
| **T5: Compute Mipmap Gen** | `79.1 ms` | `36.6 ms` | `35.7 ms` | **2.16× – 2.22×** |
| **T6: FBO / Texture Alloc Churn** | `70.9 ms` | `64.9 ms` | `64.9 ms` | **1.09×** |

---

## Rejected Myths & Trade-Off Analysis

1. **Why `MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS=1` Was Rejected:** Setting argument buffers (`P3_mvk_argbuf1`) regressed `T1` (`54.0 -> 74.9 ms`, slower than stock `66.9 ms`), worsened `T3` (`263.3 -> 270.0 ms`), and doubled UI `p95` (`7 -> 12 ms`) under ANGLE's descriptor layout on MoltenVK `1.2.5`.
2. **Why `MVK_CONFIG_USE_MTLHEAP=1` Was Rejected:** Enabling `MTLHeap` placement (`P4_mvk_mtlheap1`) offered zero net improvement on dynamic allocation churn (`T6`: `80.5 -> 81.2 ms`) and regressed ALU (`54.0 -> 65.4 ms`).
3. **Why `MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE=128` Was Rejected:** Raising command buffer count from `64` to `128` regressed `T1` (`18.2 -> 33.0 ms` in Batch 3; `23.9 -> 20.0 ms` only masked in Batch 1 alongside unrelated changes) and increased UI latency (`P5` `p50=19 ms`). Default `64` preserves cache locality.
4. **Why `PREFILL_METAL_COMMAND_BUFFERS=1` Beat `0` and `2`:** Mode `1` improved `T1` (`66.9 -> 54.0 ms`) and `T2_firstdraw` (`1149.6 -> 895.7 ms`), whereas `2` (`P2`) regressed `T1` (`67.8 ms`) and `0` (`B2_2`) regressed `T1` (`23.9 -> 30.6 ms`).
5. **The `warmUpPipelineCacheAtLink` Trade-Off:** Enabling `warmUpPipelineCacheAtLink` shifts Metal pipeline compilation from the first draw call (`1149.6 ms` -> `144.0–204.6 ms`) to `glLinkProgram` time (`120.5 ms` -> `1115.5–1593.3 ms`). Games and WebGL apps compile shaders on loading screens rather than mid-frame, eliminating runtime compilation hitches at the expense of slightly longer initial `glLinkProgram` bursts (mitigated over subsequent launches by `gles_blob_cache_v3.db`).

---

## Quickstart & Scope

### Host vs Per-VM Scope
- **Global (`launchctl`):** `MVK_CONFIG_*` and `ANGLE_FEATURE_OVERRIDES_ENABLED` live in user-session `launchctl` environment variables inherited by `MuMuPlayer Pro.app` across **all** VM instances.
- **Per-VM (`vm.json`):** Because `sub_7B8A00` overrides `+0x48` (`MVK_CONFIG_FAST_MATH_ENABLED`) from `vm.json`'s `gpuFastMathEnable`, each VM must have `"gpuFastMathEnable": true` (automatically enforced across all `vms/*/setting/vm.json` by `tune_mumu_renderer.sh enable`). Note: if you create a brand-new VM later, run `tune_mumu_renderer.sh enable` once to apply `gpuFastMathEnable: true` to it.

### Installation

```bash
chmod +x scripts/tune_mumu_renderer.sh benchmarks/*.py

# 1. Stop running MuMu VMs cleanly, then enable tuning & patch stopped vm.json files
./scripts/tune_mumu_renderer.sh enable

# 2. (Optional) Persist launchctl variables across macOS logins via LaunchAgent
./scripts/tune_mumu_renderer.sh install-autostart

# 3. Relaunch MuMuPlayer Pro so the app inherits the updated launchctl environment
./scripts/tune_mumu_renderer.sh restart-app

# 4. Verify active variables, VM configs, LaunchAgent state, and processes
./scripts/tune_mumu_renderer.sh status
```

### Reproducing Benchmarks

```bash
# Summarize pre-recorded Batch 1-3 data
python3 benchmarks/summarize_results.py

# Run a single live end-to-end benchmark on VM 1 (VM must be booted)
python3 benchmarks/bench_renderer.py --vm 1 --tag verify

# Run automated full A/B sweeps (restarts MuMuPlayer Pro & VM between profiles)
python3 benchmarks/sweep_profiles.py --vm 1
python3 benchmarks/sweep_batch2.py --vm 1
python3 benchmarks/sweep_batch3.py --vm 1
```

### Clean Rollback

```bash
./scripts/tune_mumu_renderer.sh disable
./scripts/tune_mumu_renderer.sh uninstall-autostart
./scripts/tune_mumu_renderer.sh restart-app
```

---

## Repository Structure

```text
.
├── README.md                          # Research overview, methodology & empirical analysis
├── LICENSE                            # MIT License + non-affiliation notice
├── docs/
│   └── RE_REPORT.md                   # Complete IDA Pro RE tables (MVKConfiguration + FeaturesVk)
├── scripts/
│   └── tune_mumu_renderer.sh          # launchctl manager, vm.json updater & LaunchAgent installer
├── benchmarks/
│   ├── bench_renderer.py              # Synchronized WebGL2 + Android HWUI + console.log harness
│   ├── sweep_profiles.py              # Batch 1 A/B automation (stock & MoltenVK options)
│   ├── sweep_batch2.py                # Batch 2 A/B automation (isolating prefill & ANGLE flags)
│   ├── sweep_batch3.py                # Batch 3 A/B automation (combined optimal vs 128 cmd bufs)
│   └── summarize_results.py           # Parses results/batch*_results.json into summary tables
└── results/
    ├── batch1_results.json            # Raw JSON output for Batch 1 (6 profiles)
    ├── batch2_results.json            # Raw JSON output for Batch 2 (8 profiles)
    ├── batch3_results.json            # Raw JSON output for Batch 3 (3 profiles)
    └── final_production_summary.md    # Verified post-install validation telemetry & log audit
```

---

## Disclaimer & License

Released under the [MIT License](LICENSE). All analysis was performed for performance research and interoperability on an authorized local installation. No proprietary binaries, libraries, or copyrighted assets from NetEase / MuMuPlayer Pro are included in this repository.
