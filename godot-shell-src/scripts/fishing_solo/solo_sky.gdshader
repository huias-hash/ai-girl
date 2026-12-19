shader_type sky;
// 独自垂钓 · 全景天空（P7/P8）：采样 lakeside_dawn_2k.hdr（Poly Haven CC0），
// 做三件 PanoramaSkyMaterial 做不到的事：
//   ① 水平旋转 yaw（挑一段"开阔水面 + 远山"朝向镜头，避开原图地平线的密林剪影）
//   ② 地平线附近按 haze_band 融进雾色（远水/远岸与天空不出现硬边或脏棕带）
//   ③ 整幅亮度 bright / 冷热 tint 由钓场调（旧日深潭压暗偏紫、远海提亮）
// 兼容性渲染器（Compatibility）可用：只做一次 equirect 采样，不做光线步进。

uniform sampler2D pan : source_color, filter_linear, repeat_enable;
uniform float yaw = 0.0;                       // 弧度；0 = 原图朝向
uniform vec3 haze_color : source_color = vec3(0.83, 0.89, 0.92);
uniform float haze_band = 0.16;                // 弧度；地平线上下这么宽的带子吃雾
uniform float haze_amount : hint_range(0.0, 1.0) = 0.46;
uniform float bright = 1.0;
uniform vec3 tint : source_color = vec3(1.0, 1.0, 1.0);

void sky() {
	vec3 d = normalize(EYEDIR);
	float a = atan(d.x, d.z) + yaw;
	float e = asin(clamp(d.y, -1.0, 1.0));
	vec2 uv = vec2(a / 6.2831853 + 0.5, 0.5 - e / 3.14159265);
	vec3 c = texture(pan, uv).rgb * bright * tint;
	float k = smoothstep(haze_band, 0.0, abs(e));
	c = mix(c, haze_color, clamp(k * haze_amount, 0.0, 1.0));
	COLOR = c;
}
