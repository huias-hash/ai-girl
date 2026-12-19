# 游戏素材授权记录（06 6.5 授权红线）

本目录所有素材的许可必须在此登记。**授权不明的素材禁止入库。**

> **2026-09-24 批G**：前端 HTML 游戏实现层整体删除（HTML 大厅/五区外壳/四游戏
> 渲染器及其专用素材 `common/`、`games/` 与 `../vendor/` 的 PixiJS、anime.js），
> 游戏窗瘦身为纯 Godot 壳宿主。壳资源自包含，走后端 `/godot/` 挂载
> （源工程 `godot-shell-src/`，其素材授权见下方 Godot 壳节）。
> 上表相应条目随文件一并移除（历史登记见 git 历史）。
>
> **2026-10-04 回补（批G 误删）**：21点音效 5 件（card-slide-2 / card-place-1 /
> chips-stack-3 / jingles_PIZZI01 / jingles_PIZZI02）的登记被批G 误删——其壳副本
> `godot-shell-src/sfx/` 仍被 sfx.gd 在用（deal/flip/chip·push/win/lose 六键映射，
> 见 `godot-shell-src/scripts/sfx.gd:10-15`）。原登记行自 git 批G 前版本找回回补
> 如下表；批G 前源文件 `common/sfx/cards/*.ogg` 已随 HTML 层删除，现件为壳副本。

