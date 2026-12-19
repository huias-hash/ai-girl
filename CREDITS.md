# 第三方素材与开源组件署名（Credits）

本项目在部分功能中使用了下列开源软件、字体、音效、3D 模型与贴图。感谢原作者的无私分享。各条目均按其许可使用；原始登记与许可原文见文末列出的目录内文件。

## 素材

### 音频

| 素材 | 作者 | 许可 | 来源 |
| --- | --- | --- | --- |
| 21 点/弹珠台/界面音效（Casino Audio、Music Jingles、Sci-Fi Sounds、Impact Sounds、Interface Sounds 中的选用片段） | Kenney（Kenney Vleugels） | CC0 1.0 | https://kenney.nl/assets |
| `godot-shell-src/bgm/battle.mp3`（Battle Theme A） | SketchyLogic | CC0 1.0 | https://opengameart.org/content/battle-theme-a |
| 骰子兜底精灵表 `dice/cc0/die360.png`（360 Degree Die Spritesheet） | DoubleStickDude | CC0 1.0 | https://opengameart.org/node/148177 |
| 骰子投掷底噪 `sfx/dc-bed-01…29.ogg`（2 dice roll (29 throws)） | RPG | CC0 1.0 | https://opengameart.org/content/2-dice-roll-29-throws |
| 骰子落定音 `sfx/dc-settle-1…4.ogg`（Wooden dice on wodden table roll） | Wuzzy | CC0 1.0 | https://opengameart.org/content/wooden-dice-on-wodden-table-roll |
| `fishing_bgm.ogg`、`pachinko_bgm.ogg`、`dice_bgm.ogg`、`fs-*.ogg`、`pk-launch/chain/settle.ogg`、`dc-thud-1…6.ogg` 等 | 本项目自制 | 随项目分发（CC0 口径） | 仓库内 `tools/gen_bgm.py`、`tools/gen_dice_audio.py` 等 |

### 3D 模型、贴图、天空与图标

| 素材 | 作者 | 许可 | 来源 |
| --- | --- | --- | --- |
| LowPoly Fishes 等 52 个低模（`godot-shell-src/assets/fishing/models/`） | Quaternius | CC0 1.0 | https://quaternius.com/packs/lowpolyfishes.html |
| Stylized Nature MegaKit 标准免费版（`assets/fishing/nature/`） | Quaternius | CC0 1.0 | https://quaternius.com/packs/stylizednaturemegakit.html |
| Clear Pool Water Ripples 水面 PBR 贴图（`assets/fishing/textures/water/`） | Render a House | CC0 1.0 | https://renderahouse.com/ |
| Grass Ground 2K PBR 贴图（`assets/fishing/textures/ground/`） | Poly Haven | CC0 1.0 | https://polyhaven.com/a/grass_ground |
| Lakeside Dawn 2K 全景天空（`assets/fishing/sky/lakeside_dawn_2k.hdr`） | Poly Haven 及贡献者 | CC0 1.0 | https://polyhaven.com/a/lakeside_dawn |
| 23 个线性 UI 图标（`assets/fishing/ui/icons/`） | Lucide（含 Feather 部分） | ISC License；Feather 部分为 MIT（© Cole Bemis 2013-2022；© Lucide Contributors 2022） | https://lucide.dev · https://github.com/lucide-icons/lucide |
| 钓鱼手部素材（`assets/fishing/hands/`） | WRAD ARMS | CC0 1.0 | 见 `godot-shell-src/assets/fishing/hands/License_WRAD_ARMS.txt` |

### 字体

| 字体 | 作者 / 来源 | 许可 |
| --- | --- | --- |
| Noto Sans SC、Noto Serif、Noto Sans（含子集） | Google / notofonts（`google/fonts`） | SIL Open Font License 1.1 |

OFL 1.1 要求保留版权与许可声明，详见 `godot-shell-src/fonts/LICENSE.md` 与 `godot-mobile/fonts/LICENSE.md`。

### 付费增强素材（不随仓库分发）

- **Parlour Dice – Free Sample**（作者 Jean Swiegers / pangaman_za，https://pangamanstudios.itch.io/parlour-dice ）：其许可允许随编译后的项目分发，但禁止将素材文件本身作为素材包再分发。因此 `godot-shell-src/assets/dice/paid/` 与 `godot-mobile/assets/dice/paid/` **不纳入本仓库**；仓库只保留 CC0 兜底层 `dice/cc0/`，缺失增强层时游戏自动回退，不影响运行。详见两份 `assets/dice/README.md`。

## 开源软件

| 组件 | 许可 | 项目地址 |
| --- | --- | --- |
| Electron、electron-builder | MIT | https://github.com/electron/electron · https://github.com/electron-userland/electron-builder |
| ws | MIT | https://github.com/websockets/ws |
| Godot Engine | MIT | https://godotengine.org/ |
| FastAPI、Starlette、Pydantic | MIT | https://github.com/fastapi/fastapi |
| Uvicorn | BSD-3-Clause | https://github.com/encode/uvicorn |
| HTTPX | BSD-3-Clause | https://github.com/encode/httpx |
| Pillow | HPND License | https://python-pillow.org/ |
| jieba | MIT | https://github.com/fxsjy/jieba |
| ddgs | MIT | https://github.com/deedy5/ddgs |
| SQLCipher、sqlcipher3 | BSD 风格许可 | https://www.zetetic.net/sqlcipher/ · https://github.com/coleifer/sqlcipher3 |
| Alpine.js | MIT | https://alpinejs.dev/ |
| marked | MIT | https://marked.js.org/ |
| DOMPurify | Apache-2.0（MPL-2.0 OR Apache-2.0 双许可，本项目按 Apache-2.0 使用） | https://github.com/cure53/DOMPurify |
| Lucide Icons | ISC License | https://lucide.dev/license |

## 仓库内的原始许可登记

- `electron/renderer/game/assets/LICENSE.md`
- `godot-shell-src/assets/fishing/LICENSE.md`
- `godot-shell-src/assets/fishing/hands/License_WRAD_ARMS.txt`
- `godot-shell-src/assets/fishing/nature/License_Quaternius.txt`
- `godot-shell-src/assets/dice/README.md`、`godot-mobile/assets/dice/README.md`
- `godot-shell-src/fonts/LICENSE.md`、`godot-mobile/fonts/LICENSE.md`
- `electron/renderer/vendor/*`（marked / DOMPurify / Alpine.js 文件头保留版权声明）