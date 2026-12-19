extends Node
## Quality —— 画质档位单例（P9 性能收口）。
##
## 只控三样东西，别让它长成第二个设置系统：
##   ① 渲染倍率（dpr）：网页侧由 index.html 的注入脚本读同一个 localStorage 键
##      'godot_quality'（eco=1.0 / std=1.25 / hd=1.5，硬上限 1.5，绝不给 2.0）
##   ② 3D SubViewport 缩放 scaling_3d_scale（0.80 / 0.85 / 1.0）——UI 仍 1:1，文字不糊
##   ③ 场景降级开关：省电档不画全景天空（纯色背景），粒子上限减半
##
## 默认 std（标准）：批 3（2026-12-17 实测）三档在本机都远超 60fps（关 vsync 原始帧时间
## eco 1.30ms / std 1.15ms / hd 1.08ms，见交底文档 §4 回写），eco 的 3D 0.60 肉眼发糊是
## 用户体感第一问题 → 默认切 std，eco 的 3D 缩放提到 0.80（仍不画全景天空、粒子上限减半）。
## 用户可在顶栏「设置」里循环切换。

signal changed

const PRESETS := {
	"eco": {"label": "省电", "dpr": 1.0, "s3d": 0.80, "sky": false, "parts": 12},
	"std": {"label": "标准", "dpr": 1.25, "s3d": 0.85, "sky": true, "parts": 24},
	"hd": {"label": "高清", "dpr": 1.5, "s3d": 1.0, "sky": true, "parts": 24},
}
const ORDER := ["eco", "std", "hd"]

var level := "std"


func _ready() -> void:
	var saved := ""
	if OS.has_feature("web"):
		saved = str(JavaScriptBridge.eval("(localStorage.getItem('godot_quality')||'')", true))
	if PRESETS.has(saved):
		level = saved
	apply()


func preset() -> Dictionary:
	return PRESETS[level]


func label() -> String:
	return PRESETS[level]["label"]


func scale_3d() -> float:
	return PRESETS[level]["s3d"]


func sky_on() -> bool:
	return PRESETS[level]["sky"]


func particle_cap() -> int:
	return PRESETS[level]["parts"]


func cycle() -> void:
	level = ORDER[(ORDER.find(level) + 1) % ORDER.size()]
	apply()


func set_level(lv: String) -> void:
	if PRESETS.has(lv):
		level = lv
		apply()


## 把档位同步给浏览器（dpr 由 JS 侧 getter 生效）并通知场景重配
func apply() -> void:
	if OS.has_feature("web"):
		JavaScriptBridge.eval(
				"window.__setGodotQuality && window.__setGodotQuality('%s')" % level, true)
	changed.emit()
