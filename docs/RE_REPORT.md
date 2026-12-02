# End-to-End Reverse Engineering Report: `libRenderer.dylib` (MuMuPlayer Pro)

**Target Binary:** `/Applications/MuMuPlayer Pro.app/Contents/MacOS/MuMu Android Device.app/Contents/Frameworks/libRenderer.dylib`  
**App Version Observed:** `1.10.3`  
**Binary Format:** Mach-O 64-bit dynamic library (`arm64`), `14,900,592` bytes (`0xe35d70`)  
**SHA-256:** `77d2f076209da7a5eed526d9442d90aa96bc813d8229b9eac5db0ab8c4c883de`  
**Code Signing (`MuMu Android Device.app`):** `TeamIdentifier=not set`, `flags=0x0(none)` (no Hardened Runtime), entitlements include `com.apple.security.hypervisor` and `com.apple.security.application-groups`.

---

## 1. End-to-End Architecture (`nemu-renderer` -> `ANGLE` / `goldfish_vk` -> `MoltenVK 1.2.5`)

Static decompilation in IDA Pro confirms that all three host rendering layers are compiled and linked monolithically inside `libRenderer.dylib`:

1. **`nemu-renderer` Host & EGL Bootstrap (`sub_1A1420`, `sub_173288`, `sub_1729EC`)**
   - `InitializeDecoder` (`0x1a3668`) and `emulation_interface_exchange` (`0x1a5a70`) initialize the host renderer.
   - `sub_1A1420` (`0x1a1420`) parses the VM configuration JSON (`vulkan_enabled`, `force_dedicated_gpu`, `present_vsync_on`, `opt_flag`, `fps_limit`, `fps_limit_low`, `resolution_width`, `resolution_height`, `dpi`, `screen_scale`, `rotation`, `gpu_device_name` defaulting to `"Adreno (TM) 640"`, and `thumbnail_surface`).
   - `sub_173288` (`0x173288`) calls ANGLE `eglGetPlatformDisplayEXT` (`0x3202`, `0`, attribs) with:
     - `EGL_PLATFORM_ANGLE_TYPE_ANGLE` (`12803` / `0x3203`) = `EGL_PLATFORM_ANGLE_TYPE_VULKAN_ANGLE` (`12808` / `0x3208`).
     - Vendor/custom display attributes `0x7FFF000F` (`force_dedicated_gpu`), `0x7FFF0008` (`3`), `0x7FFF0009` (`1` or `2` from `a1[36]`), and `0x7FFF0011` (`opt_flag`).
   - `sub_173288` also registers the SQLite-backed ANGLE shader blob cache via `eglSetBlobCacheFuncsANDROID` (`off_E2BD88` -> `sub_188BC8`, `sub_188FAC`, `sub_1892C4`, `sub_189F14` backed by `gles_blob_cache_v3.db`, pruning to `7680` entries once count reaches `>= 15360`) and binds `IOSurface` textures to `EGLImage` (`sub_18637C`).

2. **OpenGL ES (ANGLE) vs Native Vulkan (`goldfish_vk`) Dispatch**
   - **OpenGL ES Path (via ANGLE):** ANGLE is compiled **only** with the Vulkan backend (`../../src/libANGLE/renderer/vulkan/*`, plus `IOSurfaceSurfaceVkMac.mm` and `WindowSurfaceVkMac.mm`). `DisplayVkMac` (`sub_7B7338`, vtable `off_D83968`) invokes `sub_7B716C` -> `sub_7025FC` -> `rx::RendererVk::initialize` (`sub_71F9B8`).
   - **Native Vulkan Path (`goldfish_vk`):** `sub_210848` and `sub_210A38` invoke `sub_227C8C` (`0x227c8c`), which populates the Vulkan dispatch table using **hardcoded static function pointers** directly into the embedded MoltenVK symbols (`sub_3175E0` = `vkCreateInstance`, `sub_317F30` = `vkGetInstanceProcAddr`, `sub_31841C` = `vkCreateDevice`, etc.). `VK_ICD_FILENAMES` is unused by normal `goldfish_vk` or `RendererVk` paths (only referenced in `ScopedVkLoaderEnvironment` at `sub_7CD018` for mock/SwiftShader ICD testing).

