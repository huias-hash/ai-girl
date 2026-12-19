#!/usr/bin/env bash
# 消除战斗 Godot 网页导出（钉死 4.7.2 绝对路径，不经 scoop current 指针——
# 防其他项目升级 godot 版本时本管线被动切换）
set -e
GODOT="${GODOT_BIN:-godot}"
OUT="../electron/renderer/game/godot-match3/index.html"
"$GODOT" --headless --path . --import
"$GODOT" --headless --path . --export-release "Web" "$OUT"
echo "BUILD OK -> $OUT"
