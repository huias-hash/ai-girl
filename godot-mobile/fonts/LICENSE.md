# 游戏壳字体授权登记（godot-shell-src/fonts/）

本目录字体均为 **SIL Open Font License 1.1（OFL 1.1）**，允许嵌入/随项目分发。
OFL 全文：https://openfontlicense.org/ （OFL 1.1 文本以各字体仓库随附 `OFL.txt` 为准）。
登记日期：2026-12-05（F 批：字体补齐）。

| 文件 | 字体 | 来源仓库 / 文件 | 许可 | 备注 |
|------|------|------------------|------|------|
| `NotoSansCJKsc-Regular.otf` | Noto Sans SC（变量字体，wght 100–900，文件内默认实例置 400） | [google/fonts · ofl/notosanssc](https://github.com/google/fonts/tree/main/ofl/notosanssc)（`NotoSansSC[wght].ttf`，上游 [notofonts/noto-cjk](https://github.com/notofonts/noto-cjk)） | SIL OFL 1.1 | F 批替换旧静态 `NotoSansCJKsc-Regular.otf`（16.44MB 全字符 OTF）；旧件软备份于 `godot-shell-src/_trash/NotoSansCJKsc-Regular.otf.bak_20261205`。文件名沿用旧路径以兼容 `main.gd` 既有常量，实际内容为 TTF 变量字体。 |
| `NotoSerif-Rank.ttf` | Noto Serif（变量字体子集，仅 ASCII；保留 wght/wdth 轴与 tnum/lnum 等数字特性） | [google/fonts · ofl/notoserif](https://github.com/google/fonts/tree/main/ofl/notoserif)（`NotoSerif[wdth,wght].ttf`） | SIL OFL 1.1 | 仅用于牌面 rank 拉丁数字/字母（§7.3 22px / 600）；子集工具 fonttools，未改动字形设计。 |
| `NotoSansNum.ttf` | Noto Sans（拉丁数字子集：`0-9 . , + - %` 与空格，8,060 B；wght=400 静态实例，保留 tnum/lnum/zero/kern/case 特性） | [google/fonts · ofl/notosans](https://github.com/google/fonts/tree/main/ofl/notosans)（`NotoSans[wdth,wght].ttf`，2,049,096 B） | SIL OFL 1.1 | 2026-12-06 收尾批 P1-2：金额/分数/计数等数值 Label 专用（`UIKit.num_font()`，tnum 常开 + `fallbacks=[font()]`）。子集工具 fonttools（`varLib.instancer` 定 wght=400 → `subset`），未改动字形设计；上游可变字体不随仓库分发。 |

## 历史登记

- 旧版 `NotoSansCJKsc-Regular.otf`（静态全字符 OTF，Noto Sans CJK SC）：同源于 notofonts/noto-cjk，SIL OFL 1.1；2026-12-05 F 批被上述变量字体替换，原件未删除，见 `_trash/` 备份。

## 规则

- 新增字体必须先确认许可为宽松许可（OFL / MIT / Apache-2.0 / CC0 等），禁止带附加条件的字体入库。
- 每个字体在此登记来源 URL、许可名、原始文件名；OFL 要求保留版权与许可声明（随仓库 `OFL.txt` 副本）。
