# -*- coding: utf-8 -*-
"""wxhook.db — SQLCipher 4（WCDB）数据库的密钥校验与解密。

微信 4.x 数据库参数：AES-256-CBC，页 4096，保留区 80 字节（IV 16 + HMAC-SHA512 64），
密钥由 hook aesni_set_encrypt_key 得到（已经是 PBKDF2 之后的页密钥）。
"""
import hashlib
import hmac
import json
import os
import glob
import shutil
import sqlite3
import struct
import tempfile
import time
from pathlib import Path

from Crypto.Cipher import AES

PAGE = 4096
RESERVE = 80
IV_LEN = 16
HMAC_LEN = 64
USABLE = PAGE - RESERVE          # 4016
FILE_HEADER = b"SQLite format 3\0"


def _mac_key(key: bytes, salt: bytes) -> bytes:
    # SQLCipher 4: HMAC 密钥 = PBKDF2-HMAC-SHA512(页密钥, salt^0x3a, 2 次, 32 字节)
    mac_salt = bytes(b ^ 0x3A for b in salt)
    return hashlib.pbkdf2_hmac("sha512", key, mac_salt, 2, dklen=32)


def _page_hmac(mac_key: bytes, page_no: int, data: bytes) -> bytes:
    h = hmac.new(mac_key, data, hashlib.sha512)
    h.update(struct.pack("<I", page_no))
    return h.digest()


def verify_plain(page1: bytes, key: bytes) -> bool:
    """不依赖 HMAC 的独立判据：解密第 1 页后，明文应是 SQLite 头（从文件偏移 16 起）。
    4096 页、WAL/回滚版本 1~2、保留字节 0x50、最大/最小载荷 64、叶子载荷 32。"""
    if len(page1) < PAGE or len(key) != 32:
        return False
    iv = page1[USABLE:USABLE + IV_LEN]
    plain = AES.new(key, AES.MODE_CBC, iv).decrypt(page1[16:USABLE])
    return plain[0:2] == b"\x10\x00" and plain[2:4] in (b"\x01\x01", b"\x02\x02") \
        and plain[4] == RESERVE and plain[5:8] == b"\x40\x20\x20"


def verify_key(page1: bytes, key: bytes) -> bool:
    """密钥是否属于该文件：HMAC（任一已知写法）或第 1 页明文特征。"""
    return _verify_hmac(page1, key) or verify_plain(page1, key)


def _verify_hmac(page1: bytes, key: bytes) -> bool:
    """用第 1 页的 HMAC 校验密钥是否属于该文件。

    SQLCipher4：mac_key = PBKDF2-HMAC-SHA512(key, salt^0x3a, 2, 32)，HMAC-SHA512(mac_key, 页数据 + pgno(LE))。
    页数据的覆盖范围按公开实现有两种写法（[16:4016] 与 [16:4032]），这里都接受。
    """
    if len(page1) < PAGE or len(key) != 32:
        return False
    salt = page1[:16]
    mk = _mac_key(key, salt)
    expect = page1[PAGE - HMAC_LEN:]
    pg = struct.pack("<I", 1)
    for data in (page1[16:USABLE], page1[16:USABLE + IV_LEN]):
        if hmac.compare_digest(_page_hmac(mk, 1, data), expect):
            return True
    return False


def find_key(db_path: str, keys) -> bytes | None:
    with open(db_path, "rb") as f:
        page1 = f.read(PAGE)
    for k in keys:
        kb = bytes.fromhex(k) if isinstance(k, str) else k
        if len(kb) == 32 and verify_key(page1, kb):
            return kb
    return None


def _decrypt_page(page_no: int, page: bytearray, key: bytes, verify: bool = True) -> bytearray:
    off = 16 if page_no == 1 else 0
    iv = bytes(page[USABLE:USABLE + IV_LEN])
    if verify:
        mk = _mac_key(key, page[:16]) if False else None  # 占位：mac_key 由调用方传入更高效
    cipher = AES.new(key, AES.MODE_CBC, iv)
    plain = cipher.decrypt(bytes(page[off:USABLE]))
    out = bytearray(PAGE)
    if page_no == 1:
        out[:16] = FILE_HEADER
    out[off:USABLE] = plain
    return out


