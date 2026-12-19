"""双端同步冒烟（P3，可选）：起两个隔离后端，真实 HTTP 跑一次双向 pull/push。

- 端口 8931 / 8932，DATA_DIR = .trash/sync_a | .trash/sync_b，明文库（不碰真实
  DATA_DIR，不杀 8765，不跑 启动.bat）；
- 零付费 API、不启 LLM：仅播种本地行，同步走内容指纹合并；
- 复跑幂等：第二次双向推送应零新增。

运行（仓库根目录）：
    ..\\.venv\\..  # 见下方解释：用系统 Python310 + PYTHONPATH 指 .venv site-packages
    python tools/sync_two_end_smoke.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "backend")
TRASH = os.path.join(ROOT, ".trash")
DIR_A = os.path.join(TRASH, "sync_a")
DIR_B = os.path.join(TRASH, "sync_b")
PORT_A = int(os.environ.get("SMOKE_PORT_A", "8931"))
PORT_B = int(os.environ.get("SMOKE_PORT_B", "8932"))
PAIR_KEY = "smoke-pair-sync"

sys.path.insert(0, BACKEND)
os.environ.setdefault("PYTHONPATH", os.pathsep.join(
    [BACKEND, os.path.join(ROOT, ".venv", "Lib", "site-packages")]))

from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402

PY = sys.executable


def _seed(dir_, *, side):
    """播种分歧数据；返回前关闭写线程/读连接，释放文件锁给子进程。"""
    if os.path.exists(dir_):
        shutil.rmtree(dir_)
    os.makedirs(dir_, exist_ok=True)
    dbp = os.path.join(dir_, "database.db")
    writer = DatabaseWriter(dbp)
    reader = Reader(dbp)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))

    def _do(c):
        c.execute(
            "INSERT INTO messages (session_id, role, content, content_type, timestamp) "
            "VALUES (1, 'user', ?, 'text', '2026-12-09 08:00:00')",
            (f"{side} 独有消息",))
        c.execute(
            "INSERT INTO messages (session_id, role, content, content_type, timestamp) "
            "VALUES (1, 'assistant', '两端共享消息', 'text', '2026-12-09 08:01:00')")
        c.execute(
            "DELETE FROM economy WHERE id=1")
        c.execute(
            "INSERT INTO economy (id, currency_name, balance, total_earned, total_spent, "
            "her_purse, updated_at) VALUES (1, '金币', ?, 0, 0, 200, ?)",
            (1000 if side == "A" else 500,
             "2026-12-09 08:00:00" if side == "A" else "2026-12-09 10:00:00"))
        c.execute(
            "INSERT INTO relationship (persona_id, closeness, trust, first_met_at, "
            "last_active_date, today_gain, days_together, stage, updated_at) "
            "VALUES ('xiaoying', ?, 0.3, '2026-11-01', '2026-12-08', 1.0, ?, 'friend', ?)",
            (40 if side == "A" else 70, 3 if side == "A" else 5,
             "2026-12-09 08:00:00" if side == "A" else "2026-12-09 10:00:00"))
        c.execute(
            "INSERT INTO transactions (type, amount, balance_after, description, "
            "source_event_id, created_at) VALUES (?, 100, ?, '冒烟流水', ?, ?)",
            ("earn" if side == "A" else "spend",
             1000 if side == "A" else 500,
             9001 if side == "A" else 9002,
             "2026-12-09 08:00:00" if side == "A" else "2026-12-09 10:00:00"))
    writer.execute(_do)
    reader.close()
    writer.shutdown()


def _launch(dir_, port, device_id):
    env = dict(os.environ)
    env.update({
        "DATA_DIR": dir_,
        "AIGIRL_DB_ENCRYPT": "0",
        "AIGIRL_SYNC_KEY": PAIR_KEY,
        "AIGIRL_DEVICE_ID": device_id,
        "AIGIRL_PORT": str(port),
        "PYTHONPATH": os.environ["PYTHONPATH"],
        "PYTHONDONTWRITEBYTECODE": "1",
        "TEMP": os.path.join(TRASH, "tmp"),
        "TMP": os.path.join(TRASH, "tmp"),
    })
    os.makedirs(env["TEMP"], exist_ok=True)
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _wait_health(port)
    return proc


def _wait_health(port, timeout=20):
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"端口 {port} 健康检查超时")


def _client(port):
    from sync.client import SyncClient
    return SyncClient(f"http://127.0.0.1:{port}", PAIR_KEY,
                      f"device-{port}")


def _counts(bundle):
    return {k: v["count"] if isinstance(v, dict) else len(v)
            for k, v in (bundle.get("sections") or {}).items()}


def main():
    _seed(DIR_A, side="A")
    _seed(DIR_B, side="B")
    procs = []
    try:
        procs.append(_launch(DIR_A, PORT_A, "device-a"))
        procs.append(_launch(DIR_B, PORT_B, "device-b"))

        ca, cb = _client(PORT_A), _client(PORT_B)

        # 第一次双向：B → A，再 A → B
        bundle_b = cb.pull()
        push_to_a = ca.push(bundle_b)
        bundle_a = ca.pull()
        push_to_b = cb.push(bundle_a)
        print("== 首次双向推送统计 ==")
        print("  B→A:", {k: push_to_a.get(k) for k in ("inserted", "duplicated", "skipped")})
        print("  A→B:", {k: push_to_b.get(k) for k in ("inserted", "duplicated", "skipped")})

        after_a = ca.pull()
        after_b = cb.pull()
        print("== 同步后 A 段条数 ==", _counts(after_a))
        print("== 同步后 B 段条数 ==", _counts(after_b))

        ea = after_a["sections"]["economy"][0]
        ra = after_a["sections"]["relationship"][0]
        print(f"== A 余额={ea['balance']}（应=新者胜 500） "
              f"亲密度={ra['closeness']} stage={ra['stage']} days={ra['days_together']}")

        # 第二次双向：应幂等零新增
        again_a = ca.push(cb.pull())
        again_b = cb.push(ca.pull())
        print("== 二次推送幂等 ==")
        print("  B→A inserted:", again_a["inserted"], " A→B inserted:", again_b["inserted"])
        assert again_a["inserted"] == 0 and again_b["inserted"] == 0, "幂等失败"
        print("OK: 双端同步冒烟通过")
    finally:
        for p in procs:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
