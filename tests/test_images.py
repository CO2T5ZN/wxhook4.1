# -*- coding: utf-8 -*-
"""图片缓存（.dat）解密与保存的单元测试：用已知密钥构造样本，不依赖微信。"""
import hashlib
import os
import struct

import pytest
from Crypto.Cipher import AES

from wxhook.images import (ImageError, ImageStore, attach_dir, decrypt_dat, parse_dat_header, parse_packed_info,
                           sniff_image)

KEY16 = b"0123456789abcdef"
XOR = 0x2D
PNG_MAGIC = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"


def make_dat(plain: bytes, key16: bytes = KEY16, xor_key: int = XOR, aes_size: int = 1024) -> bytes:
    """按微信 V2 布局加密：AES-ECB(PKCS7) 前 aes_size 字节 + 单字节 XOR 其余。"""
    cipher = AES.new(key16, AES.MODE_ECB)
    head = plain[:aes_size]
    pad = 16 - len(head) % 16 or 16
    enc = cipher.encrypt(head + bytes([pad]) * pad)
    body = bytes(b ^ xor_key for b in plain[aes_size:])
    return b"\x07\x08\x56\x32\x08\x07" + struct.pack("<II", aes_size, len(body)) + b"\x01" + enc + body


def test_sniff():
    assert sniff_image(b"\xff\xd8\xff\xe0") == "jpg"
    assert sniff_image(PNG_MAGIC) == "png"
    assert sniff_image(b"wxgf\x00\x01") == "wxgf"
    assert sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert sniff_image(b"hello") == ""


def test_header_and_roundtrip():
    plain = PNG_MAGIC + bytes(range(256)) * 12
    data = make_dat(plain)
    h = parse_dat_header(data)
    assert h == {"aes_size": 1024, "xor_size": len(plain) - 1024, "stored": 1040}
    assert len(data) == 15 + 1040 + len(plain) - 1024
    assert decrypt_dat(data, KEY16, XOR) == plain
    assert sniff_image(decrypt_dat(data, KEY16, XOR)) == "png"


def test_small_image_only_aes():
    plain = b"\xff\xd8\xff\xe0" + b"\x11" * 600
    data = make_dat(plain, aes_size=len(plain))
    assert decrypt_dat(data, KEY16, XOR) == plain


def test_wrong_key_and_truncated():
    data = make_dat(PNG_MAGIC + b"\x22" * 3000)
    with pytest.raises(ImageError):
        decrypt_dat(data, b"ffffffffffffffff", XOR)
    with pytest.raises(ImageError):
        parse_dat_header(data[:-5])


def test_legacy_v1_roundtrip():
    plain = b"\xff\xd8\xff\xe0" + b"\x33" * 2500 + b"\xff\xd9"
    head = AES.new(b"cfcd208495d565ef", AES.MODE_ECB).encrypt(plain[:1024])
    data = head + bytes(b ^ 0x5A for b in plain[1024:])
    assert parse_dat_header(data) is None
    assert decrypt_dat(data, KEY16, XOR) == plain      # 没有签名 → 自动走旧版解密（XOR 字节靠结尾标记试出来）


def test_parse_packed_info():
    name = b"653a477b0ff4a2a4888b3309f31b0349"
    info = parse_packed_info(b"\x08\x03\x10q\x1a(\x08\xb4\x01\x10\xc0\x02\" " + name)
    assert info == {"kind": 3, "f2": 113, "thumb_width": 180, "mid_width": 320, "file": name.decode()}
    info = parse_packed_info(b"\x08\x03\x10\x83\x07\x1a\x22\x22\x20" + name + b"X\x00")     # 还没下载的图片：只有文件名
    assert info == {"kind": 3, "f2": 899, "file": name.decode()}
    assert parse_packed_info(None) == {}


def test_attach_dir():
    d = attach_dir(r"D:\x\wxid_1_2\db_storage", "filehelper")
    assert d == os.path.join("D:\\x\\wxid_1_2", "msg", "attach", hashlib.md5(b"filehelper").hexdigest())


class _FakeClient:
    storage_root = None

    def call(self, *a, **k):
        raise AssertionError("key must come from logs/imgkey.json")


