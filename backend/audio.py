"""音频库：用户语音输入与她的 TTS 产物（2026-12-07 语音输入/音频库设计）。

模块化约束（模块仓储制）：audio_clips 表的 SQL 唯一处在本模块；messages 的 SQL
只在 store.py。删除一律软删除（is_deleted=1 + 文件移 data/audio/_trash/，铁律 15，
绝不 os.remove）。库里只存路径 + 转写文本 + 元信息，音频二进制不进数据库（铁律 4）。
文件落 data/audio/，file 列存 /audio/<文件名> 相对路径，绝对 URL 由路由层拼。
V-E 预留：promote_from_tts 把 TTS 缓存产物复制转正（只复制不移动，data/tts/ 清理
逻辑一行不改）；TTS 未落地前无调用方，由测试直接调用验证。
"""
import hashlib
import logging
import os
import re
import shutil
import struct
import uuid

logger = logging.getLogger(__name__)

_NAME_SAFE_RE = re.compile(r'[\\/:*?"<>|\s]')
_TRASH_DIRNAME = "_trash"


# ------------------------------------------------------------------
# WAV 工具（纯标准库，不引 soundfile/ffmpeg；前端自封 16k/16bit/mono WAV）
# ------------------------------------------------------------------
def is_wav(data: bytes) -> bool:
    """RIFF/WAVE 魔数校验（后端不信前端，服务端再闸一遍）。"""
    return len(data) >= 12 and data[0:4] == b"RIFF" and data[8:12] == b"WAVE"


def wav_info(data: bytes) -> dict | None:
    """解析 fmt/data chunk → {sample_rate, channels, bits_per_sample, data_bytes,
    duration_ms}；非 RIFF/WAVE 或格式损坏返回 None。时长按 data 字节数反推，
    不采信前端上报的 duration_ms。"""
    if not is_wav(data):
        return None
    pos = 12
    n = len(data)
    channels = sample_rate = bits = 0
    data_bytes = 0
    while pos + 8 <= n:
        chunk_id = data[pos:pos + 4]
        chunk_size = int.from_bytes(data[pos + 4:pos + 8], "little")
        body = pos + 8
        if chunk_id == b"fmt " and chunk_size >= 16:
            channels = int.from_bytes(data[body + 2:body + 4], "little")
            sample_rate = int.from_bytes(data[body + 4:body + 8], "little")
            bits = int.from_bytes(data[body + 14:body + 16], "little")
        elif chunk_id == b"data":
            data_bytes = chunk_size
        # WAV chunk 按偶数字节对齐
        pos = body + chunk_size + (chunk_size & 1)
    if not sample_rate or not channels:
        return None
    byte_rate = sample_rate * channels * (bits // 8 or 1)
    duration_ms = int(data_bytes / byte_rate * 1000) if byte_rate else 0
    return {"sample_rate": sample_rate, "channels": channels,
            "bits_per_sample": bits, "data_bytes": data_bytes,
            "duration_ms": duration_ms}


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000, channels: int = 1,
               bits_per_sample: int = 16, sample_fmt: str = "int16") -> bytes:
    """给 Float32 / int16 PCM 封 44 字节标准 RIFF/WAVE 头。

    sample_fmt='float32'：把 [-1,1] Float32 样本裁剪量化成 16bit 小端；
    sample_fmt='int16'：入参即 16bit 小端 PCM，原样封装。无重采样/转码。
    """
    if sample_fmt == "float32":
        if len(pcm) % 4:
            raise ValueError("Float32 PCM 字节数须为 4 的倍数")
        count = len(pcm) // 4
        samples = struct.unpack(f"<{count}f", pcm)
        out = bytearray()
        for s in samples:
            v = max(-1.0, min(1.0, s))
            out += struct.pack("<h", int(v * 32767))
        pcm16 = bytes(out)
        bits_per_sample = 16
    else:
        pcm16 = pcm
    byte_rate = sample_rate * channels * bits_per_sample // 8
    block_align = channels * bits_per_sample // 8
    data_len = len(pcm16)
    header = (
        b"RIFF" + struct.pack("<I", 36 + data_len) + b"WAVE"
        + b"fmt " + struct.pack("<I", 16)
        + struct.pack("<HHI", 1, channels, sample_rate)
        + struct.pack("<I", byte_rate)
        + struct.pack("<HH", block_align, bits_per_sample)
        + b"data" + struct.pack("<I", data_len)
    )
    return header + pcm16