3. **Statically Linked MoltenVK 1.2.5 (`sub_35DCF0`, `sub_373ED8`, `sub_3702FC`)**
   - Version confirmed as `1.2.5` (constructed in `sub_3702FC`; driver string `"MoltenVK"` obfuscated with XOR `0x71FD2555910707B7`), advertising Vulkan `1.2.250` (`0x4020FA`) and creating `VkDevice` with 20 enabled Vulkan extensions on `GPU Apple M1`.
   - **Critical Finding (`sub_7B8A00` Override):** `vkSetMoltenVKConfigurationMVK` (`sub_3B6478` -> `sub_35F418`) is invoked by `DisplayVkMac` via `sub_7B89E4` -> `sub_7B765C` (vtable slot `+376`) -> `sub_7B8A00` (`0x7b8a00`), which reads EGL attribute `0x7FFF0011` via `sub_8ACB60` and checks `(opt_flag & 8) != 0` (driven by `"gpuFastMathEnable"` in `vm.json`). `sub_7B8A00` calls `vkGetMoltenVKConfigurationMVK` (`sub_3B6408`), writes `W20` into `MVKConfiguration+0x48` (`STR W20, [SP, #0xC0+var_70+8]`, `MVK_CONFIG_FAST_MATH_ENABLED`), and calls `vkSetMoltenVKConfigurationMVK` (`sub_3B6478`). Every other field of `MVKConfiguration` is controlled solely by `sub_35DCF0` via `NSProcessInfo.processInfo.environment` (`sub_3BEF80`).

---

## 2. Complete `MVKConfiguration` Map (`0xE08910`, `160` bytes) & Binary Defaults (`sub_35DCF0`)

`sub_35DCF0` (`0x35dcf0`) performs one-time initialization of the global `xmmword_E08910..xmmword_E089A0` struct (guarded by `byte_E08908`), reading every field from process environment variables via `sub_3BEF80`:

