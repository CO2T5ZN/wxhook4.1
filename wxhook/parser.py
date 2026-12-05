# -*- coding: utf-8 -*-
"""wxhook.parser — 把微信 4.1.12.55 的原始消息（hook 事件或解密后的数据库行）解析成结构化对象。

格式依据（均为本机 4.1.12.55 真实样本）：
- 群聊消息的 content 以 "<发言人wxid>:\\n" 开头；私聊没有前缀。
- 非文本消息的 content / source 可能是 zstd 压缩（魔数 28 B5 2F FD，数据库里 WCDB_CT_*=4）。
- type 3 图片：   <msg><img cdnbigimgurl= cdnmidimgurl= cdnthumburl= aeskey= cdnthumbaeskey= encryver= md5= length= hdlength= .../>
- type 49/57 引用：<appmsg><title>回复</title><type>57</type><refermsg><svrid/><fromusr/><chatusr/><displayname/><content/>...</refermsg></appmsg>
- type 49/6 文件： <appmsg><title>文件名</title><type>6</type><appattach><totallen/><attachid/><cdnattachurl/><aeskey/><fileext/></appattach></appmsg>
- @ 信息在 source 的 <msgsource><atuserlist>wxid1,wxid2</atuserlist>...</msgsource>
"""
from __future__ import annotations

import re
import defusedxml.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

try:
    import zstandard as _zstd
except Exception:  # pragma: no cover - 可选依赖
    _zstd = None

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
CHATROOM_SUFFIX = "@chatroom"
AT_ALL = "notify@all"
SENDER_PREFIX_RE = re.compile(rb"^([A-Za-z0-9_@.\-]{3,128}):\r?\n")

TYPE_TEXT = 1
TYPE_IMAGE = 3
TYPE_VOICE = 34
TYPE_CONTACT_CARD = 42
TYPE_VIDEO = 43
TYPE_STICKER = 47
TYPE_LOCATION = 48
TYPE_APP = 49
TYPE_CALL = 50
TYPE_SYSTEM = 10000
TYPE_REVOKE = 10002

APP_FILE = 6
APP_LINK = 5
APP_MUSIC = 3
APP_QUOTE = 57
APP_MINIPROGRAM = 33
APP_MINIPROGRAM_OLD = 36
APP_VIDEO_CHANNEL = 51
APP_TRANSFER = 2000
APP_CHAT_HISTORY = 19


def decompress(data: bytes) -> bytes:
    """zstd 解压（带魔数才解），其它原样返回。"""
    if isinstance(data, str):
        return data.encode("utf-8")
    if _zstd is not None and isinstance(data, (bytes, bytearray)) and bytes(data[:4]) == ZSTD_MAGIC:
        return _zstd.ZstdDecompressor().decompress(bytes(data))
    return bytes(data)


def _to_bytes(v) -> bytes:
    if v is None:
        return b""
    if isinstance(v, str):
        return v.encode("utf-8")
    return bytes(v)


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    b = decompress(bytes(v))
    return b.decode("utf-8", "replace")


def _parse_xml(body: str) -> Optional[ET.Element]:
    """宽容地解析 XML：找不到根或解析失败时返回 None。"""
    body = body.strip()
    start = body.find("<")
    if start < 0:
        return None
    try:
        return ET.fromstring(body[start:])
    except ET.ParseError:
        # 去掉 XML 声明里的非法字符 / 截断内容再试一次
        frag = re.sub(r"^<\?xml[^>]*\?>", "", body[start:])
        try:
            return ET.fromstring(frag)
        except ET.ParseError:
            return None


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _findall_any(root: ET.Element, name: str):
    return [el for el in root.iter() if _strip_ns(el.tag) == name]


def _find_any(root: ET.Element, name: str) -> Optional[ET.Element]:
    for el in root.iter():
        if _strip_ns(el.tag) == name:
            return el
    return None


@dataclass
class QuoteInfo:
    svrid: str = ""
    from_user: str = ""
    chat_user: str = ""
    display_name: str = ""
    content: str = ""
    create_time: int = 0
    type: int = 0


@dataclass
class ImageInfo:
    cdn_big_url: str = ""
    cdn_mid_url: str = ""
    cdn_thumb_url: str = ""
    aes_key: str = ""
    thumb_aes_key: str = ""
    encry_ver: str = ""
    md5: str = ""
    length: int = 0
    hd_length: int = 0
    hevc_mid_size: int = 0
    thumb_length: int = 0
    width: int = 0
    height: int = 0
    cdn_big_url_pd: str = ""
    cdn_mid_url_pd: str = ""
    cdn_thumb_url_pd: str = ""
    cdn_big_url_pd_size: int = 0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class FileInfo:
    name: str = ""
    size: int = 0
    attach_id: str = ""
    cdn_url: str = ""
    aes_key: str = ""
    ext: str = ""
    md5: str = ""


@dataclass
class LinkInfo:
    title: str = ""
    description: str = ""
    url: str = ""


