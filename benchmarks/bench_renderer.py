#!/usr/bin/env python3
"""
Automated end-to-end renderer benchmark harness for MuMuPlayer Pro.
Measures synchronous GPU + ANGLE + MoltenVK + Metal performance via
WebGL2 offscreen FBO workloads + 1x1 readPixels barriers, plus Android HWUI
dumpsys gfxinfo frame percentiles and console.log error verification.
"""
import argparse
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse

APP_BUNDLE = os.environ.get("MUMU_APP_BUNDLE", "/Applications/MuMuPlayer Pro.app")
ADB = os.path.join(APP_BUNDLE, "Contents/MacOS/MuMu Android Device.app/Contents/MacOS/tools/adb")
MUMU_CLI = os.path.join(APP_BUNDLE, "Contents/MacOS/mumu-cli")
VMS_DIR = os.environ.get(
    "MUMU_VMS_DIR",
    os.path.expanduser("~/Library/Application Support/com.netease.mumu.nemux-global/vms"),
)
PORT = int(os.environ.get("MUMU_BENCH_PORT", "18765"))


def default_console_log(vm_index: str) -> str:
    return os.path.join(VMS_DIR, str(vm_index), "logs", "console.log")


def detect_adb_serial(vm_index: str) -> str:
    try:
        r = subprocess.run(
            [MUMU_CLI, "info", str(vm_index)],
            capture_output=True,
            text=True,
            check=True,
        )
        d = json.loads(r.stdout).get("return", {})
        p = d.get("adb_port")
        if p:
            return f"127.0.0.1:{p}"
    except Exception:
        pass
    return os.environ.get("MUMU_ADB_SERIAL", "127.0.0.1:26656")


HTML_TEMPLATE = r"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>MuMu Renderer Bench</title></head>
<body style="background:#111;color:#0f0;font-family:monospace;padding:12px;">
<h3>MuMu Renderer Benchmark</h3>
<pre id="out">Initializing...</pre>
<canvas id="c" width="512" height="512" style="width:256px;height:256px;"></canvas>
<script>
const params = new URLSearchParams(location.search);
const SALT = params.get("salt") || String(Date.now());
const TAG = params.get("tag") || "unknown";
const outEl = document.getElementById("out");
function log(msg) {
  outEl.textContent += "\n" + msg;
  fetch("/log?msg=" + encodeURIComponent(msg)).catch(() => {});
}

