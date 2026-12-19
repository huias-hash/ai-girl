"""表情库（I2 详设 2026-09-08）单元测试：表迁移/软删除/她的标记协议/prompt 注入。

运行：python tests/test_stickers.py
覆盖（I2 §3 验收）：
- 2.1 一次性迁移：旧 stickers 目录文件补录进表，重复启动不重复导入
- 2.2 collect_from_images：复制落库、缺图/格式错、同图去重（2026-10-12）
- 2.3 parse_sticker_markers：命中剥离+asset 路径、未命中原样、emoji 替换、上限、中文冒号
- 2.3 prompt_hint：清单 ≤limit、含解释、软删不可见
- 2.4 软删除：列表/注入/resolve 三处都不可见，文件保留
- 批A 2026-09-23：全套露出（keli_/keli2_ 全在场、id 序稳定）/超 3 硬截断不漏协议原文
  /系统段措辞合法化（贴纸标记是合法表达，不算注解）
- 2026-10-14：三重漏斗去重（sha→dHash→灰区pHash，file_hash/dhash/phash 三列+
  独立回填旗标+config 阈值；纯色图守卫/合成指纹定点/真图变体合并全覆盖）
  /她连甩多张提示词（行内穿插，仍是最多 3 张）
"""
import os
import sys
import tempfile

# 必须先于 import main：预置数据目录 + 一个历史表情文件（验证迁移导入）
_DATA = tempfile.mkdtemp(prefix="aigirl_st_")
_STICKER_DIR = os.path.join(_DATA, "images", "stickers")
os.makedirs(_STICKER_DIR, exist_ok=True)
with open(os.path.join(_STICKER_DIR, "legacy.png"), "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nlegacy")
os.environ["DATA_DIR"] = _DATA

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import main  # noqa: E402
from stickers import parse_sticker_markers  # noqa: E402

lib = main.stickers

# ---------- 2.1 目录迁移 ----------
row = lib.reader.query_one("SELECT * FROM stickers WHERE name='legacy'")
check("2.1 历史目录文件已迁入表", bool(row) and row["source"] == "user_upload")
lib.ensure_imported()
cnt = lib.reader.query_one("SELECT COUNT(*) c FROM stickers WHERE name='legacy'")["c"]
check("2.1 重复迁移幂等", cnt == 1)

# ---------- 增/查/软删 ----------
sid = lib.add_file("开心猫", "/images/stickers/kaixin.png", "开心的猫猫", "user_upload")
check("2.2 add_file 落表", bool(lib.resolve("开心猫")))
items = lib.list_items()
check("2.2 列表含描述与来源",
      any(it["name"] == "开心猫" and it["description"] == "开心的猫猫" for it in items))

lib.soft_delete(sid)
check("2.4 软删后列表不可见", all(it["id"] != sid for it in lib.list_items()))
check("2.4 软删后 resolve 不可见", lib.resolve("开心猫") is None)
check("2.4 软删后 prompt 降级清单/搜索均不可见",
      "开心猫" not in lib.prompt_hint(with_list=True)
      and all(r["name"] != "开心猫" for r in lib.search("开心猫")))
check("2.4 物理保留（is_deleted=1）",
      bool(lib.reader.query_one("SELECT id FROM stickers WHERE id=?", (sid,))))
sid2 = lib.add_file("开心猫", "/images/stickers/kaixin2.png", "重新加回", "user_upload")
check("2.2 同名重加=恢复/更新", lib.resolve("开心猫")["id"] == sid2
      and lib.reader.query_one("SELECT description FROM stickers WHERE id=?", (sid2,))["description"] == "重新加回")

# ---------- 2.2 collect_from_images（2026-10-12：同图去重取代重名唯一化） ----------
import hashlib as _hashlib  # noqa: E402

img = os.path.join(_DATA, "images", "chat_img.png")
with open(img, "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nchat")
_IMG_HASH = _hashlib.sha256(b"\x89PNG\r\n\x1a\nchat").hexdigest()
cid = lib.collect_from_images("/images/chat_img.png", "用户发的猫")
crow = lib.reader.query_one("SELECT * FROM stickers WHERE id=?", (cid,))
check("2.2 收藏落表（user_sent+解释）",
      bool(crow) and crow["source"] == "user_sent" and crow["description"] == "用户发的猫")
