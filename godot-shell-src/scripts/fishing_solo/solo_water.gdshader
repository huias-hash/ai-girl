shader_type spatial;
render_mode blend_mix, depth_draw_always, cull_back, specular_schlick_ggx;
// 独自垂钓 · 水面（P7 真实贴图版）：
//   贴图驱动：只采样 1 张 water-normal.png + 1 层 UV 滚动（2026-12-13 性能降配，roughness 常数化）
//   （Render a House「Clear Pool Water Ripples」CC0，1 tile = 2m，normal 为 OpenGL +Y）
//   菲涅尔混天空色 / 接触泡沫（栈桥柱、浮漂周围，由 solo_world3d.gd 注入 3 个点）/ alpha 0.88 见鱼影
// 兼容性渲染器（Compatibility）可用；钓场换色仍走 set_shader_parameter 的 *_color 系列，接口不变。

uniform vec4 shallow_color : source_color = vec4(0.180, 0.353, 0.322, 1.0);
uniform vec4 deep_color : source_color = vec4(0.055, 0.133, 0.149, 1.0);
uniform vec4 sky_color : source_color = vec4(0.760, 0.850, 0.880, 1.0);
uniform vec4 foam_color : source_color = vec4(0.920, 0.970, 0.960, 1.0);
uniform float alpha : hint_range(0.0, 1.0) = 0.88;
uniform float wave_speed = 0.55;
uniform float wave_scale = 1.0;
// 素材原始 1 UV tile = 2 m，但 2m 铺在 90m 湖面上纹路过密像噪点，按 5.5m 铺；水面按世界坐标取 UV
uniform float tile_meters = 5.5;
uniform sampler2D normal_a : hint_normal, filter_linear_mipmap, repeat_enable;



// 接触泡沫点：xy=世界坐标 xz，z=半径，w=强度（0 = 关闭）
uniform vec4 foam_a = vec4(0.0, 0.0, 0.55, 1.0);
uniform vec4 foam_b = vec4(0.0, 0.0, 0.55, 1.0);
uniform vec4 foam_c = vec4(0.0, 0.0, 0.55, 1.0);

// 一圈接触泡沫：越靠中心越白，外侧 1.6 倍半径衰减到 0；用滚动噪声打断成碎沫
float contact_foam(vec2 p, vec4 pt, vec3 noise_tex) {
	float strength = pt.w;
	if (strength <= 0.001) {
		return 0.0;
	}
	float d = distance(p, pt.xy);
	float r = max(pt.z, 0.05);
	float ring = smoothstep(r * 1.2, r * 0.5, d);
	float break_up = 0.55 + 0.45 * noise_tex.x;
	return ring * strength * break_up;
}

void vertex() {
	// 大尺度涌浪（顶点级，只做轮廓起伏，细节全在 normal 贴图）
	float h = sin(VERTEX.x * 0.62 + TIME * 0.9) * 0.018
			+ sin(VERTEX.z * 0.47 - TIME * 0.74) * 0.022
			+ sin((VERTEX.x + VERTEX.z) * 0.31 + TIME * 0.5) * 0.012;
	VERTEX.y += h * wave_scale;
}

void fragment() {
	vec2 wp = (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).xz;
	float t = TIME * wave_speed;

	// 性能（godot-web-perf §6）：只采样 1 张 normal map + 1 层 UV 滚动，不再叠第二层
	vec2 uv_a = wp / tile_meters + vec2(t * 0.011, t * 0.007);
	vec3 na = texture(normal_a, uv_a).xyz * 2.0 - 1.0;
	vec2 slope = na.xy * 0.78;
	// 一点点长波，让远处不呈现规则网格
	slope += vec2(sin(wp.x * 0.55 + t * 0.8), cos(wp.y * 0.42 - t * 0.6)) * 0.04;
	float far = smoothstep(4.0, 42.0, length(wp));
	slope *= wave_scale * mix(1.0, 0.24, far);
	NORMAL_MAP = normalize(vec3(slope, 1.0));
	NORMAL_MAP_DEPTH = 1.0;

	// 远近：靠镜头浅、向远处深（配合雾过渡到天际线）
	float depth_k = clamp(length(wp) / 30.0, 0.0, 1.0);
	vec3 base = mix(shallow_color.rgb, deep_color.rgb, depth_k);




	// 菲涅尔：近处透（看得到水下鱼影），远处反天空
	float fres = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 4.0);
	vec3 col = mix(base, sky_color.rgb, clamp(fres, 0.0, 1.0) * 0.62 + 0.04);

	// 接触泡沫（栈桥柱 / 浮漂 / 岸边）——噪声取样复用同一张 normal 通道
	float foam = contact_foam(wp, foam_a, na)
			+ contact_foam(wp, foam_b, na)
			+ contact_foam(wp, foam_c, na);
	// 碎浪尖（法线斜率大的地方冒一点白）
	foam += smoothstep(0.85, 1.5, length(slope)) * 0.10;
	foam = clamp(foam, 0.0, 0.85);

	// 性能：不再采样粗糙度/色斑贴图，常数化（近处 0.16 → 远处 0.30）
	ROUGHNESS = clamp(0.16 + far * 0.14, 0.10, 0.44);
	SPECULAR = 0.30;
	METALLIC = 0.0;

	ALBEDO = mix(col, foam_color.rgb, foam);
	ALPHA = clamp(mix(alpha, 1.0, foam * 0.6), 0.0, 1.0);
}