def _safe_name(name: str, fallback: str) -> str:
    stem = _NAME_SAFE_RE.sub("_", str(name or "")).strip("_")[:24]
    return stem or fallback


class AudioLibrary:
    def __init__(self, writer, reader, audio_dir, config=None):
        self.writer = writer
        self.reader = reader
        self.dir = audio_dir
        self._cfg = config

    # ------------------------------------------------------------------
    # 路径辅助
    # ------------------------------------------------------------------
    def _abs(self, rel_file: str) -> str:
        """相对 /audio/<name> → 磁盘绝对路径；basename 兜底防路径穿越。"""
        return os.path.join(self.dir, os.path.basename(rel_file or ""))

    def abs_path(self, rel_file: str) -> str:
        """公开别名：路由/后台任务按 /audio/<name> 取磁盘路径。"""
        return self._abs(rel_file)

    def _trash_dir(self) -> str:
        return os.path.join(self.dir, _TRASH_DIRNAME)

    @staticmethod
    def rel_url(filename: str) -> str:
        return f"/audio/{filename}"

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_items(self, limit: int = 100) -> list[dict]:
        """面板列表：软删不可见（铁律 15），新→旧。"""
        limit = max(1, min(int(limit or 100), 500))
        return self.reader.query(
            "SELECT id, name, file, transcript, source, engine, message_id, "
            "duration_ms, file_hash, is_favorite, use_count, created_at "
            "FROM audio_clips WHERE is_deleted=0 ORDER BY id DESC LIMIT ?",
            (limit,))

    def get(self, clip_id: int) -> dict | None:
        if not clip_id:
            return None
        return self.reader.query_one(
            "SELECT id, name, file, transcript, source, engine, message_id, "
            "duration_ms, file_hash, is_favorite, use_count, created_at "
            "FROM audio_clips WHERE id=? AND is_deleted=0", (int(clip_id),))

    def get_by_message_id(self, message_id: int) -> dict | None:
        if not message_id:
            return None
        return self.reader.query_one(
            "SELECT id, name, file, transcript, source, engine, message_id, "
            "duration_ms, file_hash, is_favorite, use_count, created_at "
            "FROM audio_clips WHERE message_id=? AND is_deleted=0 ORDER BY id DESC LIMIT 1",
            (int(message_id),))

    def find_by_hash(self, file_hash: str) -> dict | None:
        """同字节音频的活记录；软删行不算（删过重收视为想要回来，走正常入库）。"""
        if not file_hash:
            return None
        return self.reader.query_one(
            "SELECT id, name, file, file_hash FROM audio_clips "
            "WHERE is_deleted=0 AND file_hash=? ORDER BY id ASC LIMIT 1",
            (file_hash,))

    def daily_used_ms(self) -> int:
        """当日已用语音秒数（本地日口径；created_at 原生 UTC，比较时折算 localtime）。"""
        row = self.reader.query_one(
            "SELECT COALESCE(SUM(duration_ms), 0) AS ms FROM audio_clips "
            "WHERE source='user' AND is_deleted=0 "
            "AND date(created_at,'localtime')=date('now','localtime')")
        return int(row["ms"]) if row else 0

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def add_clip(self, *, name: str = "", rel_file: str = "", transcript: str = "",
                 source: str = "user", engine: str = "", message_id: int | None = None,
                 duration_ms: int = 0, file_hash: str = "") -> int:
        def _do(conn):
            cur = conn.execute(
                "INSERT INTO audio_clips (name, file, transcript, source, engine, "
                "message_id, duration_ms, file_hash) VALUES (?,?,?,?,?,?,?,?)",
                (name, rel_file, transcript, source, engine, message_id,
                 int(duration_ms or 0), file_hash))
            return cur.lastrowid
        return self.writer.execute(_do)

    def update_transcript(self, clip_id: int, text: str) -> None:
        def _do(conn):
            conn.execute("UPDATE audio_clips SET transcript=? WHERE id=?",
                         (text or "", int(clip_id)))
        self.writer.execute(_do)

    def bind_message(self, clip_id: int, message_id: int) -> None:
        def _do(conn):
            conn.execute("UPDATE audio_clips SET message_id=? WHERE id=?",
                         (int(message_id), int(clip_id)))
        self.writer.execute(_do)

    def set_favorite(self, clip_id: int, favorite: bool) -> dict | None:
        def _do(conn):
            cur = conn.execute(
                "UPDATE audio_clips SET is_favorite=? WHERE id=? AND is_deleted=0",
                (1 if favorite else 0, int(clip_id)))
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT id, is_favorite FROM audio_clips WHERE id=?",
                (int(clip_id),)).fetchone()
            return dict(row) if row else None
        return self.writer.execute(_do)

    async def mark_used_async(self, clip_id: int) -> None:
        """「拉取再发送」计数 +1（async 通道，聊天热路径不阻塞）。"""
        if not clip_id:
            return
        await self.writer.execute_async(
            lambda c: c.execute(
                "UPDATE audio_clips SET use_count=use_count+1 WHERE id=?",
                (int(clip_id),)))

    # ------------------------------------------------------------------
    # 落盘 / 软删除
    # ------------------------------------------------------------------
    def write_user_file(self, data: bytes) -> str:
        """用户语音落盘（调用方走 asyncio.to_thread）；返回 /audio/<文件名> 相对路径。"""
        fname = f"in_{uuid.uuid4().hex[:12]}.wav"
        with open(os.path.join(self.dir, fname), "wb") as f:
            f.write(data)
        return self.rel_url(fname)

    def _move_to_trash(self, rel_file: str) -> None:
        src = self._abs(rel_file)
        if not os.path.isfile(src):
            return
        os.makedirs(self._trash_dir(), exist_ok=True)
        base = os.path.basename(rel_file)
        dst = os.path.join(self._trash_dir(), base)
        if os.path.exists(dst):
            stem, ext = os.path.splitext(base)
            dst = os.path.join(self._trash_dir(),
                               f"{stem}_{uuid.uuid4().hex[:6]}{ext}")
        shutil.move(src, dst)  # 软删除：移垃圾目录，绝不 os.remove

    def soft_delete(self, clip_id: int) -> bool:
        row = self.get(clip_id)
        if row is None:
            return False

        def _do(conn):
            cur = conn.execute(
                "UPDATE audio_clips SET is_deleted=1 WHERE id=? AND is_deleted=0",
                (int(clip_id),))
            return cur.rowcount > 0
        ok = bool(self.writer.execute(_do))
        if ok:
            self._move_to_trash(row["file"])
        return ok

    # ------------------------------------------------------------------
    # 收藏（用户侧，第一期）
    # ------------------------------------------------------------------
    def collect_clip(self, clip_id: int, transcript: str = "",
                     name: str = "") -> dict | None:
        """把已入库的音频行收进收藏夹。

        - 已是活收藏行 → 返回 duplicate=True（幂等）；
        - file_hash 命中其他活行 → 复用那行（同字节音频只留一行活记录）；
        - 其余：置收藏、落名；若文件还在 data/tts/（TTS 转正预留分支）则复制进
          data/audio/。第一期无 TTS，该分支走不到，TODO 标明等 TTS 接入后由
          TTS 侧填 engine。
        """
        row = self.get(clip_id)
        if row is None:
            return None
        if row["is_favorite"]:
            return {"id": row["id"], "name": row["name"], "duplicate": True}
        if row["file_hash"]:
            hit = self.find_by_hash(row["file_hash"])
            if hit and hit["id"] != row["id"]:
                return {"id": hit["id"], "name": hit["name"], "duplicate": True}

        safe = _safe_name(name, f"audio_{row['id']}")
        # TODO(V-E 预留)：若 row.file 指向 data/tts/（TTS 产物缓存），此处 shutil.copy2
        # 复制进 self.dir 并更新 row.file；TTS 未落地前没有这条路径。engine 待 TTS 侧填。
        def _do(conn):
            conn.execute(
                "UPDATE audio_clips SET is_favorite=1, name=? WHERE id=?",
                (safe, int(row["id"])))
        self.writer.execute(_do)
        return {"id": row["id"], "name": safe, "duplicate": False}

    def promote_from_tts(self, tts_abs_path: str, transcript: str, engine: str,
                         name: str = "") -> int | None:
        """V-E 预留：TTS 缓存产物 → 音频库转正（source='her'）。

        只 shutil.copy2 复制，不移动、不清理 data/tts/；file_hash 命中已有活行则复用。
        调用方：TTS 合成成功后由 tts.manager 转正（2026-12-08 T-A/T-B 接入）。
        """
        if not os.path.isfile(tts_abs_path):
            return None
        with open(tts_abs_path, "rb") as f:
            data = f.read()
        info = wav_info(data) or {}
        duration_ms = int(info.get("duration_ms") or 0)
        digest = hashlib.sha256(data).hexdigest()
        hit = self.find_by_hash(digest)
        if hit:
            # 复用旧行时，若旧行 duration_ms 为 0/NULL（历史 0 值行）顺手补上
            if not hit.get("duration_ms"):
                def _backfill(conn):
                    conn.execute(
                        "UPDATE audio_clips SET duration_ms=? WHERE id=? "
                        "AND (duration_ms IS NULL OR duration_ms=0)",
                        (duration_ms, int(hit["id"])))
                self.writer.execute(_backfill)
            return hit["id"]
        ext = os.path.splitext(tts_abs_path)[1].lower() or ".mp3"
        safe = _safe_name(name, "tts")
        fname = f"{safe}_{digest[:8]}{ext}"
        shutil.copy2(tts_abs_path, os.path.join(self.dir, fname))
        return self.add_clip(
            name=safe, rel_file=self.rel_url(fname), transcript=transcript or "",
            source="her", engine=engine or "", duration_ms=duration_ms,
            file_hash=digest)

    # ------------------------------------------------------------------
    # 每日清理（挂 proactive.bind_daily，不另起定时器；收藏行永不自动清）
    # ------------------------------------------------------------------
    def cleanup_daily(self) -> None:
        # 库功能总闸：enabled=False = 暂停音频库自动清理（保护数据，不清不删任何行）；
        # 列表/收藏/播放/拉取再发送一律照常可用。收藏行本来也豁免自动清理。
        if self._cfg is not None and not self._cfg.get("voice.library.enabled", True):
            return
        if self._cfg is not None:
            keep_days = int(self._cfg.get("voice.library.keep_days", 180) or 0)
            max_items = int(self._cfg.get("voice.library.max_items", 500) or 0)
        else:
            keep_days, max_items = 180, 500

        # 1) 超龄未收藏 → 软删除 + 移垃圾目录
        if keep_days > 0:
            stale = self.reader.query(
                "SELECT id, file FROM audio_clips WHERE is_deleted=0 AND is_favorite=0 "
                "AND created_at < datetime('now', ?)", (f"-{keep_days} days",))
            for r in stale:
                self.soft_delete(r["id"])

        # 2) 总量超上限 → 按 created_at 淘汰最旧的未收藏行（收藏行豁免）
        if max_items > 0:
            total = self.reader.query_one(
                "SELECT COUNT(*) AS c FROM audio_clips WHERE is_deleted=0")["c"]
            while total > max_items:
                old = self.reader.query_one(
                    "SELECT id, file FROM audio_clips WHERE is_deleted=0 "
                    "AND is_favorite=0 ORDER BY created_at ASC, id ASC LIMIT 1")
                if old is None:
                    break
                self.soft_delete(old["id"])
                total -= 1