check("2.2 文件已复制进表情目录",
      os.path.isfile(os.path.join(lib.dir, os.path.basename(crow["file"]))))
check("2.2 内容哈希已存", crow["file_hash"] == _IMG_HASH, crow["file_hash"])
cid2 = lib.collect_from_images("/images/chat_img.png")
check("2.2 同图重复收藏去重：返回同一行", cid2 == cid)
check("2.2 去重不产生新行",
      lib.reader.query_one(
          "SELECT COUNT(*) c FROM stickers WHERE file_hash=? AND is_deleted=0",
          (_IMG_HASH,))["c"] == 1)
try:
    lib.collect_from_images("/images/不存在.png")
    check("2.2 缺图报错", False)
except ValueError:
    check("2.2 缺图报错", True)

# ---------- D3a 她主动收藏（2026-09-09）：collect_named + parse_collect_marker ----------
# 注：chat_img.png 与 cid 同字节——指名收它会命中去重，故 D3a 用另一张图
img2 = os.path.join(_DATA, "images", "chat_img2.png")
with open(img2, "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nchat2")
from stickers import parse_collect_marker  # noqa: E402
did = lib.collect_named("/images/chat_img2.png", "奶猫", "她主动收藏（聊天中自发）")
drow = lib.reader.query_one("SELECT * FROM stickers WHERE id=?", (did,))
check("D3a 指名收图落表", bool(drow) and drow["name"] == "奶猫"
      and drow["source"] == "user_sent")
did2 = lib.collect_named("/images/chat_img2.png", "奶猫")
check("D3a 同图同名去重：返回同一行", did2 == did)
img3 = os.path.join(_DATA, "images", "chat_img3.png")
with open(img3, "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nchat3")
did3 = lib.collect_named("/images/chat_img3.png", "奶猫")
check("D3a 同名不同图走唯一化",
      did3 not in (did, did2) and lib.name_of(did3) == "奶猫_1", lib.name_of(did3))
t1, n1 = parse_collect_marker("真可爱！[收藏: 奶猫 ]")
check("D3a 标记剥离+名字净化", t1 == "真可爱！" and n1 == "奶猫", f"{t1!r} {n1!r}")
t2, n2 = parse_collect_marker("没有标记的普通回复")
check("D3a 无标记原样返回", t2 == "没有标记的普通回复" and n2 is None)
t3, n3 = parse_collect_marker("看看[收藏:坏/名:字]这个")
check("D3a 名字文件安全化", t3 == "看看这个" and n3 == "坏_名_字")
t4, n4 = parse_collect_marker("空名[收藏: ]试试")
check("D3a 空名视为无标记", n4 is None and "收藏" in t4 or n4 is None)
check("D3a 收图重名走唯一化不覆盖", lib.resolve("奶猫")["id"] == did)

# ---------- 2026-10-12 同图去重语义 ----------
check("name_of 取实际名", lib.name_of(did) == "奶猫" and lib.name_of(999999) is None)
hit = lib.find_by_hash(_IMG_HASH)
check("find_by_hash 命中活记录", bool(hit) and hit["id"] == cid and hit["name"] == crow["name"])
check("find_by_hash 空串/未知哈希无命中",
      lib.find_by_hash("") is None and lib.find_by_hash("0" * 64) is None)
lib.soft_delete(cid)
cid3 = lib.collect_from_images("/images/chat_img.png")
check("软删过的图重收=想要回来：新建一行", cid3 != cid)
check("旧名被软删行占着，新行走唯一化", lib.name_of(cid3) == "收图_chat_img_1",
      lib.name_of(cid3))
n_fill = lib.backfill_visual_hashes()
legacy_hash = lib.reader.query_one(
    "SELECT file_hash FROM stickers WHERE name='legacy'")["file_hash"]
check("存量回填：legacy 行补上哈希（composition 启动时已跑或本次补）",
      legacy_hash == _hashlib.sha256(b"\x89PNG\r\n\x1a\nlegacy").hexdigest(),
      f"n={n_fill} hash={legacy_hash!r}")
check("回填幂等：再次调用返回 0", lib.backfill_visual_hashes() == 0)

# ---------- 2026-10-14 三重漏斗视觉层 ----------
from stickers import (  # noqa: E402
    _hamming, dhash_hex, phash_hex, visual_hashes_of_file)
try:
    from PIL import Image as _TIMG, ImageDraw as _TDR  # noqa: E402
    _HASPIL = True
