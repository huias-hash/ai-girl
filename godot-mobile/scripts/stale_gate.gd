class_name StaleGate
extends RefCounted

## 别桌残局占着游戏单例（GameService 一个进程同时只装一局）时的桌内出口。
## 原先四桌对该快照要么静默不渲染（21点）、要么提示"回大厅处理"（卡战/消除/弹珠）
## ——2026-10-01 用户定案：在当局游戏里直接给放弃，不让用户绕回原桌点点点。
## 本类只出判别文案；各桌用既有横幅/提示位 + 既有"放弃"按钮（二次确认，
## game_abandon 退还该局押注）接线，零新几何、不动视觉稿。放弃后的空外壳快照
## 回到本桌时，各桌既有"无对局自动开局"流程自然接手。

const GAME_DISPLAY := {
	"blackjack": "21点",
	"cardbattle": "卡牌战斗",
	"match3": "消除战斗",
	"pachinko": "弹珠对决",
	"fishing": "钓鱼对决",
	"dice": "骰子对决",
}


## 「弹珠对决」残局未结束
static func describe(s: Dictionary) -> String:
	var gt := str(s.get("game_type", ""))
	return "「%s」残局未结束" % str(GAME_DISPLAY.get(gt, gt))


## 点「放弃」退还押注，本桌随即自动开局
static func hint() -> String:
	return "点「放弃」退还该局押注，本桌随即自动开局"
