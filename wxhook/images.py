# -*- coding: utf-8 -*-
"""wxhook.images — 把微信 4.1 缓存的图片（msg\\attach\\<md5(会话)>\\<yyyy-mm>\\Img\\*.dat）解密成普通图片并保存到目录。

.dat 布局（Weixin.dll 4.1.12.55：0xA7E640 解析头，0x48A55B0 做 AES；已用已知图片逐字节验证）：
    [0:6]   签名 07 08 56 32 08 07（第 3、4 字节是 ASCII "V2"）
    [6:10]  u32 AES 区明文长度 aes_size（目前都是 0x400）
    [10:14] u32 XOR 区长度 xor_size
    [14]    填充字节
    正文    AES-128-ECB 密文，长度 (aes_size & ~15) + 16（PKCS7，明文恰为整块时也补一整块）
            随后 xor_size 字节 = 明文 ^ 单字节 XOR 密钥
    同一张图最多三个变体：<name>.dat（中图）、<name>_h.dat（高清/原图）、<name>_t.dat（缩略图）。
    <name> 是 32 个十六进制字符，存在消息库该行的 packed_info_data 里（字段 3 → 字段 4）。
密钥（账号级）：AES 密钥 = 32 字符密钥串的前 16 字节，XOR 字节另取；两样由网关从账号对象读出（gateway.js 的 imgkey RPC），
缓存在 logs/imgkey.json（敏感）。
格式：高清/原图是 jpg / png，缩略图基本是 jpg，中图很多是微信私有的 wxgf（HEVC 一帧，默认用 PyAV 解码后存成 jpg；解不了就原样保存）。
"""
from __future__ import annotations

import glob
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import time
from pathlib import Path

from Crypto.Cipher import AES

DAT_SIG = b"\x07\x08\x56\x32\x08\x07"
V1_KEY = b"cfcd208495d565ef"          # 旧版（无签名）缓存的固定 AES 密钥（0xA7EC10 的常量前 16 字节）
VARIANTS = ("hd", "mid", "thumb")     # 保存时的优先顺序
_SUFFIX = {"mid": "", "hd": "_h", "thumb": "_t"}
_NAME_RE = re.compile(r"^[0-9a-f]{32}$")


class ImageError(RuntimeError):
    pass


# ---- 格式识别 ---------------------------------------------------------------------
def sniff_image(data: bytes) -> str:
    """按文件头判断图片格式，返回扩展名（jpg/png/gif/webp/bmp/wxgf）；认不出返回 ''。"""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"wxgf":
        return "wxgf"
    if data[:2] == b"BM":
        return "bmp"
    return ""


# ---- .dat 解密 ---------------------------------------------------------------------
def parse_dat_header(data: bytes) -> dict | None:
    """V2 头；不是 V2（没有签名）返回 None。"""
    if len(data) < 15 or data[:6] != DAT_SIG:
        return None
    aes_size, xor_size = struct.unpack_from("<II", data, 6)
    stored = (aes_size & ~0xF) + 0x10
    if aes_size > len(data) or 15 + stored + xor_size > len(data):
        raise ImageError("dat header does not match file size (truncated download?)")
    return {"aes_size": aes_size, "xor_size": xor_size, "stored": stored}


def decrypt_dat(data: bytes, key16: bytes, xor_key: int) -> bytes:
    """解密一个 V2 .dat（整个文件内容）。"""
    h = parse_dat_header(data)
    if h is None:
        return decrypt_dat_v1(data)
    pt = AES.new(key16, AES.MODE_ECB).decrypt(data[15:15 + h["stored"]])
    pad = pt[-1]
    if not (1 <= pad <= 16) or pt[-pad:] != bytes([pad]) * pad:
        raise ImageError("bad AES padding (wrong key?)")
    pt = pt[:-pad]
    if len(pt) != h["aes_size"]:
        raise ImageError("AES section length mismatch")
    body = data[15 + h["stored"]: 15 + h["stored"] + h["xor_size"]]
    return pt + bytes(b ^ xor_key for b in body)