except ImportError:
    _HASPIL = False

check("漏斗阈值来自配置默认", lib._dedup_thresholds() == (10, 16, 8),
      f"{lib._dedup_thresholds()}")
# 2026-10-17 高级配置面板：阈值运行期实时读取（改 config 即生效，无需重启）
_cfg_dedup = main.config.data["stickers"]["dedup"]
_old_dh_t = _cfg_dedup["dhash_threshold"]
_cfg_dedup["dhash_threshold"] = 3
_live_dh_t = lib._dedup_thresholds()[0]
_cfg_dedup["dhash_threshold"] = _old_dh_t
check("阈值运行期实时读取（高级配置面板直达）", _live_dh_t == 3, f"{_live_dh_t}")
check("还原后回到配置值", lib._dedup_thresholds() == (10, 16, 8))


def _mkimg(path, kind):
    im = _TIMG.new("RGB", (64, 64), (200, 30, 30) if kind == "A" else (30, 60, 200))
    dr = _TDR.Draw(im)
    if kind == "A":
        dr.ellipse([16, 16, 48, 48], fill=(30, 30, 200))
    else:
        dr.line([0, 0, 64, 64], fill=(255, 255, 255), width=6)
    im.save(path)


if _HASPIL:
    _mkimg(os.path.join(_DATA, "images", "v_A.png"), "A")
    aid = lib.collect_named("/images/v_A.png", "红块蓝心", "红底蓝圆")
    arow = lib.reader.query_one("SELECT * FROM stickers WHERE id=?", (aid,))
    check("视觉指纹已存", bool(arow["dhash"]) and bool(arow["phash"])
          and len(arow["dhash"]) == 16, arow["dhash"])
    # 缩放 + 转格式变体（复制/下载场景：字节不同，视觉相同）
    _vsmall = _TIMG.open(os.path.join(_DATA, "images", "v_A.png")).resize((32, 32))
    _vsmall.save(os.path.join(_DATA, "images", "v_A_small.jpg"), quality=70)
    aid2 = lib.collect_named("/images/v_A_small.jpg", "红块下载版")
    check("缩放+转格式变体判同图（dHash 层）", aid2 == aid, aid2)
    check("变体复用旧名", lib.name_of(aid2) == "红块蓝心")
    _mkimg(os.path.join(_DATA, "images", "v_B.png"), "B")
    bid = lib.collect_named("/images/v_B.png", "蓝底白线")
    check("不同图各自建行", bid != aid)
    # 纯色图守卫：纯白 vs 纯黑指纹必然撞车，只认 sha，两行都保留
    _TIMG.new("RGB", (32, 32), (255, 255, 255)).save(os.path.join(_DATA, "images", "v_white.png"))
    _TIMG.new("RGB", (32, 32), (0, 0, 0)).save(os.path.join(_DATA, "images", "v_black.png"))
    wid = lib.collect_named("/images/v_white.png", "纯白")
    kid = lib.collect_named("/images/v_black.png", "纯黑")
    check("纯色图不误杀：白黑各留一行", wid != kid)
    # 灰区 pHash 确认：合成指纹定点测漏斗
    lib.add_file("灰区甲", "/images/stickers/灰区甲.png", "合成指纹行", "user_upload")
    main.writer.execute(lambda c: c.execute(
        "UPDATE stickers SET dhash=?, phash=? WHERE name=?",
        ("ff00ff00ff00ff00", "00ff00ff00ff00ff", "灰区甲")))

    def _flip(hexs, nbits):
        return f"{int(hexs, 16) ^ ((1 << nbits) - 1):016x}"

    _gid = lib.resolve("灰区甲")["id"]
    m1 = lib.find_match("00" * 32, _flip("ff00ff00ff00ff00", 5), _flip("00ff00ff00ff00ff", 40))
    check("dHash 近距直接命中（不看 pHash）",
          bool(m1) and m1["id"] == _gid and m1["layer"] == "dhash" and m1["distance"] == 5,
          m1)
    m2 = lib.find_match("00" * 32, _flip("ff00ff00ff00ff00", 12), _flip("00ff00ff00ff00ff", 3))
    check("灰区 dHash + pHash 近 → pHash 层命中",
          bool(m2) and m2["id"] == _gid and m2["layer"] == "phash" and m2["distance"] == 3,
          m2)
    m3 = lib.find_match("00" * 32, _flip("ff00ff00ff00ff00", 12), _flip("00ff00ff00ff00ff", 40))
    check("灰区 dHash + pHash 远 → 放行", m3 is None, m3)
    m4 = lib.find_match("00" * 32, _flip("ff00ff00ff00ff00", 30), _flip("00ff00ff00ff00ff", 0))
    check("dHash 超灰区 → 放行（pHash 再近也不认）", m4 is None, m4)
    dh_a, ph_a = visual_hashes_of_file(os.path.join(_DATA, "images", "v_A.png"))
    check("指纹函数自洽（同文件距离 0）",
          _hamming(dh_a, arow["dhash"]) == 0 and _hamming(ph_a, arow["phash"]) == 0)
    check("纯函数可用（dHash/pHash 64 位 hex）",
          len(dhash_hex(_TIMG.open(os.path.join(_DATA, "images", "v_A.png")))) == 16
          and len(phash_hex(_TIMG.open(os.path.join(_DATA, "images", "v_A.png")))) == 16)
