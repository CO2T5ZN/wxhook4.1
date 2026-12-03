# -*- coding: utf-8 -*-
"""解析器测试：全部为合成的示例消息（不含任何真实账号 / 内容）。"""
import pytest

from wxhook.parser import parse_message, parse_msg_source, decompress

zstandard = pytest.importorskip("zstandard")

IMG_XML = (
    '<?xml version="1.0"?><msg><img hdlength="902267" length="85694" hevc_mid_size="85694" '
    'cdnbigimgurl="305f020100044b3049020100020400000000000000000000000000000000000000000000000000000000000000" '
    'cdnmidimgurl="305f020100044b3049020100020400000000000000000000000000000000000000000000000000000000000000" '
    'aeskey="00112233445566778899aabbccddeeff" '
    'cdnthumburl="305f020100044b3049020100020400000000000000000000000000000000000000000000000000000000000000" '
    'cdnthumblength="4378" cdnthumbwidth="180" cdnthumbheight="112" cdnthumbaeskey="00112233445566778899aabbccddeeff" '
    'encryver="1" md5="0123456789abcdef0123456789abcdef"/><commenturl/></msg>'
)

QUOTE_XML = (
    'wxid_demo_sender:\n<?xml version="1.0"?>\n<msg>\n\t<appmsg appid="" sdkver="0">\n\t\t<title>明天</title>\n\t\t<des />\n'
    '\t\t<type>57</type>\n\t\t<refermsg>\n\t\t\t<content>示例群消息：记得带上材料</content>\n\t\t\t<createtime>1784632310</createtime>\n'
    '\t\t\t<displayname>示例用户</displayname>\n\t\t\t<fromusr>12345678901@chatroom</fromusr>\n\t\t\t<svrid>742575343734635431</svrid>\n'
    '\t\t\t<type>1</type>\n\t\t\t<chatusr>wxid_demo_member</chatusr>\n\t\t</refermsg>\n\t</appmsg>\n\t<fromusername>wxid_demo_sender</fromusername>\n'
    '\t<scene>0</scene>\n</msg>'
)

FILE_XML = (
    'wxid_demo_sender:\n<msg><appmsg appid="wx1234567890abcd"><title>示例报表.xlsx</title><type>6</type>'
    '<appattach><totallen>2773096</totallen><attachid>@cdn_305f0000000000000000000000000000000000000000000000000000000000_00112233445566778899aabbccddeeff_1</attachid>'
    '<cdnattachurl>305f0000000000000000000000000000000000000000000000000000000000</cdnattachurl><aeskey>00112233445566778899aabbccddeeff</aeskey>'
    '<fileext>xlsx</fileext><overwrite_newmsgid>1087871120253669073</overwrite_newmsgid></appattach>'
    '<md5>0123456789abcdef0123456789abcdef</md5></appmsg><fromusername>wxid_demo_sender</fromusername></msg>'
)

SOURCE_WITH_AT = '<msgsource><atuserlist>wxid_demo_me,wxid_demo_bot</atuserlist><alnode><fr>1</fr></alnode></msgsource>'
SOURCE_GROUP = '<msgsource>\n\t<silence>1</silence>\n\t<membercount>42</membercount>\n\t<signature>N0_V1_A51bI|v1_Q3fz</signature>\n</msgsource>'


def test_private_text():
    m = parse_message("wxid_friend", "是的", SOURCE_GROUP, 1, self_wxid="wxid_me")
    assert m.is_group is False and m.kind == "text" and m.text == "是的" and m.sender == "wxid_friend"
    assert m.at_me is False and m.at_all is False


def test_group_text_sender_prefix():
    m = parse_message("12345678901@chatroom", "wxid_demo_bot:\n示例系统提示", None, 1)
    assert m.is_group is True
    assert m.sender == "wxid_demo_bot"
    assert m.text == "示例系统提示"


def test_group_text_not_mistaking_colon_in_body():
    m = parse_message("room@chatroom", "wxid_abc:\n时间: 12:30\n备注:\n见附件", None, 1)
    assert m.sender == "wxid_abc" and m.text == "时间: 12:30\n备注:\n见附件"


def test_at_detection_and_at_me():
    users, at_all, extra = parse_msg_source(SOURCE_WITH_AT)
    assert users == ["wxid_demo_me", "wxid_demo_bot"] and at_all is False
    m = parse_message("12345678901@chatroom", "wxid_demo_me:\n@用户甲 @示例机器人 hi", SOURCE_WITH_AT, 1, self_wxid="wxid_demo_me")
    assert m.at_me is True
    m2 = parse_message("12345678901@chatroom", "wxid_x:\nhi", SOURCE_WITH_AT, 1, self_wxid="wxid_other")
    assert m2.at_me is False
    users_all, at_all_all, _ = parse_msg_source("<msgsource><atuserlist>notify@all</atuserlist></msgsource>")
    assert at_all_all is True


def test_zstd_roundtrip_and_image_cdn():
    compressed = zstandard.ZstdCompressor().compress(("wxid_sender:\n" + IMG_XML).encode())
    assert compressed[:4] == b"\x28\xb5\x2f\xfd"
    assert decompress(compressed).startswith(b"wxid_sender:\n<?xml")
    m = parse_message("room@chatroom", compressed, None, 3)
    assert m.kind == "image" and m.sender == "wxid_sender"
    img = m.image
    assert img.cdn_big_url.startswith("305f0201") and img.cdn_mid_url == img.cdn_big_url
    assert img.aes_key == "00112233445566778899aabbccddeeff" and img.encry_ver == "1"
    assert img.md5 == "0123456789abcdef0123456789abcdef" and img.hd_length == 902267 and img.length == 85694
    assert img.cdn_thumb_url.startswith("305f") and img.thumb_length == 4378 and img.width == 180 and img.height == 112
    d = m.to_dict()
    assert d["image"]["cdn_big_url"].startswith("305f")


def test_quote_message():
    m = parse_message("12345678901@chatroom", QUOTE_XML, None, (57 << 32) | 49)
    assert m.kind == "quote" and m.subtype == 57 and m.text == "明天" and m.sender == "wxid_demo_sender"
    q = m.quote
    if hasattr(q, "from_usr"):
        assert q.from_usr == "12345678901@chatroom"
    else:
        assert q.from_user == "12345678901@chatroom"
    assert q.chat_user == "wxid_demo_member" and q.display_name == "示例用户"
    assert q.content == "示例群消息：记得带上材料" and q.create_time == 1784632310 and q.type == 1


def test_quote_without_subtype_field_uses_xml_type():
    m = parse_message("room@chatroom", QUOTE_XML, None, 49)
    assert m.kind == "quote" and m.subtype == 57


def test_file_message():
    m = parse_message("room@chatroom", FILE_XML, None, 49)
    assert m.kind == "file" and m.file.name == "示例报表.xlsx" and m.file.size == 2773096 and m.file.ext == "xlsx"
    assert m.file.cdn_url.startswith("305f") and m.file.aes_key == "00112233445566778899aabbccddeeff"
    assert m.file.md5 == "0123456789abcdef0123456789abcdef"


def test_system_message():
    m = parse_message("12345678901@chatroom", '12345678901@chatroom:\n你被"某某"移出群聊', None, 10000)
    assert m.kind == "system" and m.sender == "12345678901@chatroom"


def test_self_sent_text_roundtrip():
    m = parse_message("filehelper", "wxhook test 002", "<msgsource><alnode><fr>1</fr></alnode></msgsource>", 1, real_sender="wxid_me")
    assert m.kind == "text" and m.text == "wxhook test 002" and m.sender == "wxid_me"
