# 骰子素材（双层：CC0 兜底 + 付费增强）

本目录分两层，**兜底层随仓库入库，增强层不入库**。

## `cc0/` — 兜底层（随仓库入库，CC0）

| 文件 | 来源 | 作者 | 许可 |
|---|---|---|---|
| `die360.png` | <https://opengameart.org/node/148177> | DoubleStickDude | CC0 |

2048×2048，单帧 128×128，22.5° 步进，透明底。真 3D 骰子全角度旋转序列
（象牙色 + 红色 1 点心，手绘描边风）。**任何 clone 本仓库的人都能直接跑。**

## `paid/` — 增强层（不入库，.gitignore 已排除）

| 包 | 来源 | 作者 | 许可 | 价格 |
|---|---|---|---|---|
| Parlour Dice – Free Sample | <https://pangamanstudios.itch.io/parlour-dice> | Jean Swiegers（pangaman_za） | 自有许可 v1.0（见下） | **免费**（页面 `Download demo` → 5.4 MB） |

**本项目用的是免费样本，不是 $5.99 的完整包。** 样本已含本桌所需的全部内容
（ivory 皮肤 d6 点数骰 + 全部滚动动画 + vector/pixel 两套）；完整包多出的 7 种皮肤与
d4/d8/d10/d100/d12 等面体，本桌一个都用不上。

已提取入库的实际内容（60 文件，只取 `d6pip_*`，d20 未取）：

```
paid/
  dice/ivory/png_64|png_128|png_256/d6pip_1..6.png   静态结果面（256 版 256×256，带透视真 3D）
  dice/ivory/svg/d6pip_1..6.svg                      矢量源
  rolls/ivory/d6pip_1..6_roll.png                    16 帧滚动条带，2048×128（单帧 128）
  pixel/dice/ivory/1x|2x|4x/d6pip_1..6.png           像素风结果面（4x 为 256×256）
  pixel/rolls/ivory/1x|2x/d6pip_1..6_roll.png        像素风滚动条带，2048×128
```

**滚动条带是核心价值**：16 帧真 3D 翻滚（低多边形 + 柔和阴影 + 底部接触阴影），
逐帧收束，**末帧与对应结果精灵像素级一致**。24 fps 下一次滚动 0.67 s。
引擎决定点数 → 壳播 `d6pip_N_roll.png` → 精确停在 N 点，不需要物理模拟、不需要插值。

### 许可原文（2026-12-09 读自包内 `LICENSE.txt`，v1.0）

> By purchasing or downloading this pack you may:
>   - Use the dice, roll animations, overlays, felt textures, spritesheets and Godot demo code
>     in any number of your own commercial or non-commercial projects: games (dice games,
>     roguelikes, TTRPG tools, board and party games), web games, apps, prototypes, game jams,
>     videos and streams.
>   - Modify, recolour, crop, combine or re-scale them as you like.
>   - Ship them inside your compiled / packaged project, including games sold on Steam,
>     itch.io, the App Store, Google Play or any other store.
>   - Use them in printed rules or components of YOUR OWN physical game.
> Credit is appreciated but not required.
>
> You may NOT:
>   - Resell, re-license, share or redistribute the files themselves (original or modified)
>     as an asset pack, template or collection, paid or free, on any marketplace or website.
>   - Sell the designs on their own as stickers, prints, print-on-demand or 3D-printed products.
>   - Claim the files as your own original artwork for sale as assets.
>   - Use the files as a dataset for training or fine-tuning AI / machine-learning models.
>
> Team use: one purchase covers a team working on the same project.
> **The free sample is covered by this same license.**

第三方声明（包内原文）：矢量骰子上的数字取自 SIL OFL 1.1 字体 Oswald 的字形轮廓转路径，
包内不含字体文件；像素骰子用自制点阵数字。素材由 Python 脚本从真实多面体几何生成，
**未使用图像生成 AI**。

**因此本仓库不收录该包文件**（`redistribute the files themselves ... as an asset pack`
与公开仓库冲突），但**随编译产物分发、个人使用、修改、重新着色全部合规**。

### 想要增强层的人怎么做

1. 打开 <https://pangamanstudios.itch.io/parlour-dice> → `Download demo` 区域 →
   `Parlour Dice – Free Sample`（5.4 MB，**0 元**，无需付款）
2. 解压后把 `ParlourDice/` 下的 `d6pip_*` 提取到本目录 `paid/`，保持上表结构
   （样本内的 `d20_*` 不需要）
3. 无需改代码——壳按 §加载规则自动探测

### 加载规则（壳侧，见 G7 详设 §7）

按优先级探测，**每一级都必须能独立跑通**（Godot 引用缺失文件会报错，不是静默跳过，
所以探测必须在 `load()` 之前做）：

1. `paid/rolls/ivory/d6pip_{1..6}_roll.png` 齐备 → **增强层**：播 16 帧滚动条带，
   末帧即结果面（末帧与结果精灵像素级一致，可直接停在末帧不用换图）
2. 否则 `cc0/die360.png` 存在 → **兜底层**：22.5° 步进旋转序列插值出翻滚，停到目标面
3. 两者皆缺 → 文字占位（数字 + 色块），不白屏、不裂图，玩法不受影响

**两级接口一致**：都是 `play_roll(target_value: int) -> void`，壳侧只认点数，不认画法。
增强层与兜底层可任意单独存在，不需要同时就位。

### 配色注意

增强层免费样本**只有 ivory 一个皮肤**（完整包另有 obsidian/ruby/sapphire/emerald/
amethyst/gold/steel 7 色，付费）。因此「红骰=行动点 / 白骰=策略骰」的原始配色映射
不再成立——壳侧用 `modulate` 着色区分：

- 行动点骰（双方各一颗，红骰）：染暖红
- 你的策略骰：保持象牙本色
- 她的策略骰：染冷调（蓝紫）或降饱和

着色只改 `modulate`，不动素材文件，许可允许（`recolour ... as you like`）。

## 授权红线

- 兜底层只收 CC0 / CC-BY（或等效可再分发许可），每件在
  `electron/renderer/game/assets/LICENSE.md` 登记来源 URL、许可、作者、原始文件名。
- 增强层目录内容**永不入库**（`.gitignore` 排除），因此不受上述再分发约束，
  但**使用者自行承担其许可责任**。