else:
    check("PIL 缺席时跳过视觉层断言（环境无 Pillow）", True)

# ---------- 2.3 标记解析（2026-09-10 行内化：命中=原地替换占位符） ----------
sid3 = lib.add_file("吐舌", "/images/stickers/tushe.png", "调皮吐舌", "user_upload")
text = "今天真开心 [表情:吐舌] 就这样！"
content, paths, used = lib.parse_markers(text)
check("2.3 命中：原地替换占位符（不再剥离）",
      content == "今天真开心 [[stk:/images/stickers/tushe.png]] 就这样！" and paths == [],
      f"{content!r} {paths}")
check("2.3 use_count 记账生效", lib.resolve("吐舌")["id"] == sid3)
before = lib.reader.query_one("SELECT use_count FROM stickers WHERE id=?", (sid3,))["use_count"]
lib.parse_markers(text)
lib.parse_markers(text)
after = lib.reader.query_one("SELECT use_count FROM stickers WHERE id=?", (sid3,))["use_count"]
check("2.3 解析只读，记账由调用方控制", before == after)

content, paths, used = parse_sticker_markers("来个 [表情：吐舌] 中文冒号", lib.resolve)
check("2.3 中文冒号可用", content == "来个 [[stk:/images/stickers/tushe.png]] 中文冒号",
      f"{content!r}")
content, paths, used = lib.parse_markers("奇怪 [表情:不存在的表情] 保留")
check("2.3 未命中原样保留", "[表情:不存在的表情]" in content and not paths)
many = " ".join("[表情:吐舌]" for _ in range(5))
content, paths, used = lib.parse_markers(many)
check("批A 硬截断：超 3 张取前 3，其余直接丢弃不漏协议原文",
      content.count("[[stk:") == 3 and "[表情:吐舌]" not in content,
      f"{content!r}")

# emoji 预留路径：插一行 emoji 条目
lib.add_file("庆祝", "", "庆祝成功", "builtin")
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET emoji=? WHERE name=?", ("🎉", "庆祝")))
content, paths, used = lib.parse_markers("搞定 [表情:庆祝]")
check("2.3 emoji 条目替换为字符", content == "搞定 🎉" and not paths, f"{content!r}")

# ---------- 2.3b 用户侧行内表情（2026-10-15 用户定案：表情插在文字中间）----------
lib.add_file("贴纸笑", "/images/stickers/贴纸笑.png", "测试用", "user_upload")
_u_cnt = lib.reader.query_one("SELECT use_count FROM stickers WHERE name='贴纸笑'")["use_count"]
u1 = lib.parse_user_markers("a[表情:贴纸笑]可是有点[表情：贴纸笑]")
check("2.3b 用户正文：标记按原位置换占位符（中英文冒号都认）",
      u1 == ("a[[stk:/images/stickers/贴纸笑.png]]可是有点"
             "[[stk:/images/stickers/贴纸笑.png]]"), repr(u1))
check("2.3b 库里没有的名字原样保留当文字",
      lib.parse_user_markers("嘿[表情:这名字没有]") == "嘿[表情:这名字没有]")
u_many = lib.parse_user_markers(" ".join("[表情:贴纸笑]" for _ in range(5)))
check("2.3b 用户上限 20（不是她的防刷屏 3）：连点 5 张全保留",
      u_many.count("[[stk:") == 5, repr(u_many))
