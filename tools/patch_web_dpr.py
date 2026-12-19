#!/usr/bin/env python3
"""网页导出后处理：注入 DPR 策略（画质档位 → 渲染倍率），并暴露
window.__setGodotDPR(v) 供运行时切换（存 localStorage，触发 resize）。

历史问题：本脚本原先强制 `Math.max(ORIGINAL, 2.0)`，不管显示器 dpr 是多少都把
画布放大到 2.0 → 1440×900 的画布被渲染成 2880×1800（4× 像素填充），Web +
Compatibility 渲染器在水面/全景天空上直接被打到十几帧。现改为：
  · 默认 1.0（原生，不放大）
  · 上限 1.5（高清档，绝不再给 2.0）
  · 可被 localStorage['godot_quality']（eco/std/hd）覆盖

幂等：已注入过（有标记注释）则整段替换为最新模板。

用法：python tools/patch_web_dpr.py <index.html 路径> [默认倍率，默认 1.0]
"""
import io
import re
import sys

MARK = "<!-- dpr-quality patched -->"
OLD_MARK = "<!-- dpr-supersample patched -->"
NODE_MARK = "<!-- dpr-quality patched -->"

TEMPLATE = """<!-- dpr-quality patched -->
<script>
(function(){
  var ORIGINAL = Number(window.devicePixelRatio) || 1;
  var DEFAULT = %s;                       // 构建期默认倍率（1.0 = 原生）
  var CAP = 1.5;                          // 硬上限：不许再往 2.0 放大
  var PRESET = { eco: 1.0, std: 1.25, hd: 1.5 };
  function pick(){
    var s = DEFAULT;
    try {
      var q = localStorage.getItem('godot_quality');
      if (q && PRESET[q] !== undefined) s = PRESET[q];
      var manual = parseFloat(localStorage.getItem('godot_dpr'));
      if (!q && manual) s = manual;        // 兼容旧键（无档位时的手动值）
    } catch(e) {}
    return Math.min(Math.max(s, 1.0), CAP);   // 允许原生 1.0，禁止超采样到 2.0
  }
  try {
    Object.defineProperty(window, 'devicePixelRatio', { get: pick, configurable: true });
  } catch(e) {}
  window.__godotDPR = pick();
  window.__setGodotDPR = function(v){
    try { localStorage.setItem('godot_dpr', String(v)); } catch(e) {}
    window.dispatchEvent(new Event('resize'));
  };
  window.__setGodotQuality = function(q){
    try { localStorage.setItem('godot_quality', String(q)); } catch(e) {}
    window.dispatchEvent(new Event('resize'));
  };
})();
</script>"""


def main() -> None:
    path = sys.argv[1]
    scale = sys.argv[2] if len(sys.argv) > 2 else "1.0"
    s = io.open(path, encoding="utf-8").read()
    # 幂等：把旧的整段（超采样版或本版）替换成最新模板
    if MARK in s or OLD_MARK in s:
        s = re.sub(r"(<!-- dpr-(?:quality|supersample) patched -->\n?<script>.*?</script>)",
                   TEMPLATE % scale, s, count=1, flags=re.S)
        io.open(path, "w", encoding="utf-8", newline="\n").write(s)
        print("dpr patch: replaced with default scale %s" % scale)
        return
    marker = "<head>"
    idx = s.find(marker)
    if idx < 0:
        print("dpr patch: <head> not found", file=sys.stderr)
        sys.exit(1)
    s = s[: idx + len(marker)] + "\n" + (TEMPLATE % scale) + s[idx + len(marker):]
    io.open(path, "w", encoding="utf-8", newline="\n").write(s)
    print("dpr patch: injected (default scale %s, cap 1.5)" % scale)


if __name__ == "__main__":
    main()