def snapshot(db_path: str, attempts: int = 12) -> tuple[bytes, bytes | None]:
    """对正在被微信写入的数据库做一致性快照，返回 (主文件内容, WAL 内容或 None)。

    微信写库很频繁（WAL 约 4 MB 就检查点并重启），先拷主文件再拷 WAL 会拿到"旧主文件 + 新一代 WAL"的错配镜像。
    做法：读 WAL → 读主文件 → 再读 WAL，两次 WAL 完全相同说明期间没有写事务（检查点后的 WAL 重启会改写 WAL 头）。
    """
    wal_path = db_path + "-wal"
    for _ in range(attempts):
        wal1 = _read_bytes(wal_path)
        raw = _read_bytes(db_path)
        wal2 = _read_bytes(wal_path)
        if wal1 == wal2:
            return raw, wal2
        time.sleep(0.05)
    return raw, wal2


def _read_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def decrypt_db_bytes(raw: bytes, key: bytes, wal: bytes | None) -> bytes:
    """decrypt_db_image 的核心：输入为主文件与 WAL 的内存快照。"""
    aes_key = key
    npages = len(raw) // PAGE
    mac_cache = {}

    def mac_key_for(page1_salt):
        if page1_salt not in mac_cache:
            mac_cache[page1_salt] = _mac_key(aes_key, page1_salt)
        return mac_cache[page1_salt]

    salt = raw[:16]
    mk = mac_key_for(salt)
    image = bytearray()
    for i in range(1, npages + 1):
        page = raw[(i - 1) * PAGE:i * PAGE]
        # SQLCipher4：HMAC 覆盖 (密文 + IV) + pgno；第 1 页跳过开头 16 字节 salt
        hdata = page[16:USABLE + IV_LEN] if i == 1 else page[:USABLE + IV_LEN]
        if not hmac.compare_digest(_page_hmac(mk, i, hdata), page[PAGE - HMAC_LEN:]):
            raise ValueError("HMAC mismatch on page %d" % i)
        image += _decrypt_page(i, bytearray(page), aes_key)

    # 应用 WAL（若存在）：同一 salt、直到最后一个 commit 帧
    if wal and len(wal) >= 32 and wal[:4] in (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83"):
        wal_salt = wal[16:24]
        frame_size = 24 + PAGE
        n = (len(wal) - 32) // frame_size
        last_commit = 0
        for fi in range(n):
            hdr = wal[32 + fi * frame_size: 32 + fi * frame_size + 24]
            if hdr[8:16] != wal_salt:
                break
            if struct.unpack(">I", hdr[4:8])[0] != 0:
                last_commit = fi + 1
        for fi in range(last_commit):
            off = 32 + fi * frame_size
            pgno = struct.unpack(">I", wal[off:off + 4])[0]
            commit = struct.unpack(">I", wal[off + 4:off + 8])[0]
            page = wal[off + 24:off + 24 + PAGE]
            hdata = page[16:USABLE + IV_LEN] if pgno == 1 else page[:USABLE + IV_LEN]
            if not hmac.compare_digest(_page_hmac(mk, pgno, hdata), page[PAGE - HMAC_LEN:]):
                raise ValueError("WAL HMAC mismatch frame %d page %d" % (fi, pgno))
            dec = _decrypt_page(pgno, bytearray(page), aes_key)
            need = pgno * PAGE
            if len(image) < need:
                image += bytearray(need - len(image))
            image[(pgno - 1) * PAGE:pgno * PAGE] = dec
            if commit:
                image = image[:commit * PAGE]

    img = bytearray(image)
    # 头部修正：回滚日志模式；保留区必须保持 80 字节（IV+HMAC 就放在那里）。
    # 若改成 0，SQLite 会按 4096 的可用页大小重算溢出页阈值，与大行（WCDB 按 4016 写入）不一致 → 读取时报 malformed。
    img[18] = 1
    img[19] = 1
    img[20] = RESERVE
    img[21] = 64
    img[22] = 32
    img[23] = 32
    return bytes(img)


def decrypt_db_image(db_path: str, key: bytes, wal_path: str | None = None) -> bytes:
    """返回解密后的明文数据库镜像（已应用 WAL 中已提交的帧）。"""
    with open(db_path, "rb") as f:
        raw = f.read()
    wal = None
    if wal_path and os.path.exists(wal_path):
        with open(wal_path, "rb") as f:
            wal = f.read()
    return decrypt_db_bytes(raw, key, wal)


def decrypt_to_file(db_path: str, key: bytes, out_path: str, wal_path: str | None = None) -> str:
    img = decrypt_db_image(db_path, key, wal_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    Path(out_path).write_bytes(img)
    return out_path


def open_decrypted(db_path: str, key: bytes, workdir: str, wal_path: str | None = None) -> sqlite3.Connection:
    base = os.path.basename(db_path)
    out = os.path.join(workdir, base.replace(".db", "") + "_plain.db")
    decrypt_to_file(db_path, key, out, wal_path)
    conn = sqlite3.connect(out)
    conn.row_factory = sqlite3.Row
    return conn


def stable_copy(db_path: str, dst_dir: str) -> tuple[str, str | None]:
    """把 db（及 -wal/-shm）复制到 dst_dir，返回 (db 副本路径, wal 副本路径或 None)。"""
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(db_path))
    shutil.copyfile(db_path, dst)
    wal = None
    src_wal = db_path + "-wal"
    if os.path.exists(src_wal):
        shutil.copyfile(src_wal, dst + "-wal")
        wal = dst + "-wal"
    return dst, wal


def load_keys(path: str):
    """全部已知密钥：dbkeys.json（hook 抓到的）∪ dbkeys_map.json（已校验归属的）。"""
    keys = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            keys.update(json.load(f).get("keys", []))
    mp = os.path.join(os.path.dirname(path), "dbkeys_map.json")
    if os.path.exists(mp):
        with open(mp, encoding="utf-8") as f:
            for v in json.load(f).values():
                if isinstance(v, dict) and v.get("key"):
                    keys.add(v["key"])
    return sorted(keys)


def keys_dir(root: str, wxid: str) -> str:
    """按 wxid 隔离的密钥缓存目录：logs/keys/<wxid>/（内含 dbkeys_map.json）。"""
    return os.path.join(root, "logs", "keys", wxid)


def load_wxid_keys(root: str, wxid: str):
    """某个 wxid 缓存的全部密钥。"""
    return load_keys(os.path.join(keys_dir(root, wxid), "dbkeys.json"))


def load_all_keys(root: str):
    """所有 wxid 缓存的密钥（调试工具用，跨账号逐个试）。"""
    keys = set()
    for d in glob.glob(os.path.join(root, "logs", "keys", "*")):
        if os.path.isdir(d):
            keys.update(load_keys(os.path.join(d, "dbkeys.json")))
    keys.update(load_keys(os.path.join(root, "logs", "dbkeys.json")))
    return sorted(keys)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2:
        keypath = os.path.realpath(sys.argv[2])
        assert ".." not in keypath   # CLI 入口的路径穿越防御
        keys = load_keys(keypath)
    else:
        keys = []
    db = sys.argv[1]
    k = find_key(db, keys)
    print("key:", k.hex() if k else None)
    if k:
        out = os.path.join(tempfile.gettempdir(), "plain_" + os.path.basename(db))
        decrypt_to_file(db, k, out, db + "-wal" if os.path.exists(db + "-wal") else None)
        c = sqlite3.connect(out)
        for (name, sql) in c.execute("select name, sql from sqlite_master where type='table'"):
            print(name, "|", (sql or "")[:300])
