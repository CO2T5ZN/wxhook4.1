# -*- coding: utf-8 -*-
"""wxhook.offsets — 微信 4.1.12.55 (Weixin.dll, x64, 194903080 字节, SHA256 7ad9753d…befb1) 的地址表。

全部为 RVA（相对 Weixin.dll 基址）。标注 [已验证] 的项目在运行时确认过行为；[静态] 表示仅由反汇编/签名移植得到。
"""

DLL_VERSION = "4.1.12.55"
DLL_SIZE = 194903080
DLL_SHA256 = "7ad9753d11c2baf5c900aac50ddf56a8170aa85c46129d661325ff88505befb1"
DLL_DOWNLOAD_URL = "https://github.com/cscnk52/wechat-windows-versions/releases/tag/v4.1.12.55"   # 版本不符时给用户的下载地址

OFFSETS = {
    # ---- 数据库密钥 ----
    "aesni_set_encrypt_key": 0x570FA20,   # [已验证] OpenSSL AES-256 密钥扩展；rcx=32 字节页密钥，edx=0x100
    "aesni_set_decrypt_key": 0x570F9B0,   # [静态]  调用 set_encrypt_key 后反转轮密钥
    # ---- 发送链 ----
    "factory_text":          0x6CE900,    # [已验证] newTextMessage(shared_ptr* out) → {TextMessage*, ctrl}；对象 0x798 字节
    "txt_message_ctor":      0x738E90,    # [已验证] 由 factory_text 调用
    "list_factory":          0x1950F50,   # [已验证] (unused, out_fnobj(0x58), &vector<shared_ptr>, 1) → fnobj+0x38 = 列表对象(0x20)
    "list_vtable":           0x8C64BB8,   # [已验证] 列表对象 vtable；slot2(+0x10) = send_message
    "create_param2":         0xE960,      # [已验证] (out(0xE8), A, B, C, buf16, &empty_shared_ptr)
    "callback_a_vtable":     0x942BD48,   # [已验证] 无状态 std::function 回调（设置任务名）
    "callback_b_vtable":     0x942BC88,   # [已验证] 无状态 std::function 回调
    "send_message":          0x197CD40,   # [已验证] (list_obj, params) → 投递任务；任务体 0x197D500
    "send_task_body":        0x197D500,   # [静态]  调 0x1734330(service, out, &list, 1)
    "service_send":          0x1734330,   # [已验证] 真正的发送服务方法
    "op_new":                0x6F54F1C,   # [已验证] operator new(size)（微信自己的分配器）
    "op_delete":             0x6F54F60,   # [静态]
    # ---- 消息管理器簇（接收/落库） ----
    "add_message_list":      0x172FA00,   # [已验证] 消息列表落库 (this, out, vector<shared_ptr<会话消息>>*)
    "process_one_message":   0x1787280,   # [已验证]
    "start_send_sync_stage": 0x1785BB0,   # [已验证]
    "dispatch_msg_wrap":     0x172DB50,   # [已验证]
    "dispatch_msg_wrap2":    0x1728FD0,   # [已验证]
    "sync_entry_virtual":    0x17E6330,   # [已验证] 同步入口（虚函数）
    "sync_stage2":           0x1789B90,   # [已验证]
    "build_complete_wrapper": 0x17BAD10,  # [已验证]
    "submit_message_list":   0x172A4A0,   # [静态]
    # ---- 文本消息布局（TextMessage = shared_ptr 的对象指针，0x798 字节） ----
    "MSG_receiver": 0xB0,    # std::string (UTF-8)
    "MSG_type":     0x118,   # uint32：1 文本 / 3 图片 / 49 app / 10000 系统
    "MSG_content":  0x758,   # std::string
    "MSG_atlist":   0x778,   # std::string，逗号分隔 wxid
}

__all__ = ["OFFSETS", "DLL_VERSION", "DLL_SIZE", "DLL_SHA256", "DLL_DOWNLOAD_URL"]