| 素材 | 来源 | 许可 |
|------|------|------|
| ../../vendor/marked.umd.js | [marked](https://marked.js.org/)（**18.0.11** UMD，npm 官方镜像 npmmirror 下载，2026-09-08，SHA256=69451c8541c9c1e7a4bf3ffc6f73c4d89633de92bfbe3e484dfe182ef8091f88） | MIT（版权声明保留于文件头） |
| ../../vendor/purify.min.js | [DOMPurify](https://github.com/cure53/DOMPurify)（**3.4.15** min dist，npm 官方镜像 npmmirror 下载，2026-09-08，SHA256=f263b05369e050fa175d4ecb9c9358eb4253602d510297adfb31df48b2f1c4d5） | **选用 Apache-2.0 分支**（MPL-2.0 OR Apache-2.0 双许可，版权声明保留于文件头） |
| ../../vendor/alpine.min.js | [Alpine.js](https://alpinejs.dev/)（**3.17.1** cdn.min.js 自动启动构建，npm 官方镜像 npmmirror 下载，2026-09-08，SHA256=b30997fc126d808b1a9b20ab3f504ded88df957818c02d6249bba3ec114eb0ec） | MIT（版权声明保留于文件头） |
| godot-shell-src/fonts/NotoSansCJKsc-Regular.otf | [Noto Sans SC 变量字体](https://github.com/google/fonts/tree/main/ofl/notosanssc)（`NotoSansSC[wght].ttf`，上游 notofonts/noto-cjk；2026-12-05 F 批替换旧静态 OTF，旧件备份于 `godot-shell-src/_trash/`） | SIL OFL 1.1 |
| godot-shell-src/fonts/NotoSerif-Rank.ttf | [Noto Serif 变量字体子集](https://github.com/google/fonts/tree/main/ofl/notoserif)（`NotoSerif[wdth,wght].ttf`，fonttools 子集到 ASCII，仅用于牌面 rank） | SIL OFL 1.1 |
| godot-shell-src/fonts/NotoSansNum.ttf | [Noto Sans 数字子集](https://github.com/google/fonts/tree/main/ofl/notosans)（`NotoSans[wdth,wght].ttf` 定 wght=400 后 fonttools 子集：仅 `0-9 . , + - %` 空格，8,060 B，保留 tnum；2026-12-06 收尾批 P1-2，用于金额/分数/计数等数值 Label） | SIL OFL 1.1 |
| godot-shell-src/sfx/m3-*.ogg（pop/burst/fall/combo1~4/ready/skill/hurt/heal 共 11 个） | [Kenney Sci-Fi Sounds](https://kenney.nl/assets/sci-fi-sounds)（Kenney，原文件 Audio/laserSmall_001、explosionCrunch_002、impactMetal_003/000、laserRetro_000~003、forceField_000/002、laserLarge_000） | CC0 |
| godot-shell-src/sfx/card-slide-2 · card-place-1 · chips-stack-3.ogg（21点 deal 发牌滑桌声 0.58s / flip 翻牌落桌声 0.69s / chip 筹码叠放·push 押注退还声 0.37s；2026-10-04 回补） | [Kenney Casino Audio](https://kenney.nl/assets/casino-audio)（Kenney Vleugels，原文件 Audio/card-slide-2.ogg、Audio/card-place-1.ogg、Audio/chips-stack-3.ogg） | CC0 |
| godot-shell-src/sfx/jingles_PIZZI02 · jingles_PIZZI01.ogg（21点 win 胜利短旋律·拨弦上行 C4→B♭4，0.96s / lose 失败低落音·拨弦下行 B♭4→C4，1.00s；2026-10-04 回补） | [Kenney Music Jingles](https://kenney.nl/assets/music-jingles)（Kenney Vleugels，原文件 Audio/Pizzicato jingles/jingles_PIZZI02.ogg、jingles_PIZZI01.ogg） | CC0 |
| godot-shell-src/sfx/pk-peg/pegset/pegdrop/counter.ogg（弹珠台 4 个） | [Kenney Impact Sounds](https://kenney.nl/assets/impact-sounds)（Kenney，原文件 Audio/impactMetal_light_002、impactPlate_heavy_003、impactWood_medium_003、impactPunch_heavy_002，2026-09-25） | CC0 |
| godot-shell-src/sfx/pk-item/slot/swallow.ogg（弹珠台 3 个） | [Kenney Interface Sounds](https://kenney.nl/assets/interface-sounds)（Kenney，原文件 Audio/confirmation_002、glass_002、error_006，2026-09-25） | CC0 |
| godot-shell-src/sfx/pk-launch/chain/settle.ogg（弹珠台 3 个） | 本项目自合成（`tools/gen_bgm.py` 同源 numpy 合成器：whoosh/上行五音琶/对比鼓点，2026-09-25） | 自制（CC0 口径，随项目分发） |
| godot-shell-src/bgm/match3.ogg（**2026-10-05 已删除**：全壳零引用孤儿——消除战斗 BGM 实际用 bgm/battle.mp3（match3.gd:195），孤件 1.6MB 曾被误打进 pck；原登记保留备查，.import sidecar 随删） | 原 games/match3/bgm.ogg（《Feel good island》，kurt，选用 CC0）的 Godot 壳副本 | CC0 |
| godot-shell-src/sfx/fs-*.ogg（钓鱼对决 17 个：cast 抛竿 / splash 落水 / bob_fake 假咬 / bite_real 真咬 / strike_hit 中钩 / miss 空竿 / reel_loop 遛鱼 / burst 炸花 / snap 断线 / escape 跑鱼 / land·card 入护 / wish 心愿鱼 / round 回合鼓点 / win·lose·draw 终局，2026-10-01 G6批6） | 本项目自合成（程序合成自产，无外部素材无外部授权：一次性脚本 tools/_gen_fs_tmp.py 跑完即删，gen_bgm.py 同源 numpy+ffmpeg libvorbis 管线） | 自制（CC0 口径，随项目分发） |
| godot-shell-src/assets/match3/gem-*.svg · avatar-her/me.svg | 本项目自制（与原 games/match3/svg 同源拷贝，供 Godot 导入） | 自制，随项目分发 |
| godot-shell-src/assets/dice/cc0/die360.png（骰子对决 G7 兜底美术：2048×2048 真 3D 骰子全角度旋转序列，单帧 128×128，22.5° 步进，透明底，象牙色+红心 1 点手绘描边风，2026-12-09） | [360 Degree Die Spritesheet](https://opengameart.org/node/148177)（原文件 `360die2048transparent.png`，430 KB） | DoubleStickDude | CC0 |
| godot-shell-src/sfx/dc-bed-01…29.ogg（骰子对决 G7 底噪床 29 条：真实双骰投掷录音，0.79~2.37s，每回合轮换；首尾 5/15ms 淡入淡出，未裁剪未变速未均衡；2026-12-09 批6） | [2 dice roll (29 throws)](https://opengameart.org/content/2-dice-roll-29-throws)（原包 `Dice sound.7z` → `dice-1.wav`…`dice-29.wav`） | RPG | CC0 |
| godot-shell-src/sfx/dc-settle-1…4.ogg（骰子对决 G7 落定层 4 条：木骰落木桌实录，0.30~1.37s；立体声下混单声道，首尾 10ms 淡入淡出，未裁剪未变速未均衡；2026-12-09 批6） | [Wooden dice on wodden table roll](https://opengameart.org/content/wooden-dice-on-wodden-table-roll)（原文件 `Holzwürfel_auf_Holztisch_1.flac`…`_4.flac`） | Wuzzy | CC0 |
| godot-shell-src/sfx/dc-thud-1…6.ogg（骰子对决 G7 低频层 6 条：50~85Hz 衰减正弦"咚"，numpy 程序合成，起音瞬态噪声+指数衰减；2026-12-09 批6） | 本项目自合成（`tools/gen_dice_audio.py`，无第三方采样） | 本项目 | 自制（CC0 口径，随项目分发） |

> **G7 骰子对决的增强层 `godot-shell-src/assets/dice/paid/` 不入库**（Parlour Dice 许可原文
> `Resell, re-license, share or redistribute the files themselves (original or modified) as an
> asset pack, template or collection, paid or free`——作为素材包再分发与公开仓库冲突）。
> 该目录被 `.gitignore` 排除，使用者按 `godot-shell-src/assets/dice/README.md` 指引
> 自行下载**免费样本**（5.4 MB，0 元）放入；兜底层 `cc0/die360.png` 随仓库分发，
> 壳侧自动回退，增强层缺失不影响玩法。
> 许可允许的部分：个人/商业使用、修改、重新着色、随编译产物分发（含上架各商店）。

## Godot 壳（godot-shell-src/bgm/）
| 文件 | 来源 | 作者 | License |
|---|---|---|---|
| battle.mp3 | https://opengameart.org/content/battle-theme-a | SketchyLogic | CC0 |
| pachinko_bgm.ogg | 本项目自合成（tools/gen_bgm.py 同源 numpy 合成器，116BPM C大调 I-vi-IV-V 8小节无缝循环，2026-09-25） | 本项目 | 自制（CC0 口径，随项目分发） |
| fishing_bgm.ogg | 本项目自合成（程序合成自产，无外部素材无外部授权：tools/_gen_fs_tmp.py 同源 numpy+ffmpeg 管线，湖畔休闲 80BPM 8小节=24.00s 整，卡林巴五声拨弦+软贝斯+慢pad+轻刷+水面环境底，2026-10-01 G6批6） | 本项目 | 自制（CC0 口径，随项目分发） |
| dice_bgm.ogg | 本项目自合成（`tools/gen_dice_audio.py` 同源 numpy 管线，96BPM Am-F-C-G 8 小节无缝循环，20.00s，2026-12-09 G7批6） | 本项目 | 自制（CC0 口径，随项目分发） |

## 第三方代码库（2026-09-05 定案）

- 表现层库放 `vendor/`，本地文件 `<script>` 引入（无打包器）；只收标准宽松许可（MIT/Apache/CC0 等，无附加条件），准入规则见 G0 §2.1b。
- 升级方式 = 手动替换文件 + 更新本表。
- 2026-09-24 批G：游戏侧 PixiJS/anime.js 随 HTML 渲染器删除；主窗 vendor（marked/DOMPurify/Alpine）不受影响，登记保留于上表。

## 引入外部素材的规则

- 仅允许 **CC0 / CC-BY**（或等效"可自由使用、可再分发"）的素材。
- 每个文件必须登记来源 URL、许可名、作者、原始文件名（游戏素材现集中于 `godot-shell-src/`）。
- CC-BY 素材须在"关于"页或素材目录内保留署名。
- 音效（P2）同样适用以上规则。
