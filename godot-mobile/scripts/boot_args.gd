## 启动参数统一解析（G2，2026-12-09）。
## Android AAR 下 OS.has_feature("web") 为 false，location.search / localStorage 全失效，
## 改从 GodotHost 注入的 cmdline user args（--key=value）读。桌面/web 行为一字不动。
class_name BootArgs

static func arg(key: String, default: String = "") -> String:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--" + key + "="):
			return a.substr(key.length() + 3)
	return default
