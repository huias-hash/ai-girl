// 视觉稿几何提取（页面侧脚本）—— Godot UI 誊抄流程第 1 步
// 用法：在浏览器里加载视觉稿 HTML 后，把本文件全文作为 JS 执行（控制台粘贴，
// 或浏览器自动化 evaluate）。输出 JSON：各语义块相对 .artboard 左上角的 [x, y, w, h]。
// 第 2 步：把输出交给 tools/rects_to_gd.py 生成 godot-shell-src/scripts/layout/<场景>_layout.gd。
// 约定：新视觉稿的语义块用稳定的 class 选择器维护在下方 SELS 里，一稿一份清单；
// 其他稿可在页面上先设 window.MOCKUP_SELS = {key: selector, ...} 覆盖默认清单。
// 本文件是"表达式"形式（IIFE），可直接作为浏览器自动化 evaluate 的参数整段执行。
(function () {
	const SELS = window.MOCKUP_SELS || {
		topbar: ".artboard .topbar",
		hud_her: ".artboard .col-her .hud",
		board_her: ".artboard .col-her .board",
		grid_her: ".artboard .col-her .grid",
		turn: ".artboard .col-mid .turn",
		feed: ".artboard .col-mid .feed",
		mstats: ".artboard .col-mid .mstats",
		board_you: ".artboard .col-you .board",
		grid_you: ".artboard .col-you .grid",
		hud_you: ".artboard .col-you .hud",
		action: ".artboard .action",
		chatline: ".artboard .chatline",
		cell: ".artboard .col-you .grid .cell",
	};
	const base = document.querySelector(".artboard").getBoundingClientRect();
	const out = {};
	for (const [k, sel] of Object.entries(SELS)) {
		const el = document.querySelector(sel);
		if (!el) { out[k] = null; continue; }
		const r = el.getBoundingClientRect();
		out[k] = [+(r.left - base.left).toFixed(1), +(r.top - base.top).toFixed(1),
			+r.width.toFixed(1), +r.height.toFixed(1)];
	}
	out._meta = { artboard: [base.width, base.height], source: location.pathname.split("/").pop() };
	return out;
})()
