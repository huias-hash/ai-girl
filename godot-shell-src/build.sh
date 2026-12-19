#!/usr/bin/env bash
# Godot 游戏壳 v0.1 网页导出（nothreads）：钉死 4.7.2 绝对路径，不经 scoop current
# 指针——防其他项目升级 godot 版本时本管线被动切换。
# 产物：../electron/renderer/game/godot/shell/index.html（+ .wasm/.pck）
# 路径必须与 backend/app/composition.py 挂载点一致（game/godot → /godot，
# 访问 http://127.0.0.1:8765/godot/shell/index.html）；godot-shell/ 是旧产物目录已废弃。
set -e
GODOT="${GODOT_BIN:-godot}"
OUT="../electron/renderer/game/godot/shell/index.html"
cd "$(dirname "$0")"
"$GODOT" --headless --path . --import
"$GODOT" --headless --path . --export-release "Web" "$OUT"
python ../tools/patch_web_dpr.py "$OUT" 1.0   # 默认原生 1.0、上限 1.5（原来强制 2.0 = 4× 像素填充，正是「卡」的主因）
echo "BUILD OK -> $OUT"
