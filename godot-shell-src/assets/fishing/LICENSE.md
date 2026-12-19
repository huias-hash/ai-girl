# 钓鱼素材许可登记（assets/fishing/）

本目录全部素材均可商用、无附加条件。逐项来源 / 作者 / 许可 / 原始地址如下；
P7（2026-12-13）新增外部资源时按此格式续写，不入库来源不明的素材。

---

## 1. 低模鱼 / 栈桥 / 船 / 钓竿 / 饵 —— `models/*.fbx`（52 个）

```
LowPoly Models by @Quaternius (https://www.patreon.com/quaternius)
License: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication
https://creativecommons.org/publicdomain/zero/1.0/
来源包：Blends-20261213T011446Z-1-001.zip / FBX-20261213T011447Z-1-001.zip / OBJ-20261213T011449Z-1-001.zip
入库范围：assets/fishing/models/*.fbx（52 个模型）
```

- 作者：Quaternius（https://quaternius.com）
- 许可：CC0 1.0（公有领域奉献，无需署名）
- 原始地址：https://quaternius.com/packs/lowpolyfishes.html
- 入库范围：52 个 FBX（鱼 35 / 栈桥 4 / 船 1 / 钓竿 5 / 拟饵 6 / 蚯蚓 1），保留 PascalCase 原名

---

## 2. 自然植被 / 岩石 —— `nature/*.gltf|.bin|.png`（24 个模型，P7）

- 作者：Quaternius（https://quaternius.com）
- 许可：CC0 1.0 Universal Public Domain Dedication
  https://creativecommons.org/publicdomain/zero/1.0/
- 来源包：**Quaternius Stylized Nature MegaKit — 标准免费版**（68/116 个模型，CC0）
  包内许可原文：`nature/License_Quaternius.txt`（Model License 段为 CC0 1.0）
- 原始地址：https://quaternius.com/packs/stylizednaturemegakit.html
- 入库范围（24 个，挑高价值项，不是整套 68 个）：
  - 树：`CommonTree_1/_2/_4`、`TwistedTree_1`、`DeadTree_1/_3`、`Pine_1/_2/_4`
  - 灌木：`Bush_Common`、`Bush_Common_Flowers`
  - 地被：`Grass_Common_Tall`、`Grass_Wispy_Tall`、`Fern_1`、`Plant_1_Big`、`Flower_3_Group`、`Clover_1`
  - 岩石：`Rock_Medium_1/_2`、`Pebble_Round_1`、`Pebble_Square_1`、`RockPath_Round_Thin`
  - 蘑菇：`Mushroom_Common`、`Mushroom_Laetiporus`
  - 共享贴图：`Bark_*`、`Leaves*`、`Leaf_Pine_C`、`Grass`、`Flowers`、`Mushrooms`、`Rocks_Diffuse`、`PathRocks_Diffuse`（glTF 引用，原样保留）

---

## 3. 水面 PBR —— `textures/water/`（P7）

- 作者：**Render a House**
- 名称：Clear Pool Water Ripples（procedurally authored seamless PBR material，无第三方贴图）
- 许可：**CC0 1.0 Universal dedication**（"free for commercial use, no attribution required"）
  https://creativecommons.org/publicdomain/zero/1.0/
- 原始地址：https://renderahouse.com/（Clear Pool Water Ripples 2K PBR）
- 规格：`water-color.jpg`（sRGB）、`water-normal.png`（OpenGL +Y，Non-Color）、
  `water-roughness.jpg`（Non-Color，白=粗糙）；均为 2048²，1 UV tile = 2 m
- 入库范围：三张贴图，按上述规格使用（normal 不翻绿通道，roughness 不是光泽图）

---

## 4. 草地 PBR —— `textures/ground/`（P7）

- 作者：**Poly Haven**（https://polyhaven.com）
- 资产：Grass Ground（diffuse / normal GL / roughness，2K）
- 许可：**CC0 1.0**（https://polyhaven.com/license）
- 原始地址：https://polyhaven.com/a/grass_ground
- 入库范围：三张 2048² 贴图，用于远岸地面与湖床（湖床靠 albedo 压暗复用同一套）

---

## 5. 全景天空 —— `sky/lakeside_dawn_2k.hdr`（P7）

- 作者：**Poly Haven**（Greg Zaal 等贡献者，见资产页署名）
- 资产：Lakeside Dawn（2K HDR 全景）
- 许可：**CC0 1.0**（https://polyhaven.com/license）
- 原始地址：https://polyhaven.com/a/lakeside_dawn
- 用途：`PanoramaSkyMaterial` 全景天空 + 环境光（天际线、远山与云层来自实拍全景）

---

## 6. UI 线性图标 —— `ui/icons/*.svg`（P7，23 个）

- 作者：**Lucide**（https://lucide.dev）
- 许可：**ISC License**（https://lucide.dev/license）
  ```
  ISC License
  Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of
  Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.
  Permission to use, copy, modify, and/or distribute this software for any purpose with
  or without fee is hereby granted, provided that the above copyright notice and this
  permission notice appear in all copies.
  THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES ...
  ```
- 原始地址：https://github.com/lucide-icons/lucide/tree/main/icons
- 入库范围：`fish / book-open / briefcase / package / coins / volume-2 / settings / log-out /
  share-2 / x / trophy / scale / sparkles / sun / moon / mountain / wind / cloud / anchor /
  map-pin / trees / chevron-left / arrow-up-right`
- 本地改动（仅这两处，属许可允许的修改）：`stroke="currentColor"` → `stroke="#ffffff"`
  （颜色只由 `GameIcon` 的 tint 决定，仍只用 UIKit 令牌）、`stroke-width="2"` → `1.7`
  （对齐 HIG 1.5/24 视口线宽）。图标字体仍然禁用：这是贴图，不是字体。

---

## 7. 界面音效 —— `sfx/ui-click.ogg` / `ui-back.ogg` / `ui-confirm.ogg`（P7）

- 作者：**Kenney**（https://kenney.nl）
- 来源包：**Interface Sounds 1.0**（CC0）
- 许可：Creative Commons Zero（CC0 1.0），包内 `License.txt` 原文：
  "This content is free to use in personal, educational and commercial projects."
  https://creativecommons.org/publicdomain/zero/1.0/
- 原始地址：https://kenney.nl/assets/interface-sounds
- 入库范围：`Audio/click_002.ogg` → `ui-click.ogg`、`Audio/back_001.ogg` → `ui-back.ogg`、
  `Audio/confirmation_001.ogg` → `ui-confirm.ogg`（原样转存，未改音频）

---

## 未入库（仅备选，避免无谓增大 pck）

部分备选素材（UI Pack、Game Icons、额外的低模自然素材、第二套全景天空与参考缩略图）未随仓库分发，仅用于本地比对筛选；需要时再按本格式补登记。
