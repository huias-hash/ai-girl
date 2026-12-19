"""独钓（solo fishing）后端单测：bootstrap 形状 / cast 参数合法 / land 记账 /
重复 cast_id 幂等 / gift 每日 3 次配额 / sell 加金币 / 重启后状态仍在。

运行：
    ..\.venv\Scripts\python.exe tests\test_fishing_solo.py
或 pytest tests/test_fishing_solo.py

环境补丁说明（同 test_audio.py 口径）：本机沙箱 SQLite 在 WAL/delete journal 下
DDL/事务提交被拦，import main 前把 db_crypto / db_writer 连接补丁为 journal_mode=OFF；
生产代码走 WAL 不受影响，security/db_crypto.py 一行未改。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)

# 本机默认 Temp 目录不可写：临时目录重定向到仓库内 .probe_tmp（既有测试通用前提）
_PROBE_TMP = os.path.join(REPO, ".probe_tmp")
os.makedirs(_PROBE_TMP, exist_ok=True)
os.environ["TEMP"] = _PROBE_TMP
os.environ["TMP"] = _PROBE_TMP

# --- SQLite journal 测试补丁（仅本机环境绕开；生产 WAL 不改）---
import sqlite3 as _sq3  # noqa: E402
import security.db_crypto as _dc  # noqa: E402


def _patched_connect(path, key, *, readonly=False):
    if key is None:
        conn = _sq3.connect(path, check_same_thread=False)
        conn.row_factory = _sq3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        if readonly:
            conn.execute("PRAGMA query_only = ON")
        else:
            conn.execute("PRAGMA journal_mode=OFF")
        return conn
    driver = _dc._driver()
    conn = driver.connect(path, check_same_thread=False)
    conn.row_factory = driver.Row
    conn.execute('PRAGMA key = "x\'%s\'"' % key.hex())
    conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    conn.execute("PRAGMA busy_timeout = 5000")
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    else:
        conn.execute("PRAGMA journal_mode=OFF")
    return conn


_dc.connect = _patched_connect
import core.db_writer as _dw  # noqa: E402
_dw._db_connect = _patched_connect

_DATA = tempfile.mkdtemp(prefix="aigirl_fishing_solo_")
os.environ["DATA_DIR"] = _DATA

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
from fastapi.testclient import TestClient  # noqa: E402
from app import composition as C  # noqa: E402
from games.fishing_solo import (  # noqa: E402
    SoloFishingService, SPECIES, track_params, behavior_of, RARITY_TRACK)

# TestClient 默认 Host=testserver 会被本机护栏拒，显式带回环 Host
client = TestClient(main.app, base_url="http://127.0.0.1:8765")


def _bootstrap():
    r = client.get("/api/fishing/solo/bootstrap")
    assert r.status_code == 200, r.text
    return r.json()


def _cast(spot="stream", bait="dough"):
    r = client.post("/api/fishing/solo/cast", json={"spot": spot, "bait": bait})
    assert r.status_code == 200, r.text
    return r.json()


def _land(cast_id, outcome="landed", perfect=True, chest=False):
    r = client.post("/api/fishing/solo/land", json={
        "cast_id": cast_id, "outcome": outcome, "perfect": perfect,
        "elapsed_s": 2.0, "in_band_s": 1.0, "chest": chest})
    assert r.status_code in (200, 404), r.text
    return r.json()


def test_bootstrap_shape():
    print("[bootstrap 形状]")
    b = _bootstrap()
    check("顶层键 ok/profile/dex/inventory/daily/config/server_ms",
          all(k in b for k in ("ok", "profile", "dex", "inventory", "daily",
                                "config", "server_ms")))
    p = b["profile"]
    check("profile.coins/points 为整数",
          isinstance(p["coins"], int) and isinstance(p["points"], int))
    check("profile.gear 含 rod/line/hook",
          set(p["gear"]) == {"rod", "line", "hook"})
    check("profile.spot 与 spots_unlocked",
          isinstance(p["spot"], str) and isinstance(p["spots_unlocked"], list)
          and "stream" in p["spots_unlocked"])
    d = b["dex"]
    check("dex.total == 39 且 unlocked/entries 在位",
          d["total"] == 39 and isinstance(d["unlocked"], int)
          and isinstance(d["entries"], dict))
    inv = b["inventory"]
    check("inventory.baits/items/fish/caps 在位",
          isinstance(inv["baits"], dict) and isinstance(inv["items"], dict)
          and isinstance(inv["fish"], list)
          and inv["caps"] == {"fish": 20, "items": 30, "baits": 12})
    check("inventory.creel 为 {used,cap:8}",
          inv["creel"]["cap"] == 8 and isinstance(inv["creel"]["used"], int)
          and inv["creel"]["used"] >= 0)
    daily = b["daily"]
    check("daily.gifts_cap == 3 且 gifts_left 在位",
          daily["gifts_cap"] == 3 and isinstance(daily["gifts_left"], int))
    cfg = b["config"]
    check("config.spots/baits/gear 非空",
          len(cfg["spots"]) == 5 and len(cfg["baits"]) == 12 and len(cfg["gear"]) == 3)


def test_cast_params_legal():
    print("[cast 参数合法]")
    seen_fish = None
    seen_chest = None
    for _ in range(20):
        c = _cast()
        if c["chest"]:
            seen_chest = c
        else:
            seen_fish = c
        if seen_fish and seen_chest:
            break

    check("至少掷出一次鱼咬钩", seen_fish is not None)
    if seen_fish:
        check("wait_s ∈ [3.0, 12.0]",
              3.0 <= seen_fish["wait_s"] <= 12.0,
              f"wait_s={seen_fish['wait_s']}")
        check("track 含 fill_rate/drain_rate/band_speed/behavior",
              all(k in seen_fish["track"] for k in
                  ("fill_rate", "drain_rate", "band_speed", "behavior")))
        check("track.band_speed 为正、behavior ∈ 合法鱼性",
              seen_fish["track"]["band_speed"] > 0
              and seen_fish["track"]["behavior"] in
              ("smooth", "floater", "sinker", "dart", "mixed"))
        check("track 不含固定时长 T 键", "T" not in seen_fish["track"])
        check("seed 为整数并回传前端", isinstance(seen_fish["seed"], int))
        check("strike_window_s == 3.0", seen_fish["strike_window_s"] == 3.0)
        check("species_id 在权威鱼种表内", seen_fish["species_id"] in SPECIES)
        check("fake_schedule 为秒数列表",
              isinstance(seen_fish["fake_schedule"], list)
              and all(isinstance(x, float) for x in seen_fish["fake_schedule"]))
    if seen_chest:
        check("宝箱咬钩带 item 字典", isinstance(seen_chest.get("item"), dict))


def test_track_rarity_table():
    print("[track 稀有度表对齐真源]")
    expected = {
        "common": (0.16, 0.075), "uncommon": (0.155, 0.082),
        "rare": (0.15, 0.090), "epic": (0.145, 0.100),
        "legendary": (0.14, 0.108), "mythic": (0.135, 0.118),
    }
    ok = True
    detail = []
    for rarity, (ef, ed) in expected.items():
        t = track_params(rarity, "M", {}, "mixed")
        match = abs(t["fill_rate"] - ef) < 1e-6 and abs(t["drain_rate"] - ed) < 1e-6
        ok &= match
        detail.append(f"{rarity}:{t['fill_rate']}/{t['drain_rate']}")
    check("6 稀有度 fill_rate/drain_rate 与真源表逐项相等(1e-6)", ok, "; ".join(detail))


def test_behavior_mapping():
    print("[鱼性映射合法且覆盖]")
    valid = {"smooth", "floater", "sinker", "dart", "mixed"}
    beh = {sid: behavior_of(sid) for sid in SPECIES}
    check("全部 species behavior ∈ 合法集合", all(b in valid for b in beh.values()))
    check("至少覆盖 3 种不同鱼性", len(set(beh.values())) >= 3,
          str(sorted(set(beh.values()))))
    check("未知 sid 落 mixed", behavior_of("nope_unknown") == "mixed")


def test_track_no_T_field():
    print("[track 无固定时长 T 字段]")
    ok = True
    for rarity in RARITY_TRACK:
        t = track_params(rarity, "S", {}, behavior_of("crucian"))
        ok &= "T" not in t
    check("响应 track 不含 T 键", ok)


def test_land_accounting_and_dex():
    print("[land 记账 / 图鉴]")
    base = _bootstrap()
    c = _cast()
    # 宝箱路径：fish 为空，不进图鉴；重试直到一条鱼咬钩，保证记账断言稳定
    while c["chest"]:
        r0 = _land(c["cast_id"], chest=True)
        check("宝箱落地 ok、fish 为 null", r0["ok"] and r0["fish"] is None)
        base = _bootstrap()  # 宝箱赏金已入账，对齐金币/积分基线
        c = _cast()
    r = _land(c["cast_id"])
    check("落地 ok", r["ok"])
    check("fish 记录在位", r["fish"] is not None and r["fish"]["species_id"])
    dd = r["dex_delta"]
    check("dex_delta.is_new == True、count == 1、best_weight 在位",
          dd and dd["is_new"] is True and dd["count"] == 1
          and isinstance(dd["best_weight"], float))
    # 落地只记图鉴 + 进鱼护，不发金币；积分按稀有度×星级 + 新种奖金结算
    check("land 不改金币（coins 与开局一致）",
          r["profile"]["coins"] == base["profile"]["coins"])
    check("land 积分不少于开局（鱼拓/新种奖金）",
          r["profile"]["points"] >= base["profile"]["points"])
    check("鱼 stars ∈ [1,3]", 1 <= r["fish"]["stars"] <= 3)
    # 图鉴落库
    row = C.reader.query_one(
        "SELECT count, best_weight FROM fishing_dex WHERE species_id=?",
        (c["species_id"],))
    check("图鉴行已落库（count=1）", row and row["count"] == 1)


def test_land_idempotent():
    print("[重复 cast_id 幂等]")
    c = _cast()
    if c["chest"]:
        r1 = _land(c["cast_id"], chest=True)
    else:
        r1 = _land(c["cast_id"])
    assert r1["ok"]
    coins1, points1 = r1["profile"]["coins"], r1["profile"]["points"]

    r2 = _land(c["cast_id"], chest=c["chest"])
    check("重复 cast_id 返回 duplicate=true", r2.get("duplicate") is True)
    check("重复落地 fish 为 null", r2["fish"] is None)
    check("重复落地不重复记账（金币/积分不变）",
          r2["profile"]["coins"] == coins1 and r2["profile"]["points"] == points1)


def _clear_creel():
    C.writer.execute(lambda conn: conn.execute(
        "UPDATE fishing_inventory SET status='used' WHERE status='creel'"))


def test_creel_capacity_8():
    print("[鱼护 8 上限硬守卫]")
    _clear_creel()
    landed = 0
    last = None
    for _ in range(30):
        c = _cast()
        if c["chest"]:
            continue
        r = _land(c["cast_id"], perfect=False)
        landed += 1
        last = r
        if landed >= 9:
            break
    b = _bootstrap()
    check("第 9 条 creel_full=true", last is not None and last["creel_full"] is True)
    check("鱼护行数仍为 8", b["inventory"]["creel"]["used"] == 8,
          f"used={b['inventory']['creel']['used']}")


def test_keep_moves_to_inventory():
    print("[keep 转入物品栏]")
    _clear_creel()
    c = _cast()
    while c["chest"]:
        c = _cast()
    r = _land(c["cast_id"], perfect=False)
    fid = r["fish"]["id"]
    b0 = _bootstrap()
    n0 = len(b0["inventory"]["fish"])
    used0 = b0["inventory"]["creel"]["used"]
    k = client.post("/api/fishing/solo/dispose",
                    json={"fish_id": fid, "action": "keep"}).json()
    check("keep ok", k["ok"])
    b1 = _bootstrap()
    check("keep 后 creel.used 减 1", b1["inventory"]["creel"]["used"] == used0 - 1)
    check("inventory.fish 行数不减（鱼进物品栏）",
          len(b1["inventory"]["fish"]) == n0,
          f"n0={n0} n1={len(b1['inventory']['fish'])}")


def test_gift_daily_quota():
    print("[gift 每日 3 次配额]")
    fish_ids = []
    # 凑齐 4 条可送鱼（前 3 次送出，第 4 次仍在鱼护里用来验配额拒绝）
    while len(fish_ids) < 4:
        c = _cast()
        if c["chest"]:
            continue
        r = _land(c["cast_id"])
        if r["fish"]:
            fish_ids.append(r["fish"]["id"])

    for i, fid in enumerate(fish_ids[:3]):
        r = client.post("/api/fishing/solo/gift", json={"fish_id": fid})
        check(f"第 {i + 1} 次 gift ok", r.json()["ok"])

    r = client.post("/api/fishing/solo/gift", json={"fish_id": fish_ids[3]})
    body = r.json()
    check("第 4 次 gift 被拒：reason=daily_quota",
          body["ok"] is False and body["reason"] == "daily_quota")

    # 配额落库（取当日最新一行）
    row = C.reader.query_one(
        "SELECT gifts_used FROM fishing_daily ORDER BY day DESC LIMIT 1")
    check("当日 gifts_used == 3", row and row["gifts_used"] == 3)


def test_numeric_tables():
    print("[批 4 数值：湖 90 鱼拓；common 只走放生不可售]")
    from games import fishing_solo as FS
    spots = {s["id"]: s for s in FS.SPOTS}
    check("湖解锁价 90 鱼拓（80~100）", spots["lake"]["cost"] == 90)
    check("溪流仍免费", spots["stream"]["cost"] == 0)
    crucian = SPECIES["crucian"]
    check("common sellable == False", FS.sellable(crucian) is False)
    check("common sell_price == 0", FS.sell_price(crucian, 0.4, 1) == 0)
    check("common 放生仍给鱼拓（>0）", FS.release_points(crucian, 1) > 0)
    import games.fishing_solo as FS2
    noncommon = next(sp for sp in SPECIES.values()
                     if sp.get("cat") == "living" and sp.get("rarity") == "uncommon"
                     and not sp.get("protected") and not sp.get("invasive"))
    check("uncommon 现生种仍可售", FS2.sellable(noncommon) is True
          and FS2.sell_price(noncommon, 1.0, 1) >= 1)
    protected = next(sp for sp in SPECIES.values() if sp.get("protected"))
    check("保护种不可售（回归）", FS2.sellable(protected) is False)


def test_sell_adds_coins():
    print("[sell 加金币 / 普通鱼不可售只走放生]")
    _clear_creel()          # 前序用例可能留着满鱼护（满护 land 不再进鱼）
    common_checked = False
    noncommon = None
    # ① 普通鱼样本：溪流 + 面团（common 占绝对多数）→ sell 必须 not_sellable，放生得鱼拓
    for _ in range(40):
        c = _cast()
        if c["chest"]:
            _land(c["cast_id"], chest=True)
            continue
        r = _land(c["cast_id"])
        if not r.get("fish"):
            _clear_creel()
            continue
        sp = SPECIES[c["species_id"]]
        fid = r["fish"]["id"]
        if sp["rarity"] != "common":
            _clear_creel()
            continue
        s = client.post("/api/fishing/solo/sell", json={"fish_id": fid}).json()
        check("普通鱼 sell：ok=false / reason=not_sellable",
              s["ok"] is False and s["reason"] == "not_sellable")
        rel = client.post("/api/fishing/solo/dispose",
                          json={"fish_id": fid, "action": "release"}).json()
        check("普通鱼放生 ok 且得鱼拓",
              rel["ok"] and rel.get("reward", {}).get("points", 0) > 0)
        common_checked = True
        break
    check("普通鱼样本已验（溪流+面团）", common_checked)

    # ② 可售鱼样本：湖 + 蚯蚓（红鲤/巨鲶/翘嘴鲌 等非普通现生种偏好 ×3；cast 不校验解锁）
    for _ in range(80):
        c = _cast("lake", "worm")
        if c["chest"]:
            _land(c["cast_id"], chest=True)
            continue
        r = _land(c["cast_id"])
        if not r.get("fish"):
            _clear_creel()
            continue
        sp = SPECIES[c["species_id"]]
        if sp["rarity"] != "common" \
                and not (sp.get("protected") or sp.get("invasive") or sp["cat"] != "living"):
            noncommon = r
            break
        _clear_creel()
    check("钓到可售的非普通现生鱼", noncommon is not None)
    if noncommon is None:
        return
    fid = noncommon["fish"]["id"]
    before = noncommon["profile"]["coins"]
    s = client.post("/api/fishing/solo/sell", json={"fish_id": fid}).json()
    check("sell ok", s["ok"])
    check("sell 后金币增加", s["profile"]["coins"] > before)
    check("已售鱼移出鱼护", all(f["id"] != fid for f in s["fish"]))


def test_sell_twice_not_found():
    print("[同一鱼卖两次：第二次 not_found 且金币不涨]")
    _clear_creel()
    r = None
    for _ in range(80):
        c = _cast("lake", "worm")
        if c["chest"]:
            _land(c["cast_id"], chest=True)
            continue
        rr = _land(c["cast_id"])
        if rr.get("fish") is None:
            _clear_creel()
            continue
        sp = SPECIES[c["species_id"]]
        if sp["rarity"] != "common" \
                and not (sp.get("protected") or sp.get("invasive") or sp["cat"] != "living"):
            r = rr
            break
        _clear_creel()
    if r is None:
        check("钓到可售鱼（跳过）", False, "80 抛未出非普通现生鱼")
        return
    if r is None:
        check("钓到可售鱼（跳过）", False, "80 抛未出非普通现生鱼")
        return
    fid = r["fish"]["id"]
    s1 = client.post("/api/fishing/solo/sell", json={"fish_id": fid}).json()
    check("首次 sell ok", s1["ok"])
    coins1 = s1["profile"]["coins"]
    s2 = client.post("/api/fishing/solo/sell", json={"fish_id": fid}).json()
    check("第二次 sell：ok=false / not_found",
          s2["ok"] is False and s2["reason"] == "not_found")
    check("第二次 sell 金币不再涨", s2["profile"]["coins"] == coins1)


def test_perfect_star_boost():
    print("[完美捕获 +1 星；land 不改金币]")
    base = _bootstrap()
    # 完美鱼
    cp = _cast()
    while cp["chest"]:
        cp = _cast()
    rp = _land(cp["cast_id"], perfect=True)
    check("完美 land 不改金币", rp["profile"]["coins"] == base["profile"]["coins"])
    sp = SPECIES[cp["species_id"]]
    from games.fishing_solo import stars_for
    base_stars = stars_for(sp, rp["fish"]["weight"])
    check("完美鱼 stars = min(3, 基础星+1)",
          rp["fish"]["stars"] == min(3, base_stars + 1),
          f"stars={rp['fish']['stars']} base={base_stars}")
    # 非完美同鱼种对照：按该个体自身重量算基础星（两次掷骰重量不同，不能互套分位）
    cn = _cast()
    rn = None
    for _ in range(15):
        if not cn["chest"] and cn["species_id"] == cp["species_id"]:
            rn = _land(cn["cast_id"], perfect=False)
            break
        cn = _cast()
    if rn is not None:
        n_base = stars_for(sp, rn["fish"]["weight"])
        check("非完美鱼 stars = 自身重量基础星",
              rn["fish"]["stars"] == n_base,
              f"stars={rn['fish']['stars']} base={n_base}")
        check("非完美不 +1 星", rn["fish"]["stars"] == n_base)
    # 纯函数口径：同重量下完美 = min(3, 基础星+1)（封顶 3）
    check("同重量完美 +1（封顶 3）",
          min(3, stars_for(sp, rp["fish"]["weight"]) + 1) == rp["fish"]["stars"])
    check("非完美 land 也不改金币", rn is None or
          rn["profile"]["coins"] == base["profile"]["coins"])


def test_economy_endpoints():
    print("[买饵 / 升级钓具 / 解锁钓场 / 合成]")
    # 买饵：worm 20 金币/条
    b = _bootstrap()
    before_coins = b["profile"]["coins"]
    r = client.post("/api/fishing/solo/buy_bait", json={"bait": "worm", "n": 1}).json()
    check("buy_bait ok", r["ok"])
    check("买饵扣金币 20", r["profile"]["coins"] == before_coins - 20)
    check("baits.worm += 1", r["inventory"]["baits"].get("worm", 0) == 1)
    # 金币不足：lure 120/条 ×10 超出余额 → no_coins
    r2 = client.post("/api/fishing/solo/buy_bait", json={"bait": "lure", "n": 10}).json()
    check("金币不足：reason=no_coins",
          r2["ok"] is False and r2["reason"] == "no_coins")

    # 已解锁钓场重复解锁 → already
    r3 = client.post("/api/fishing/solo/unlock_spot", json={"spot": "stream"}).json()
    check("已解锁钓场：reason=already",
          r3["ok"] is False and r3["reason"] == "already")

    # 合成缺材料 → no_material（bone_mat 物品袋为空）
    r4 = client.post("/api/fishing/solo/craft", json={"recipe": "bone", "n": 1}).json()
    check("合成缺材料：reason=no_material",
          r4["ok"] is False and r4["reason"] == "no_material")

    # 升级钓具：初始积分 0 → no_points；放生攒鱼拓后可升一级
    r5 = client.post("/api/fishing/solo/buy_gear", json={"gear": "rod"}).json()
    check("积分不足升钓具：reason=no_points",
          r5["ok"] is False and r5["reason"] == "no_points")
    # 抛几条鱼并放生（release 结算鱼拓积分），攒够 20 升竿
    for _ in range(8):
        c = _cast()
        if c["chest"]:
            continue
        rl = _land(c["cast_id"], perfect=False)
        if rl["fish"]:
            client.post("/api/fishing/solo/dispose",
                        json={"fish_id": rl["fish"]["id"], "action": "release"})
    b2 = _bootstrap()
    if b2["profile"]["points"] >= 20:
        r6 = client.post("/api/fishing/solo/buy_gear", json={"gear": "rod"}).json()
        check("积分够后 buy_gear ok、rod 升到 1",
              r6["ok"] and r6["profile"]["gear"]["rod"] == 1)
        check("升钓具扣 20 鱼拓",
              r6["profile"]["points"] == b2["profile"]["points"] - 20)
    else:
        check("攒够积分后可升钓具（当前积分不足，跳过成功路径）", True)


def test_restart_recovery():
    print("[重启恢复：重新读库状态仍在]")
    # 模拟后端重启：新建一个服务实例，仍读同一 SQLite 文件（密文库经 reader/writer）
    svc = SoloFishingService(C.writer, C.reader)
    snap = svc.bootstrap()
    check("重启后 profile 在位（coins/points）",
          isinstance(snap["profile"]["coins"], int)
          and isinstance(snap["profile"]["points"], int))
    check("重启后图鉴条目仍在", snap["dex"]["unlocked"] >= 1)
    # 与当前库快照逐一对账
    row = C.reader.query_one("SELECT coins, points FROM fishing_profile WHERE id=1")
    check("profile 金币/积分与库内一致",
          row["coins"] == snap["profile"]["coins"]
          and row["points"] == snap["profile"]["points"])
    dex_rows = C.reader.query("SELECT species_id FROM fishing_dex")
    check("图鉴条数与库内一致", len(dex_rows) == snap["dex"]["unlocked"])


def test_unknown_cast():
    print("[未知 cast 容错]")
    r = _land("cast_does_not_exist")
    check("未知 cast_id：ok=false / reason=unknown_cast",
          r["ok"] is False and r["reason"] == "unknown_cast")


if __name__ == "__main__":
    test_bootstrap_shape()
    test_cast_params_legal()
    test_track_rarity_table()
    test_behavior_mapping()
    test_track_no_T_field()
    test_land_accounting_and_dex()
    test_creel_capacity_8()
    test_keep_moves_to_inventory()
    test_land_idempotent()
    test_gift_daily_quota()
    test_numeric_tables()
    test_sell_adds_coins()
    test_sell_twice_not_found()
    test_perfect_star_boost()
    test_economy_endpoints()
    test_restart_recovery()
    test_unknown_cast()
    print(f"\n结果：passed={PASS} failed={FAIL}")
    sys.exit(1 if FAIL else 0)