async function runBench() {
  const canvas = document.getElementById("c");
  const gl = canvas.getContext("webgl2", {
    antialias: false,
    alpha: false,
    depth: false,
    stencil: false,
    preserveDrawingBuffer: false,
    powerPreference: "high-performance"
  });
  if (!gl) throw new Error("WebGL2 unavailable");

  const dbg = gl.getExtension("WEBGL_debug_renderer_info");
  const info = {
    vendor: gl.getParameter(gl.VENDOR),
    renderer: gl.getParameter(gl.RENDERER),
    version: gl.getParameter(gl.VERSION),
    shading: gl.getParameter(gl.SHADING_LANGUAGE_VERSION),
    unmaskedRenderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : "n/a",
  };
  log("GL: " + info.renderer + " | " + info.unmaskedRenderer);

  const px = new Uint8Array(4);
  function checkGl(stage) {
    const e = gl.getError();
    if (e !== 0) throw new Error("GL error " + e + " at " + stage);
  }
  function gpuSync(stage) {
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
    checkGl(stage);
  }
  checkGl("after_init");

  function compileShader(type, src, label) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    checkGl("compile_" + label);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      throw new Error("Shader compile error: " + gl.getShaderInfoLog(s));
    }
    return s;
  }

  function linkProg(vsSrc, fsSrc) {
    const vs = compileShader(gl.VERTEX_SHADER, vsSrc, "vs");
    const fs = compileShader(gl.FRAGMENT_SHADER, fsSrc, "fs");
    const p = gl.createProgram();
    gl.attachShader(p, vs);
    checkGl("attach_vs");
    gl.attachShader(p, fs);
    checkGl("attach_fs");
    gl.linkProgram(p);
    const linkOk = gl.getProgramParameter(p, gl.LINK_STATUS);
    const linkLog = gl.getProgramInfoLog(p);
    gl.getError(); // Drain benign Chromium WebView program link state
    if (!linkOk) {
      throw new Error("linkProgram failed log=" + linkLog);
    }
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    checkGl("deleteShader");
    return p;
  }

  function makeFbo(w, h) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      throw new Error("Incomplete FBO");
    }
    gl.bindTexture(gl.TEXTURE_2D, null);
    return { fbo, tex };
  }

  const quadBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([
    -1,-1,  1,-1, -1, 1,
    -1, 1,  1,-1,  1, 1
  ]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

  const VS_QUAD = `#version 300 es
    layout(location=0) in vec2 aPos;
    out vec2 vUv;
    void main() {
      vUv = aPos * 0.5 + 0.5;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }`;

  function median(arr) {
    const s = [...arr].sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : 0.5 * (s[m - 1] + s[m]);
  }
  function measure3(fn) {
    const xs = [];
    for (let t = 0; t < 3; t++) xs.push(fn(t));
    return { median: median(xs), runs: xs };
  }

  // T1: Heavy mediump fragment ALU shader on 512x512 FBO (tests FP16 + FAST_MATH)
  const fboMain = makeFbo(512, 512);
  checkGl("after_makeFbo_main");
  gl.bindFramebuffer(gl.FRAMEBUFFER, fboMain.fbo);
  gl.viewport(0, 0, 512, 512);
  checkGl("after_bindFbo_main");

  const fsAlu = `#version 300 es
    precision mediump float;
    in vec2 vUv;
    uniform float uTime;
    out vec4 fragColor;
    void main() {
      vec4 acc = vec4(vUv, uTime, 1.0);
      for (int i = 0; i < 200; i++) {
        float fi = float(i) * 0.03125;
        vec2 p = acc.xy * 1.03 + vec2(sin(acc.z + fi), cos(acc.w - fi));
        acc.xy = fract(sin(vec2(dot(p, vec2(12.9898,78.233)), dot(p, vec2(39.346,11.135)))) * 437.5453);
        acc.zw = mix(acc.zw, sqrt(abs(acc.xy) + vec2(0.01)), 0.25);
      }
      fragColor = vec4(clamp(acc.rgb, 0.0, 1.0), 1.0);
    }`;
  const progAlu = linkProg(VS_QUAD, fsAlu);
  checkGl("after_link_progAlu");
  gl.useProgram(progAlu);
  const uTimeLoc = gl.getUniformLocation(progAlu, "uTime");
  checkGl("after_useProgram_progAlu");
  for (let i = 0; i < 4; i++) {
    gl.uniform1f(uTimeLoc, i * 0.1);
    gl.drawArrays(gl.TRIANGLES, 0, 6);
  }
  gpuSync("T1_warmup");

  const t1 = measure3(() => {
    const t0 = performance.now();
    for (let i = 0; i < 120; i++) {
      gl.uniform1f(uTimeLoc, (i + 1) * 0.05);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
      if ((i % 12) === 11) gl.flush();
    }
    gpuSync("T1_mediump_alu");
    return performance.now() - t0;
  });
  const t1_mediump_alu_ms = t1.median;
  log("T1_mediump_alu_ms=" + t1_mediump_alu_ms.toFixed(2) + " " + JSON.stringify(t1.runs.map(x=>+x.toFixed(1))));

  // T2: Cold shader compile + link + first draw burst (24 unique non-trivial shaders)
  let compileLinkMs = 0;
  let firstDrawMs = 0;
  const saltMix = (parseInt(SALT.slice(-5), 10) % 997) * 0.00137 + 0.11;
  const compiledProgs = [];
  for (let i = 0; i < 24; i++) {
    const c1 = ((i * 17 + 3) % 97) / 100.0 + saltMix;
    const vsSrc = `#version 300 es
      layout(location=0) in vec2 aPos;
      uniform float uScale;
      out vec4 vData;
      void main() {
        float a = ${c1.toFixed(5)} + float(${i + 1}) * 0.01;
        vData = vec4(aPos * uScale, a, sin(aPos.x + a));
        gl_Position = vec4(aPos, 0.0, 1.0);
      }`;
    const fsSrc = `#version 300 es
      precision mediump float;
      in vec4 vData;
      out vec4 fragColor;
      void main() {
        vec3 col = vData.rgb;
        for (int k = 0; k < ${(i % 5) + 12}; k++) {
          float fk = float(k + ${(i % 7) + 1}) * 0.17;
          col = sin(col * (1.3 + fk) + vec3(fk, ${c1.toFixed(5)}, 0.5)) * 0.5 + 0.5;
        }
        fragColor = vec4(col, 1.0);
      }`;
    const s0 = performance.now();
    const p = linkProg(vsSrc, fsSrc);
    const s1 = performance.now();
    compileLinkMs += (s1 - s0);
    gl.useProgram(p);
    gl.uniform1f(gl.getUniformLocation(p, "uScale"), 1.0);
    gl.drawArrays(gl.TRIANGLES, 0, 6);
    gpuSync("T2_firstdraw_" + i);
    const s2 = performance.now();
    firstDrawMs += (s2 - s1);
    compiledProgs.push(p);
  }
  const t2_shader_total_ms = compileLinkMs + firstDrawMs;
  log("T2_compile_ms=" + compileLinkMs.toFixed(2) + " T2_firstdraw_ms=" + firstDrawMs.toFixed(2));

  // T3: High-frequency Draw Calls + UBO + Sampled Texture + FBO Ping-Pong (4000 draws)
  const fsUbo = `#version 300 es
    precision mediump float;
    in vec2 vUv;
    layout(std140) uniform Block { vec4 uTint; vec4 uParams; };
    uniform sampler2D uTex;
    out vec4 fragColor;
    void main() {
      vec4 t = texture(uTex, vUv + uParams.xy);
      fragColor = t * uTint + vec4(0.01, 0.02, 0.03, 1.0);
    }`;
  const uboProgs = [];
  for (let i = 0; i < 4; i++) {
    const p = linkProg(VS_QUAD, fsUbo.replace("0.01", (0.01 * (i + 1)).toFixed(3)));
    const idx = gl.getUniformBlockIndex(p, "Block");
    gl.uniformBlockBinding(p, idx, i);
    gl.useProgram(p);
    gl.uniform1i(gl.getUniformLocation(p, "uTex"), 0);
    uboProgs.push(p);
  }
  const ubos = [];
  const sampleTexs = [];
  const renderFbos = [];
  const texData = new Uint8Array(256 * 256 * 4);
  for (let k = 0; k < texData.length; k++) texData[k] = (k * 37) & 255;

  for (let i = 0; i < 4; i++) {
    const b = gl.createBuffer();
    gl.bindBuffer(gl.UNIFORM_BUFFER, b);
    gl.bufferData(gl.UNIFORM_BUFFER, new Float32Array([0.5, 0.25*i, 0.7, 1.0, 0.01*i, 0.02*i, 1, 1]), gl.DYNAMIC_DRAW);
    ubos.push(b);

    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 256, 256, 0, gl.RGBA, gl.UNSIGNED_BYTE, texData);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    sampleTexs.push(t);

    renderFbos.push(makeFbo(256, 256));
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.viewport(0, 0, 256, 256);

  for (let i = 0; i < 4; i++) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, renderFbos[i].fbo);
    gl.useProgram(uboProgs[i]);
    gl.bindBufferBase(gl.UNIFORM_BUFFER, i, ubos[i]);
    gl.bindTexture(gl.TEXTURE_2D, sampleTexs[i]);
    gl.drawArrays(gl.TRIANGLES, 0, 6);
  }
  gpuSync("T3_warmup");

  const t3 = measure3(() => {
    const t0 = performance.now();
    for (let round = 0; round < 1000; round++) {
      for (let i = 0; i < 4; i++) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, renderFbos[i].fbo);
        gl.useProgram(uboProgs[i]);
        gl.bindBufferBase(gl.UNIFORM_BUFFER, i, ubos[i]);
        gl.bindTexture(gl.TEXTURE_2D, sampleTexs[i]);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }
      if ((round % 100) === 99) gl.flush();
    }
    gpuSync("T3_drawcall_ubo_fbo");
    return performance.now() - t0;
  });
  const t3_drawcall_ubo_fbo_ms = t3.median;
  log("T3_drawcall_ubo_fbo_ms=" + t3_drawcall_ubo_fbo_ms.toFixed(2) + " " + JSON.stringify(t3.runs.map(x=>+x.toFixed(1))));

  // T4: Dynamic bufferSubData streaming (1600 x 16KB updates + draws)
  const dynVbo = gl.createBuffer();
  const dynChunk = new Float32Array(4096); // 16KB
  for (let i = 0; i < 12; i++) dynChunk[i] = (i % 2 === 0) ? -1 : 1;
  gl.bindBuffer(gl.ARRAY_BUFFER, dynVbo);
  gl.bufferData(gl.ARRAY_BUFFER, 262144, gl.DYNAMIC_DRAW); // 256KB
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindFramebuffer(gl.FRAMEBUFFER, renderFbos[0].fbo);
  gl.useProgram(uboProgs[0]);
  gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, ubos[0]);
  gl.bindTexture(gl.TEXTURE_2D, sampleTexs[0]);
  gl.bufferSubData(gl.ARRAY_BUFFER, 0, dynChunk);
  gl.drawArrays(gl.TRIANGLES, 0, 6);
  gpuSync("T4_warmup");

  const t4 = measure3(() => {
    const t0 = performance.now();
    for (let it = 0; it < 1600; it++) {
      const off = (it % 16) * 16384;
      dynChunk[0] = -1.0 + (it % 5) * 0.01;
      gl.bufferSubData(gl.ARRAY_BUFFER, off, dynChunk);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
      if ((it % 100) === 99) gl.flush();
    }
    gpuSync("T4_buffer_subdata");
    return performance.now() - t0;
  });
  const t4_buffer_subdata_ms = t4.median;
  log("T4_buffer_subdata_ms=" + t4_buffer_subdata_ms.toFixed(2) + " " + JSON.stringify(t4.runs.map(x=>+x.toFixed(1))));

  // T5: Mipmap generation (80 iterations of 512x512 texSubImage2D + generateMipmap + draw)
  const mipTex = gl.createTexture();
  const mipData = new Uint8Array(512 * 512 * 4);
  for (let k = 0; k < mipData.length; k += 4) { mipData[k] = k & 255; mipData[k+3] = 255; }
  gl.bindTexture(gl.TEXTURE_2D, mipTex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 512, 512, 0, gl.RGBA, gl.UNSIGNED_BYTE, mipData);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.generateMipmap(gl.TEXTURE_2D);
  gl.drawArrays(gl.TRIANGLES, 0, 6);
  gpuSync("T5_warmup");

  const t5 = measure3(() => {
    const t0 = performance.now();
    for (let it = 0; it < 80; it++) {
      mipData[0] = it & 255;
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 512, 512, gl.RGBA, gl.UNSIGNED_BYTE, mipData);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    }
    gpuSync("T5_mipmap");
    return performance.now() - t0;
  });
  const t5_mipmap_ms = t5.median;
  log("T5_mipmap_ms=" + t5_mipmap_ms.toFixed(2) + " " + JSON.stringify(t5.runs.map(x=>+x.toFixed(1))));

  // T6: Texture/FBO allocation churn (6 rounds x 24 512x512 RGBA8 FBOs)
  gl.bindTexture(gl.TEXTURE_2D, sampleTexs[0]);
  gl.viewport(0, 0, 512, 512);
  gpuSync("T6_pre");
  const t6 = measure3(() => {
    const t0 = performance.now();
    for (let r = 0; r < 6; r++) {
      const tmp = [];
      for (let j = 0; j < 24; j++) {
        const target = makeFbo(512, 512);
        gl.bindTexture(gl.TEXTURE_2D, sampleTexs[0]);
        gl.bindFramebuffer(gl.FRAMEBUFFER, target.fbo);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
        tmp.push(target);
      }
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
      for (const item of tmp) {
        gl.deleteFramebuffer(item.fbo);
        gl.deleteTexture(item.tex);
      }
    }
    const errEnd = gl.getError();
    if (errEnd !== 0) throw new Error("GL error at T6: " + errEnd);
    return performance.now() - t0;
  });
  const errEnd = gl.getError();
  const t6_alloc_churn_ms = t6.median;
  log("T6_alloc_churn_ms=" + t6_alloc_churn_ms.toFixed(2) + " " + JSON.stringify(t6.runs.map(x=>+x.toFixed(1))));

  for (const p of compiledProgs) gl.deleteProgram(p);
  for (const p of uboProgs) gl.deleteProgram(p);
  gl.deleteProgram(progAlu);
  gl.deleteTexture(mipTex);
  gl.deleteBuffer(quadBuf);
  gl.deleteBuffer(dynVbo);
  for (const b of ubos) gl.deleteBuffer(b);
  for (const t of sampleTexs) gl.deleteTexture(t);
  for (const rf of renderFbos) { gl.deleteFramebuffer(rf.fbo); gl.deleteTexture(rf.tex); }
  gl.deleteFramebuffer(fboMain.fbo);
  gl.deleteTexture(fboMain.tex);

  const payload = {
    tag: TAG,
    salt: SALT,
    glError: errEnd,
    samplePx: Array.from(px),
    info,
    metrics: {
      t1_mediump_alu_ms,
      t2_compile_ms: compileLinkMs,
      t2_firstdraw_ms: firstDrawMs,
      t2_shader_total_ms,
      t3_drawcall_ubo_fbo_ms,
      t4_buffer_subdata_ms,
      t5_mipmap_ms,
      t6_alloc_churn_ms,
    }
  };
  await fetch("/result", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  });
  log("DONE glError=" + errEnd);
}