def decrypt_dat_v1(data: bytes, xor_key: int | None = None) -> bytes:
    """旧版无签名缓存：前 min(长度, 0x400) 字节 AES（固定密钥），其余单字节 XOR。

    XOR 字节未知时按"解出来像不像完整图片"逐个试（本机没有这类文件，未经实测）。
    """
    n = len(data)
    aes_size = min(n, 0x400)
    head = AES.new(V1_KEY, AES.MODE_ECB).decrypt(data[:aes_size])
    ext = sniff_image(head)
    body = data[aes_size:]
    if xor_key is not None:
        return head + bytes(b ^ xor_key for b in body)
    tail_markers = {"jpg": b"\xff\xd9", "png": b"IEND\xaeB`\x82", "gif": b"\x00;"}.get(ext)
    if not tail_markers or len(body) < len(tail_markers):
        raise ImageError("cannot determine the XOR key of a legacy dat file")
    for k in range(256):
        tail = bytes(b ^ k for b in body[-len(tail_markers):])
        if tail == tail_markers:
            return head + bytes(b ^ k for b in body)
    raise ImageError("no XOR key produces a valid image (legacy dat)")


# ---- wxgf（微信私有的中图格式）------------------------------------------------------
def wxgf_decode(data: bytes):
    """wxgf = 小文件头 + HEVC 裸流（起始码 00 00 00 01）。用 PyAV 解出第一帧，返回 (PIL 图像, 总帧数)。

    动图会解出多帧，这里只取第一帧。
    """
    try:
        import av
    except ImportError as e:
        raise ImageError("decoding wxgf needs PyAV (uv pip install av)") from e
    start = data.find(b"\x00\x00\x00\x01")
    if start < 0:
        raise ImageError("wxgf: no HEVC start code found")
    fd, path = tempfile.mkstemp(suffix=".265")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data[start:])
        img, frames = None, 0
        c = av.open(path, format="hevc")
        try:
            for frame in c.decode(c.streams.video[0]):
                frames += 1
                if img is None:
                    img = frame.to_image()
        finally:
            c.close()
    except av.AVError as e:
        raise ImageError("wxgf: HEVC decode failed: %s" % e) from e
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if img is None:
        raise ImageError("wxgf: no frame decoded")
    return img, frames


def encode_image(img, ext: str) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG" if ext == "jpg" else "PNG", **({"quality": 95} if ext == "jpg" else {}))
    return buf.getvalue()


# ---- packed_info_data --------------------------------------------------------------
def _varint(b: bytes, i: int) -> tuple[int, int]:
    v, shift = 0, 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << shift
        if not c & 0x80:
            return v, i
        shift += 7


def pb_fields(b: bytes):
    """迭代 protobuf 字段：(字段号, 线路类型, 值)。长度类型的值是 bytes。遇到不认识的类型就停。"""
    i = 0
    while i < len(b):
        try:
            tag, i = _varint(b, i)
        except IndexError:
            return
        no, wt = tag >> 3, tag & 7
        try:
            if wt == 0:
                v, i = _varint(b, i)
                yield no, wt, v
            elif wt == 2:
                n, i = _varint(b, i)
                yield no, wt, bytes(b[i:i + n])
                i += n
            elif wt == 5:
                yield no, wt, bytes(b[i:i + 4])
                i += 4
            elif wt == 1:
                yield no, wt, bytes(b[i:i + 8])
                i += 8
            else:
                return
        except IndexError:
            return


def parse_packed_info(data: bytes | None) -> dict:
    """解析图片消息的 packed_info_data：{"kind", "thumb_width", "mid_width", "file"(缓存文件名)}。"""
    out: dict = {}
    for no, wt, v in pb_fields(data or b""):
        if no == 3 and wt == 2:
            for n2, w2, v2 in pb_fields(v):
                if w2 == 0:
                    out[{1: "thumb_width", 2: "mid_width"}.get(n2, "f%d" % n2)] = v2
                elif n2 == 4 and w2 == 2:
                    out["file"] = v2.decode("ascii", "replace")
        elif wt == 0 and no <= 2:
            out[{1: "kind", 2: "f2"}.get(no, "f%d" % no)] = v
    return out