@dataclass
class ParsedMessage:
    username: str                    # 会话 id（私聊 wxid 或 xxx@chatroom）
    is_group: bool
    sender: str                      # 实际发言人（群里为发言人 wxid；私聊为对方或自己）
    type: int                        # 基础类型（local_type 低 32 位）
    subtype: int = 0                 # appmsg 的 <type>（type 49 时）
    kind: str = "unknown"            # text/image/file/quote/link/miniprogram/video/voice/sticker/system/other
    text: str = ""                   # 可读文本（文本正文 / 引用回复正文 / 文件名 / 链接标题 / 系统提示）
    raw_content: str = ""
    msg_source: str = ""
    at_users: list = field(default_factory=list)
    at_all: bool = False
    at_me: bool = False
    quote: Optional[QuoteInfo] = None
    image: Optional[ImageInfo] = None
    file: Optional[FileInfo] = None
    link: Optional[LinkInfo] = None

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["quote"] = self.quote.__dict__ if self.quote else None
        d["image"] = self.image.to_dict() if self.image else None
        d["file"] = self.file.__dict__ if self.file else None
        d["link"] = self.link.__dict__ if self.link else None
        return d


def parse_msg_source(source) -> tuple[list, bool, dict]:
    """解析 <msgsource>：返回 (at 列表, 是否 @ 全体, 其它字段)。"""
    src = _text(source)
    at_users: list = []
    at_all = False
    extra: dict = {}
    root = _parse_xml(src)
    if root is None:
        return at_users, at_all, extra
    for el in _findall_any(root, "atuserlist"):
        at_users.extend(u for u in (el.text or "").split(",") if u)
    for el in _findall_any(root, "atuserlist_isspecial"):
        if (el.text or "").strip():
            extra["at_special"] = el.text.strip()
    if AT_ALL in at_users:
        at_all = True
    for name in ("silence", "membercount", "signature"):
        el = _find_any(root, name)
        if el is not None and el.text is not None:
            extra[name] = el.text.strip()
    return at_users, at_all, extra


def _parse_image_xml(body: str) -> Optional[ImageInfo]:
    root = _parse_xml(body)
    if root is None:
        return None
    img = _find_any(root, "img")
    if img is None:
        return None
    a = img.attrib

    def _int(k):
        try:
            return int(a.get(k, "0") or 0)
        except ValueError:
            return 0

    info = ImageInfo(
        cdn_big_url=a.get("cdnbigimgurl", "") or a.get("cdnbigimgurl_pd", ""),
        cdn_mid_url=a.get("cdnmidimgurl", "") or a.get("cdnmidimgurl_pd", ""),
        cdn_thumb_url=a.get("cdnthumburl", ""),
        aes_key=a.get("aeskey", ""),
        thumb_aes_key=a.get("cdnthumbaeskey", ""),
        encry_ver=a.get("encryver", ""),
        md5=a.get("md5", "") or a.get("hdmd5", ""),
        length=_int("length"),
        hd_length=_int("hdlength"),
        hevc_mid_size=_int("hevc_mid_size"),
        thumb_length=_int("cdnthumblength"),
        width=_int("cdnthumbwidth"),
        height=_int("cdnthumbheight"),
    )
    return info


def _parse_appmsg(body: str, msg: ParsedMessage) -> None:
    root = _parse_xml(body)
    if root is None:
        return
    appmsg = _find_any(root, "appmsg")
    if appmsg is None:
        return

    def _t(name, default=""):
        el = _find_any(appmsg, name)
        return (el.text or "").strip() if el is not None and el.text is not None else default

    try:
        msg.subtype = int(_t("type", "0") or 0)
    except ValueError:
        msg.subtype = 0
    title = _t("title")
    if msg.subtype == APP_QUOTE:
        msg.kind = "quote"
        msg.text = title
        ref = _find_any(appmsg, "refermsg")
        if ref is not None:
            def _r(name, default=""):
                el = _find_any(ref, name)
                return (el.text or "").strip() if el is not None and el.text is not None else default
            try:
                ct = int(_r("createtime", "0") or 0)
            except ValueError:
                ct = 0
            try:
                tp = int(_r("type", "0") or 0)
            except ValueError:
                tp = 0
            msg.quote = QuoteInfo(svrid=_r("svrid"), from_user=_r("fromusr"), chat_user=_r("chatusr"),
                                  display_name=_r("displayname"), content=_r("content"), create_time=ct, type=tp)
    elif msg.subtype == APP_FILE:
        msg.kind = "file"
        msg.text = title
        att = _find_any(appmsg, "appattach")
        fi = FileInfo(name=title)
        if att is not None:
            def _a(name, default=""):
                el = _find_any(att, name)
                return (el.text or "").strip() if el is not None and el.text is not None else default
            try:
                fi.size = int(_a("totallen", "0") or 0)
            except ValueError:
                fi.size = 0
            fi.attach_id = _a("attachid")
            fi.cdn_url = _a("cdnattachurl")
            fi.aes_key = _a("aeskey")
            fi.ext = _a("fileext")
        fi.md5 = _t("md5")
        msg.file = fi
    elif msg.subtype in (APP_MINIPROGRAM, APP_MINIPROGRAM_OLD):
        msg.kind = "miniprogram"
        msg.text = title
        msg.link = LinkInfo(title=title, description=_t("des"), url=_t("url"))
    elif msg.subtype == APP_CHAT_HISTORY:
        msg.kind = "chat_history"
        msg.text = title
    else:
        msg.kind = "link"
        msg.text = title
        msg.link = LinkInfo(title=title, description=_t("des"), url=_t("url"))