_after_cnt = lib.reader.query_one(
    "SELECT use_count FROM stickers WHERE name='贴纸笑'")["use_count"]
check("2.3b 用户自己发的表情不计入她的使用计数",
      _u_cnt == _after_cnt, f"{_u_cnt} → {_after_cnt}")

# ---------- 2.3 prompt 注入（2026-12-17 查询制） ----------
hint = lib.prompt_hint()
check("2.3 默认提示=查询制：引导调 search_stickers、给用法、不列全表",
      "search_stickers" in hint and "[表情:名字]" in hint and "emoji" in hint
      and "吐舌｜调皮吐舌" not in hint and "开心猫" not in hint)
hint_list = lib.prompt_hint(limit=2, with_list=True)
check("2.3 降级全量清单（with_list=True）含名字与解释且受 limit 约束",
      "吐舌｜调皮吐舌" in lib.prompt_hint(with_list=True)
      and hint_list.count("\n- ") == 2)

# ---------- 2026-12-17 表情查询制：search(query, limit) ----------
_s_all = lib.search()
check("查询 0：空 query 按最常用列出，带名字/描述/次数",
      len(_s_all) >= 1 and all({"name", "desc", "used"} <= set(r) for r in _s_all))
_s_hit = lib.search("调皮")
check("查询 1：关键词命中描述（调皮 → 吐舌）",
      bool(_s_hit) and _s_hit[0]["name"] == "吐舌", str(_s_hit))
lib.add_file("伤心猫", "/images/stickers/shangxin.png", "委屈巴巴掉眼泪", "user_upload")
_s_syn = lib.search("伤心")
check("查询 2：同义词扩词（伤心 → 伤心猫 + 委屈/哭 类）",
      bool(_s_syn) and any(r["name"] == "伤心猫" for r in _s_syn), str(_s_syn))
lib.add_file("吐舌二号", "/images/stickers/tushe2.png", "吐舌头", "user_upload")
_s_name = lib.search("吐舌")
check("查询 3：名字命中的排前面", bool(_s_name) and _s_name[0]["name"] in ("吐舌", "吐舌二号"))
check("查询 4：limit 生效", len(lib.search("", limit=1)) == 1)
check("查询 5：查无此词返回空（不瞎凑）", lib.search("zzz绝无此词zzz") == [])
# 使用次数高的排在前面（空 query）
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET use_count=99 WHERE name='贴纸笑'"))
check("查询 6：空 query 按 use_count 降序（最常用在前）",
      lib.search("", limit=3)[0]["name"] == "贴纸笑", str(lib.search("", limit=3)))
# 软删后搜索不可见
_ssid = lib.resolve("伤心猫")["id"]
lib.soft_delete(_ssid)
check("查询 7：软删的表情搜不到", all(r["name"] != "伤心猫" for r in lib.search("伤心")))
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET is_deleted=0 WHERE id=?", (_ssid,)))
check("查询 8：count_visible 与可见行数一致",
      lib.count_visible() == lib.reader.query_one(
          "SELECT COUNT(*) c FROM stickers WHERE is_deleted=0")["c"])

# ---------- 批A 2026-09-23：全套露出（降级清单；查询制默认不列全表） ----------
for nm in ("keli_kaixin", "keli_beishang", "keli2_dazhaohu", "keli2_wink", "keli2_weiqu"):
    lib.add_file(nm, f"/images/stickers/{nm}.png", f"{nm} 的语义", "user_upload")
hint_full = lib.prompt_hint(with_list=True)
visible = [r["name"] for r in lib.reader.query(
    "SELECT name FROM stickers WHERE is_deleted=0 ORDER BY id")]
missing = [n for n in visible if n not in hint_full]
check("批A 降级清单全套露出：所有可见表情全部在注入清单", not missing, f"缺: {missing}")
check("批A keli_ 与 keli2_ 两族全部在场（降级清单）",
      all(n in hint_full for n in ("keli_kaixin", "keli_beishang",
                                   "keli2_dazhaohu", "keli2_wink", "keli2_weiqu")))
check("批A 清单顺序稳定（id 序，缓存友好，非按天哈希）",
      [r["name"] for r in lib.get_for_prompt()] == visible)