def attach_dir(storage_root: str, chat: str) -> str:
    """会话的缓存目录：<数据目录>\\msg\\attach\\<md5(会话 id)>。storage_root 是 db_storage 的路径。"""
    return os.path.join(os.path.dirname(os.path.normpath(storage_root)), "msg", "attach", hashlib.md5(chat.encode()).hexdigest())


# ---- 保存 --------------------------------------------------------------------------
class ImageStore:
    """按会话 + svrid 找到缓存文件、解密并保存。out_dir 默认是 <项目根>\\images\\<会话 id>\\。"""

    def __init__(self, root: str, client, storage_root: str | None = None, out_dir: str | None = None, wxgf_format: str = "jpg"):
        self.root = root
        self.client = client
        self.storage_root = storage_root or client.storage_root
        self.out_dir = out_dir or os.path.join(root, "images")
        self.key_path = os.path.join(root, "logs", "imgkey.json")
        self.wxgf_format = wxgf_format      # wxgf 中图转成 jpg / png；None 或 "" 表示原样保存
        self._key = None

    # 密钥：logs/imgkey.json 里有就用，没有就让网关从账号对象读
    def key(self) -> tuple[bytes, int]:
        if self._key is not None:
            return self._key
        if os.path.exists(self.key_path):
            try:
                with open(self.key_path, encoding="utf-8") as f:
                    d = json.load(f)
                if _NAME_RE.match(d.get("key", "")) and isinstance(d.get("xor"), int):
                    self._key = (d["key"].encode()[:16], d["xor"] & 0xFF)
                    return self._key
            except (ValueError, OSError):
                pass
        from .client import GatewayError
        try:
            r = self.client.call("imgkey")
        except GatewayError as e:
            raise ImageError("image key unavailable: %s" % e) from e
        key = str(r.get("key") or "")
        if not _NAME_RE.match(key):
            raise ImageError("gateway returned an unexpected image key")
        self._key = (key.encode()[:16], int(r.get("xor") or 0) & 0xFF)
        os.makedirs(os.path.dirname(self.key_path), exist_ok=True)
        Path(self.key_path).write_text(
            json.dumps({"key": key, "xor": self._key[1], "src": "gateway imgkey (account object); sensitive"}, indent=1),
            encoding="utf-8")
        return self._key

    def dat_paths(self, chat: str, name: str, create_time: int | None = None) -> dict:
        """各个变体的缓存文件路径（只列存在的）。月份目录按消息时间推算，找不到就扫全部月份。"""
        base = attach_dir(self.storage_root, chat)
        months = [time.strftime("%Y-%m", time.localtime(create_time))] if create_time else []
        months += [m for m in sorted(os.listdir(base)) if re.fullmatch(r"\d{4}-\d{2}", m)] if os.path.isdir(base) else []
        found = {}
        seen = set()
        for m in months:
            if m in seen:
                continue
            seen.add(m)
            for variant in VARIANTS:
                if variant in found:
                    continue
                p = os.path.join(base, m, "Img", name + _SUFFIX[variant] + ".dat")
                if os.path.isfile(p) and os.path.getsize(p) >= 15:
                    found[variant] = p
            if len(found) == len(VARIANTS):
                break
        return found

    def decrypt_file(self, path: str) -> tuple[bytes, str]:
        key16, xk = self.key()
        with open(path, "rb") as f:
            data = decrypt_dat(f.read(), key16, xk)
        ext = sniff_image(data)
        if not ext:
            raise ImageError("decrypted data is not a recognised image: %s" % os.path.basename(path))
        return data, ext

    def _write(self, chat: str, stem: str, variant: str, data: bytes, ext: str, out_dir: str | None = None) -> str:
        if out_dir is None:
            d = os.path.join(self.out_dir, re.sub(r'\\\/:*?"<>|]', "_", chat))
        else:
            d = str(out_dir)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "%s_%s.%s" % (stem, variant, ext))
        Path(path).write_bytes(data)
        return os.path.abspath(path)

    def save_by_name(self, chat: str, name: str, stem: str | None = None, create_time: int | None = None,
                     variant: str = "best", wait: float = 0.0, out_dir: str | None = None) -> list[dict]:
        """已知缓存文件名时直接保存。variant: best（高清 → 中图 → 缩略图，优先常见格式）| hd | mid | thumb | all。"""
        if not _NAME_RE.match(name or ""):
            raise ImageError("bad cache file name")
        deadline = time.time() + max(0.0, wait)
        while True:
            paths = self.dat_paths(chat, name, create_time)
            if paths or time.time() >= deadline:
                break
            time.sleep(1.0)
        if not paths:
            raise ImageError("image not downloaded yet (WeChat downloads it when the chat is opened, or later)")
        want = list(VARIANTS) if variant in ("all", "best") else [variant]
        out = []
        for v in want:
            if v not in paths:
                continue
            data, ext = self.decrypt_file(paths[v])
            extra = {}
            if ext == "wxgf" and self.wxgf_format:
                # 中图常见格式：HEVC 一帧。能解就转成常见格式，解不了就原样保存
                try:
                    img, frames = wxgf_decode(data)
                    ext = "jpg" if self.wxgf_format == "jpg" else "png"
                    data = encode_image(img, ext)
                    extra = {"source_format": "wxgf", "frames": frames}
                except ImageError as e:
                    extra = {"source_format": "wxgf", "note": str(e)}
            out.append({"path": self._write(chat, stem or name, v, data, ext, out_dir=out_dir), "variant": v, "format": ext,
                        "size": len(data), "dat": paths[v], "md5": hashlib.md5(data).hexdigest(), **extra})
        if not out:
            raise ImageError("variant %r not cached (have: %s)" % (variant, ", ".join(paths)))
        if variant != "best":
            return out
        out.sort(key=lambda o: (o["format"] == "wxgf", VARIANTS.index(o["variant"])))
        return out

    def save(self, chat: str, svrid: str, variant: str = "best", wait: float = 0.0,
             out_dir: str | None = None) -> list[dict]:
        """按会话 + svrid 找到图片消息（本地库里的 packed_info_data 给出缓存文件名），解密并保存。

        微信写库到解密副本可见有十几秒延迟；缓存文件要等微信下载。wait 是为这两件事最多等待的秒数。
        out_dir：保存目录（默认 <项目根>\images\<会话>）；给定时存到自己指定的目录，文件名仍为 <svrid>_<变体>.<扩展名>。
        返回 [{"path", "variant", "format", "size", "dat", "md5", "chat", "svrid", "thumb_width", "mid_width"}]。
        """
        ms = self.client.messages
        deadline = time.time() + max(0.0, wait)
        row = None
        while True:
            with ms.lock:       # sqlite3.Row 自己持有数据，出了锁还能用
                ms.refresh()
                loc = ms.find_table(chat)
                if loc is not None:
                    row = loc[0].execute('select * from "%s" where server_id = ? limit 1' % loc[1], (int(svrid),)).fetchone()
            if row is not None or time.time() >= deadline:
                break
            time.sleep(2.0)
        if row is None:
            raise ImageError("message %s not found in the local database for %s yet" % (svrid, chat))
        keys = row.keys()
        info = parse_packed_info(row["packed_info_data"] if "packed_info_data" in keys else None)
        if not info.get("file"):
            raise ImageError("message %s has no cached-image name (not an image message?)" % svrid)
        create_time = int(row["create_time"]) if "create_time" in keys else 0
        out = self.save_by_name(chat, info["file"], stem=str(svrid), create_time=create_time, variant=variant,
                                wait=max(0.0, deadline - time.time()), out_dir=out_dir)
        for o in out:
            o.update(chat=chat, svrid=str(svrid), thumb_width=info.get("thumb_width"), mid_width=info.get("mid_width"))
        return out


__all__ = ["ImageError", "ImageStore", "attach_dir", "decrypt_dat", "parse_dat_header", "parse_packed_info",
           "pb_fields", "sniff_image", "wxgf_decode", "VARIANTS"]