| Offset | Type | Environment Variable (`MVK_CONFIG_*`) | Binary Default | Reverse Engineering Notes |
|---|---|---|---|---|
| `+0x00` | `BOOL` | `MVK_DEBUG` | `0` | Debug mode |
| `+0x04` | `BOOL` | `MVK_CONFIG_SHADER_CONVERSION_FLIP_VERTEX_Y` | `1` | Flip vertex Y in SPIRV-Cross |
| `+0x08` | `BOOL` | `MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS` | `sub_3BED58() >= 10.14f` (**`1`**) | When `1`, `sub_39FA48` **skips creating** the async GCD `MVKQueue-*-Dispatch` queue |
| `+0x0C` | `enum` | `MVK_CONFIG_PREFILL_METAL_COMMAND_BUFFERS` | **`0`** (`None`) | `sub_354CA0` checks `== 1` (inline prefill); `sub_3544E0` checks `(v & 0xFFFFFFFE) == 2` (`2` or `3`) |
| `+0x10` | `uint32` | `MVK_CONFIG_MAX_ACTIVE_METAL_COMMAND_BUFFERS_PER_QUEUE` | `64` | Active Metal command buffer limit per queue |
| `+0x14` | `BOOL` | `MVK_CONFIG_SUPPORT_LARGE_QUERY_POOLS` | `1` | Large query pools |
| `+0x18` | `BOOL` | `MVK_CONFIG_PRESENT_WITH_COMMAND_BUFFER` | `1` | Present using command buffer |
| `+0x1C` | `BOOL` | `MVK_CONFIG_SWAPCHAIN_MIN_MAG_FILTER_USE_NEAREST` | `1` | Also checks `MVK_CONFIG_SWAPCHAIN_MAG_FILTER_USE_NEAREST` |
| `+0x20` | `int64` | `MVK_CONFIG_METAL_COMPILE_TIMEOUT` | `0x7FFFFFFFFFFFFFFF` | Metal shader compilation timeout |
| `+0x28` | `BOOL` | `MVK_CONFIG_PERFORMANCE_TRACKING` | `0` | Internal MoltenVK performance telemetry |
| `+0x2C` | `uint32` | `MVK_CONFIG_PERFORMANCE_LOGGING_FRAME_COUNT` | `0` | Telemetry frame interval |
| `+0x30` | `enum` | `MVK_CONFIG_ACTIVITY_PERFORMANCE_LOGGING_STYLE` | `0` | Performance logging style |
| `+0x34` | `BOOL` | `MVK_CONFIG_DISPLAY_WATERMARK` | `0` | MoltenVK watermark overlay |
| `+0x38` | `BOOL` | `MVK_CONFIG_SPECIALIZED_QUEUE_FAMILIES` | `0` | Specialized queue families |
| `+0x3C` | `BOOL` | `MVK_CONFIG_SWITCH_SYSTEM_GPU` | `1` | Automatic GPU switching |
| `+0x40` | `uint32` | `MVK_CONFIG_DEFAULT_GPU_CAPTURE_SCOPE_QUEUE_FAMILY_INDEX` | `0` | Metal GPU capture queue family index |
| `+0x44` | `uint32` | `MVK_CONFIG_DEFAULT_GPU_CAPTURE_SCOPE_QUEUE_INDEX` | `0` | Metal GPU capture queue index |
| `+0x48` | `enum` | `MVK_CONFIG_FAST_MATH_ENABLED` | `1` | Read by `sub_379C70` (`1`=Always `setFastMathEnabled:YES`, `2`=OnDemand shader flag, `0`=Never); **overwritten by `sub_7B8A00` from `gpuFastMathEnable`** |
| `+0x4C` | `enum` | `MVK_CONFIG_LOG_LEVEL` | `3` (`Info`) | `0`=None, `1`=Error, `2`=Warn, `3`=Info, `4`=Debug |
| `+0x50` | `enum` | `MVK_CONFIG_TRACE_VULKAN_CALLS` | `0` | Vulkan API call tracing to `stderr` |
| `+0x54` | `BOOL` | `MVK_CONFIG_FORCE_LOW_POWER_GPU` | `0` | Force low-power GPU |
| `+0x58` | `BOOL` | `MVK_ALLOW_METAL_FENCES` | `1` | Legacy Metal fence toggle |
| `+0x5C` | `enum` | `MVK_CONFIG_VK_SEMAPHORE_SUPPORT_STYLE` | `1` (auto `MTLEvent`) | In `sub_373ED8`, Apple GPU (`supportsEvents != 0`) uses `MVKSemaphoreMTLEvent` |
| `+0x60` | `enum` | `MVK_CONFIG_AUTO_GPU_CAPTURE_SCOPE` | `0` | Automatic Metal capture scope |
| `+0x68` | `const char*` | `MVK_CONFIG_AUTO_GPU_CAPTURE_OUTPUT_FILE` | `""` | Stored in `qword_E088F0` |
| `+0x70` | `BOOL` | `MVK_CONFIG_TEXTURE_1D_AS_2D` | `1` | Emulate 1D textures as 2D |
| `+0x74` | `BOOL` | `MVK_CONFIG_PREALLOCATE_DESCRIPTORS` | `1` | Preallocate descriptor pool (`sub_30AD7C`) |
| `+0x78` | `BOOL` | `MVK_CONFIG_USE_COMMAND_POOLING` | `1` | Pool `MTLCommandBuffer` objects |
| `+0x7C` | `BOOL` | `MVK_CONFIG_USE_MTLHEAP` | **`0`** | Checked in `sub_3742A8` when `supportsFamily: 2002` (Mac2) |
| `+0x80` | `enum` | `MVK_CONFIG_PERFORMANCE_LOGGING_INLINE` | `0` | When `1` and style `0`, promotes style to `1` |
| `+0x84` | `uint32` | `MVK_CONFIG_API_VERSION_TO_ADVERTISE` | `0x4020FA` (`1.2.250`) | Clamped max `0x4020FA` (`sub_35DCF0`, `sub_35F418`) |
| `+0x88` | `enum` | `MVK_CONFIG_ADVERTISE_EXTENSIONS` | `1` | Expose Vulkan extensions |
| `+0x8C` | `BOOL` | `MVK_CONFIG_RESUME_LOST_DEVICE` | `0` | Lost device recovery |
| `+0x90` | `enum` | `MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS` | **`0`** | Checked in `sub_373ED8`, `sub_374D24`, and `sub_37A120` (`0`=off, `1`=always, `2`=descriptorIndexing) |
| `+0x94` | `enum` | `MVK_CONFIG_SHADER_COMPRESSION_ALGORITHM` | `0` | Shader compression in `MVKPipelineCache` |
| `+0x98` | `BOOL` | `MVK_CONFIG_SHOULD_MAXIMIZE_CONCURRENT_COMPILATION` | **`0`** | Calls `[MTLDevice setShouldMaximizeConcurrentCompilation:]` in `sub_373ED8` |

---

## 3. ANGLE `FeaturesVk` Inspection & Overrides (`sub_977790`, `sub_724758`, `sub_72C06C`)

ANGLE reads feature override lists in `sub_977790` (`0x977790`) from:
- **`ANGLE_FEATURE_OVERRIDES_ENABLED`** (`:`-delimited, supports `*` wildcards)
- **`ANGLE_FEATURE_OVERRIDES_DISABLED`** (`:`-delimited, supports `*` wildcards)