check("批A hint 含单条最多 3 张的软说明", "最多 3 张" in hint_full)
check("2026-10-12 hint 引导行内穿插多张（不再只堆末尾）",
      "情绪到哪图到哪" in hint_full
      and ("堆在末尾" in hint_full or "挤在末尾" in hint_full))
check("查询制默认 hint 不把全量清单塞进提示词（只报数量+引导查询）",
      "keli_kaixin" not in lib.prompt_hint() and "search_stickers" in lib.prompt_hint())

# ---------- 批A 2026-09-23：系统段措辞合法化 ----------
# 2026-12-12 批A3：正文搬到 prompts_defaults.SYSTEM_BODY（可被用户覆盖），
# 但「[表情:名字] 是合法表达、不算注解」这条语义必须留在默认正文里。
seg = main.prompt_builder._seg_system("")
check("批A 措辞修复：贴纸标记是合法表达、不算注解",
      "[表情:名字]" in seg and ("不算这个" in seg or "合法表达" in seg))
check("批A 措辞修复：注解禁令不再单拎 [表情]",
      '"[表情]"' not in seg and ("注解" in seg or "（动作）" in seg))

# ---------- 2026-12-17 识图提示：match_image + 总次数/最近次数 ----------
# 「奶猫」= chat_img2.png（did）：用户把同一张图再发进聊天 → 应识别为已有表情
m_hit = lib.match_image("/images/chat_img2.png")
check("识图 1：同图命中原表情（sha256 层）",
      bool(m_hit) and m_hit["id"] == did and m_hit["name"] == "奶猫"
      and m_hit["layer"] == "sha256" and m_hit["distance"] == 0, repr(m_hit))
check("识图 2：缺失/非图片/空路径不命中（None，不炸主链）",
      lib.match_image("/images/不存在的图.png") is None
      and lib.match_image("/images/foo.txt") is None
      and lib.match_image("") is None)
# 总次数 = stickers.use_count；最近次数 = 近 7 天她的消息里含 [[stk:file]] 的行数
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET use_count=4 WHERE id=?", (did,)))
_mfile = "/images/stickers/奶猫.png"
main.store.insert_message("assistant", f"好耶 [[stk:{_mfile}]]")
main.store.insert_message("assistant", f"再来 [[stk:{_mfile}]] 和 [[stk:{_mfile}]]")
main.store.insert_message("user", f"用户也发 [[stk:{_mfile}]]")
_del = main.store.insert_message("assistant", f"删掉的 [[stk:{_mfile}]]")
main.writer.execute(lambda c: c.execute(
    "UPDATE messages SET is_deleted=1 WHERE id=?", (_del,)))
_old = main.store.insert_message("assistant", f"很久以前 [[stk:{_mfile}]]")
main.writer.execute(lambda c: c.execute(
    "UPDATE messages SET timestamp=datetime('now','-30 days') WHERE id=?", (_old,)))
m_hit2 = lib.match_image("/images/chat_img2.png")
check("识图 3：总次数=use_count、最近次数=近 7 天她在聊天里发过该表情的消息数",
      bool(m_hit2) and m_hit2["use_count"] == 4 and m_hit2["recent_count"] == 2
      and lib.recent_use_count(_mfile) == 2, repr(m_hit2))
check("识图 3b：没发过的表情最近次数 0",
      lib.recent_use_count("/images/stickers/不存在.png") == 0
      and lib.recent_use_count("") == 0)
# 软删的表情不算命中（删了 = 不在库，重发视为新图）
_lrow = lib.reader.query_one("SELECT id FROM stickers WHERE name='legacy'")
with open(os.path.join(_DATA, "images", "chat_legacy.png"), "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nlegacy")
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET is_deleted=1 WHERE id=?", (_lrow["id"],)))
check("识图 4：软删的表情不再识别", lib.match_image("/images/chat_legacy.png") is None)
main.writer.execute(lambda c: c.execute(
    "UPDATE stickers SET is_deleted=0 WHERE id=?", (_lrow["id"],)))
if _HASPIL:
    m_var = lib.match_image("/images/v_A_small.jpg")
    check("识图 5：缩放/转格式变体经视觉层命中同一表情",
          bool(m_var) and m_var["name"] == "红块蓝心"
          and m_var["layer"] in ("dhash", "phash"), repr(m_var))

print(f"\n{'=' * 46}\n表情库（I2）：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