def test_store_save_by_name(tmp_path):
    storage_root = str(tmp_path / "wxid_1" / "db_storage")
    name = "ab" * 16
    plain = PNG_MAGIC + bytes(2500)
    img_dir = os.path.join(attach_dir(storage_root, "filehelper"), "2026-12", "Img")
    os.makedirs(img_dir)
    for suffix, content in (("", make_dat(plain)), ("_h", make_dat(plain)), ("_t", make_dat(b"\xff\xd8\xff" + bytes(1500), aes_size=1503))):
        with open(os.path.join(img_dir, name + suffix + ".dat"), "wb") as f:
            f.write(content)
    logs = tmp_path / "logs"
    logs.mkdir()
    # 密钥串是 32 个十六进制字符，前 16 个才是 AES 密钥
    (logs / "imgkey.json").write_text('{"key": "%s", "xor": %d}' % (KEY16.decode() * 2, XOR), encoding="utf-8")
    _FakeClient.storage_root = storage_root
    store = ImageStore(str(tmp_path), _FakeClient())
    out = store.save_by_name("filehelper", name, stem="12345", create_time=1796218918)
    assert [o["variant"] for o in out] == ["hd", "mid", "thumb"]       # best：常见格式里按 高清 → 中图 → 缩略图
    assert out[0]["format"] == "png" and out[2]["format"] == "jpg"
    with open(out[0]["path"], "rb") as f:
        assert f.read() == plain
    assert out[0]["path"].startswith(os.path.join(str(tmp_path), "images", "filehelper", "12345_hd."))
    assert [o["variant"] for o in store.save_by_name("filehelper", name, stem="x", variant="thumb")] == ["thumb"]
    with pytest.raises(ImageError):
        store.save_by_name("filehelper", "cd" * 16, stem="y")


def test_save_out_dir(tmp_path):
    """save_by_name 的 out_dir 覆盖：文件落到指定目录，不再用默认 images/<会话>/。"""
    storage_root = str(tmp_path / "wxid_1" / "db_storage")
    name = "cd" * 16
    img_dir = os.path.join(attach_dir(storage_root, "filehelper"), "2026-12", "Img")
    os.makedirs(img_dir)
    thumb = make_dat(bytes([0xff, 0xd8, 0xff]) + bytes(1500), aes_size=1503)
    with open(os.path.join(img_dir, name + "_t.dat"), "wb") as f:
        f.write(thumb)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "imgkey.json").write_text('{"key": "%s", "xor": %d}' % (KEY16.decode() * 2, XOR), encoding="utf-8")
    _FakeClient.storage_root = storage_root
    store = ImageStore(str(tmp_path), _FakeClient())
    out = tmp_path / "mydir"
    res = store.save_by_name("filehelper", name, stem="42", variant="thumb", out_dir=str(out))
    assert len(res) == 1
    p = __import__("pathlib").Path(res[0]["path"])
    assert p.parent == out
    assert p.name.startswith("42_thumb.")
    assert p.read_bytes() == bytes([0xff, 0xd8, 0xff]) + bytes(1500)

def test_store_prefers_common_format_over_wxgf(tmp_path):
    storage_root = str(tmp_path / "wxid_1" / "db_storage")
    name = "ef" * 16
    img_dir = os.path.join(attach_dir(storage_root, "filehelper"), "2026-12", "Img")
    os.makedirs(img_dir)
    with open(os.path.join(img_dir, name + ".dat"), "wb") as f:
        f.write(make_dat(b"wxgf\x00\x01" + bytes(2000)))
    with open(os.path.join(img_dir, name + "_t.dat"), "wb") as f:
        f.write(make_dat(b"\xff\xd8\xff" + bytes(900), aes_size=903))
    logs = tmp_path / "logs"
    logs.mkdir()
    # 密钥串是 32 个十六进制字符，前 16 个才是 AES 密钥
    (logs / "imgkey.json").write_text('{"key": "%s", "xor": %d}' % (KEY16.decode() * 2, XOR), encoding="utf-8")
    _FakeClient.storage_root = storage_root
    out = ImageStore(str(tmp_path), _FakeClient()).save_by_name("filehelper", name, stem="z")
    assert out[0]["variant"] == "thumb" and out[0]["format"] == "jpg"