### Apple Silicon Classification Blind Spot (`sub_724758`)

On Apple Silicon (`vendorID == 4203` / `0x106B`, `isTileBasedRenderer == 1`), ANGLE's `isARM` predicate evaluates `vendorID == 5045` (ARM Mali), producing **`isARM == 0`**. Consequently, several features gated on `isARM` or disabled unconditionally remain off on Apple GPUs:

| Feature Name (`FeaturesVk`) | Default on Apple Silicon | Location & Condition in `sub_724758` | Performance Effect |
|---|---|---|---|
| `asyncCommandQueue` | **`false` (`0`)** | `RendererVk+11472` = `0` (`"false"`) | Offloads ANGLE command submission to a worker thread (requires `timelineSemaphore == 1`) |
| `warmUpPipelineCacheAtLink` | **`false` (`0`)** | `RendererVk+14160` = `0` (`"false"`) | Pre-warms Vulkan pipelines at GLSL `glLinkProgram`, preventing first-draw stutters |
| `explicitlyCastMediumpFloatTo16Bit` | **`false` (`0`)** | `RendererVk+15072` = `isARM && !isVenus` (`0` on Apple GPU) | Lowers `mediump` GLSL floats to 16-bit (`shaderFloat16`); supported by MoltenVK/Metal (`sub_3742A8`) |
| `preferSubmitAtFBOBoundary` | **`false` (`0`)** | `RendererVk+12960` = `(isARM \|\| isSwiftShader) && !isVenus` | Submits command buffers at FBO boundaries on tile-based renderers |
| `preferAggregateBarrierCalls` | **`false` (`0`)** | `RendererVk+11376` = `isImmediateModeRenderer` | Batches pipeline barrier calls |
| `deferFlushUntilEndRenderPass` | **`true` (`1`)** | `RendererVk+12096` = `!isQualcommProprietary` | Defers render pass flushes until `endRenderPass` |
| `permanentlySwitchToFramebufferFetchMode` | **`true` (`1`)** | `RendererVk+13680` = `isTileBasedRenderer` | Enables framebuffer fetch on TBR |
| `preferDeviceLocalMemoryHostVisible` | **`true` (`1`)** | `RendererVk+14208` = `deviceType != DISCRETE_GPU` | Uses host-visible device-local memory on Apple Unified Memory |
| `asyncCommandBufferReset` | **`true` (`1`)** | `RendererVk+16608` = `1` (`"true"`) | Asynchronous command buffer resets |
| `preferLinearFilterForYUV` | **`false` (`0`)** | `RendererVk+15312` = `isVenus` | YUV linear filtering toggle |
| `supportsPipelineCreationCacheControl` | Dynamic (from MoltenVK) | `RendererVk+13152` | Pipeline creation cache control |
| `preferMonolithicPipelinesOverLibraries` | Dynamic (`1` when fast linking is `0`) | `RendererVk+15936` | Monolithic pipelines vs graphics pipeline libraries |

Additional `FeaturesVk` flags tested empirically via `ANGLE_FEATURE_OVERRIDES_ENABLED` in Batch 2 & 3 (`preferCPUForBufferSubData`, `allowGenerateMipmapWithCompute`) yielded **3.87x–4.00x** buffer update and **2.16x–2.25x** mipmap speedups on Apple M1 Unified Memory.

---

## 4. Constraints on Binary Patching or Upgrading MoltenVK

1. **Hardcoded `goldfish_vk` Static Dispatch (`sub_227C8C`):** All Vulkan entrypoints used by native Vulkan guests are written directly to internal MoltenVK 1.2.5 function addresses. Upgrading MoltenVK (e.g., to `1.2.11+` or `1.3.x`) cannot be done via `VK_ICD_FILENAMES` alone; it requires hooking/trampolining `sub_227C8C`, `sub_317F30`, and `sub_701FCC` plus maintaining ABI compatibility with the `160`-byte `MVKConfiguration` layout (`sub_35DCF0`, `sub_35F418`).
2. **Code Signing & Entitlements:** `MuMu Android Device.app` lacks a `TeamIdentifier` and Hardened Runtime (`flags=0x0`), making non-destructive `launchctl` env tuning effortless and clean, whereas any binary patch or `DYLD_INSERT_LIBRARIES` workflow must preserve `com.apple.security.hypervisor` and `com.apple.security.application-groups` during re-signing.