def _parse_imgmsg_pd(source: str, info: ImageInfo) -> None:
    """msgsource 里的 <imgmsg_pd cdnbigimgurl_pd= cdnmidimgurl_pd= ...>：CDN 的 _pd 变体地址。"""
    root = _parse_xml(_text(source))
    if root is None:
        return
    el = _find_any(root, "imgmsg_pd")
    if el is None:
        return
    info.cdn_big_url_pd = el.attrib.get("cdnbigimgurl_pd", "") or ""
    info.cdn_mid_url_pd = el.attrib.get("cdnmidimgurl_pd", "") or ""
    info.cdn_thumb_url_pd = el.attrib.get("cdnthumburl_pd", "") or ""
    try:
        info.cdn_big_url_pd_size = int(el.attrib.get("cdnbigimgurl_size", "0") or 0)
    except ValueError:
        info.cdn_big_url_pd_size = 0


def parse_message(username: str, content, source=None, local_type: int = TYPE_TEXT, *,
                  self_wxid: str = "", real_sender: str = "", at_list=None, refer=None) -> ParsedMessage:
    """把一条原始消息解析为 ParsedMessage。

    username     会话 id；content 为原始内容（可能是 zstd 压缩的 bytes）；source 为 msgsource；
    local_type   低 32 位为类型，高 32 位为 appmsg 子类型（数据库里合并存储）；self_wxid 用于判断 @ 我。
    at_list      @ 的 wxid 列表（或逗号分隔串）。hook 在发送路径上拿到的消息还没生成 msgsource，用这个传入。
    refer        引用信息 dict（svrid/from/chat/content/name/type/create）。此时正文是回复文本而非 appmsg XML。
    """
    is_group = username.endswith(CHATROOM_SUFFIX)
    base_type = int(local_type) & 0xFFFFFFFF
    subtype_field = (int(local_type) >> 32) & 0xFFFFFFFF
    raw = decompress(_to_bytes(content)).decode("utf-8", "replace")
    msg = ParsedMessage(username=username, is_group=is_group, sender=real_sender or username, type=base_type,
                        subtype=subtype_field or 0, raw_content=raw)

    sender = real_sender
    body = raw
    if is_group:
        m = SENDER_PREFIX_RE.match(raw.encode("utf-8"))
        if m:
            sender = m.group(1).decode("ascii")
            body = raw[m.end():]
    msg.sender = sender or (username if not is_group else "")
    msg.msg_source = _text(source)
    msg.at_users, msg.at_all, _ = parse_msg_source(source)
    if at_list:
        if isinstance(at_list, str):
            at_list = [u for u in at_list.split(",") if u]
        for u in at_list:
            if u not in msg.at_users:
                msg.at_users.append(u)
        if AT_ALL in msg.at_users:
            msg.at_all = True
    msg.at_me = bool(self_wxid) and (self_wxid in msg.at_users or msg.at_all)

    if base_type == TYPE_TEXT:
        msg.kind = "text"
        msg.text = body
    elif base_type == TYPE_IMAGE:
        msg.kind = "image"
        msg.image = _parse_image_xml(body) or ImageInfo()
        _parse_imgmsg_pd(msg.msg_source, msg.image)
    elif base_type == TYPE_APP:
        if subtype_field == APP_QUOTE and refer:
            # 发送路径上的引用回复：正文是回复文本，被引用信息来自消息对象字段
            msg.subtype = APP_QUOTE
            msg.kind = "quote"
            msg.text = body
            msg.quote = QuoteInfo(svrid=str(refer.get("svrid") or ""), from_user=refer.get("from") or "",
                                  chat_user=refer.get("chat") or "", display_name=refer.get("name") or "",
                                  content=refer.get("content") or "", create_time=int(refer.get("create") or 0),
                                  type=int(refer.get("type") or 0))
        else:
            _parse_appmsg(body, msg)
    elif base_type == TYPE_SYSTEM:
        msg.kind = "system"
        msg.text = body
    elif base_type == TYPE_REVOKE:
        msg.kind = "revoke"
        msg.text = body
    elif base_type == TYPE_VIDEO:
        msg.kind = "video"
    elif base_type == TYPE_VOICE:
        msg.kind = "voice"
    elif base_type == TYPE_STICKER:
        msg.kind = "sticker"
    elif base_type == TYPE_LOCATION:
        msg.kind = "location"
    elif base_type == TYPE_CONTACT_CARD:
        msg.kind = "contact_card"
    else:
        msg.kind = "other"
    return msg


__all__ = ["ParsedMessage", "QuoteInfo", "ImageInfo", "FileInfo", "LinkInfo", "parse_message", "parse_msg_source",
           "decompress", "CHATROOM_SUFFIX", "AT_ALL"]