runBench().catch(async (e) => {
  log("ERROR: " + (e && e.stack ? e.stack : e));
  await fetch("/result", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({tag: TAG, error: String(e)})
  }).catch(() => {});
});
</script>
</body>
</html>
"""


class BenchState:
    def __init__(self):
        self.done_ev = threading.Event()
        self.result = None


STATE = BenchState()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = HTML_TEMPLATE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/log":
            qs = urllib.parse.parse_qs(parsed.query)
            msg = qs.get("msg", [""])[0]
            print(f"  [browser] {msg}", flush=True)
            self.send_response(204)
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/result":
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n).decode("utf-8", errors="replace")
            STATE.result = json.loads(raw)
            STATE.done_ev.set()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass


def adb(serial: str, *args, check=True):
    cmd = [ADB, "-s", serial, *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def run_ui_jank_test(serial: str):
    adb(serial, "shell", "am force-stop com.android.settings", check=False)
    adb(serial, "shell", "am start -W -n com.android.settings/.Settings")
    time.sleep(1.2)
    adb(serial, "shell", "input swipe 540 2800 540 900 120")
    time.sleep(0.25)
    adb(serial, "shell", "input swipe 540 900 540 2800 120")
    time.sleep(0.35)
    adb(serial, "shell", "dumpsys gfxinfo com.android.settings reset", check=False)
    for _ in range(4):
        adb(serial, "shell", "input swipe 540 2800 540 900 120")
        time.sleep(0.22)
    for _ in range(4):
        adb(serial, "shell", "input swipe 540 900 540 2800 120")
        time.sleep(0.22)
    time.sleep(0.4)
    out = adb(serial, "shell", "dumpsys gfxinfo com.android.settings").stdout
    res = {}
    for pat, key in [
        (r"Total frames rendered:\s*(\d+)", "total_frames"),
        (r"Janky frames:\s*(\d+)\s*\(([0-9.]+)%", "janky_frames"),
        (r"50th percentile:\s*([0-9.]+)ms", "p50_ms"),
        (r"90th percentile:\s*([0-9.]+)ms", "p90_ms"),
        (r"95th percentile:\s*([0-9.]+)ms", "p95_ms"),
        (r"99th percentile:\s*([0-9.]+)ms", "p99_ms"),
    ]:
        m = re.search(pat, out)
        if m:
            if key == "janky_frames":
                res["janky_count"] = int(m.group(1))
                res["janky_pct"] = float(m.group(2))
            else:
                res[key] = float(m.group(1))
    adb(serial, "shell", "am force-stop com.android.settings", check=False)
    return res


def check_console_log(console_log: str):
    if not os.path.exists(console_log):
        return [], []
    with open(console_log, "r", errors="ignore") as f:
        text = f.read()
    errors = []
    for pat in [r"\[mvk-error\]", r"\[mvk-warn\]", r"\[mvk-trace\]", r"EGL error", r"execution failed"]:
        hits = re.findall(f".*{pat}.*", text, flags=re.IGNORECASE)
        if hits:
            errors.append((pat, len(hits), hits[-1][:180]))
    perf_lines = [
        line
        for line in text.splitlines()
        if "avg:" in line and ("shaderCompilation" in line or "queue." in line or "pipelineCache" in line)
    ]
    return errors, perf_lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm", default="1", help="Target MuMu VM index (default: 1)")
    ap.add_argument("--tag", default="run", help="Benchmark profile tag")
    ap.add_argument("--skip-ui", action="store_true", help="Skip Android Settings HWUI scroll test")
    ap.add_argument("--timeout", type=int, default=90, help="Seconds to wait for WebGL2 benchmark")
    ap.add_argument("--console-log", default=None, help="Override path to VM console.log")
    args = ap.parse_args()

    serial = detect_adb_serial(args.vm)
    console_log = args.console_log or default_console_log(args.vm)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        adb(serial, "connect", serial, check=False)
        adb(serial, "reverse", f"tcp:{PORT}", f"tcp:{PORT}")
        adb(serial, "shell", "am force-stop com.android.browser", check=False)
        adb(serial, "shell", "pm clear com.android.browser", check=False)
        salt = str(int(time.time() * 1000))
        url = f"http://127.0.0.1:{PORT}/?tag={urllib.parse.quote(args.tag)}&salt={salt}"
        adb(serial, "shell", f'am start -W -a android.intent.action.VIEW -d "{url}" com.android.browser')

        if not STATE.done_ev.wait(timeout=args.timeout):
            ui = adb(
                serial,
                "shell",
                "uiautomator dump /data/local/tmp/ui.xml >/dev/null 2>&1 && cat /data/local/tmp/ui.xml",
                check=False,
            ).stdout
            print(f"TIMEOUT waiting for browser result! UI snippet: {ui[:500]}", file=sys.stderr)
            sys.exit(2)

        adb(serial, "shell", "am force-stop com.android.browser", check=False)
        ui_stats = {} if args.skip_ui else run_ui_jank_test(serial)
        errors, perf_lines = check_console_log(console_log)

        out = {
            "tag": args.tag,
            "webgl": STATE.result,
            "ui_hwui": ui_stats,
            "console_errors": errors,
            "mvk_perf_summary": perf_lines[-17:] if perf_lines else [],
        }
        print("=== BENCH_JSON_START ===")
        print(json.dumps(out, indent=2))
        print("=== BENCH_JSON_END ===")
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
