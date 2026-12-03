# -*- coding: utf-8 -*-
"""minidump_trace.py — 只读解析 crashpad 的 minidump：异常代码 / 地址、崩溃线程寄存器、栈上的返回地址（模块+RVA）。

只输出地址，不输出内存内容。用法: python -I scripts/minidump_trace.py <文件.dmp> [--stack N]
"""
import bisect
import struct
import sys


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def main():
    path = sys.argv[1]
    maxstack = 400
    if "--stack" in sys.argv:
        maxstack = int(sys.argv[sys.argv.index("--stack") + 1])
    with open(path, "rb") as f:
        d = f.read()
    assert d[:4] == b"MDMP", "not a minidump"
    nstreams, dirrva = u32(d, 8), u32(d, 12)
    streams = {}
    for i in range(nstreams):
        o = dirrva + i * 12
        streams[u32(d, o)] = (u32(d, o + 4), u32(d, o + 8))
    mods = []
    if 4 in streams:
        size, rva = streams[4]
        n = u32(d, rva)
        for i in range(n):
            o = rva + 4 + i * 108
            base, sizeimg, namerva = u64(d, o), u32(d, o + 8), u32(d, o + 20)
            ln = u32(d, namerva)
            name = d[namerva + 4:namerva + 4 + ln].decode("utf-16le", "replace")
            mods.append((base, sizeimg, name.split("\\")[-1]))
    mods.sort()
    starts = [m[0] for m in mods]

    def where(a):
        i = bisect.bisect_right(starts, a) - 1
        if i >= 0 and a < mods[i][0] + mods[i][1]:
            return "%s+0x%x" % (mods[i][2], a - mods[i][0])
        return None

    print("modules: %d" % len(mods))
    if 6 not in streams:
        print("no exception stream")
        return
    size, rva = streams[6]
    tid = u32(d, rva)
    code, flags = u32(d, rva + 8), u32(d, rva + 12)
    addr = u64(d, rva + 24)
    nparams = u32(d, rva + 32)
    params = [u64(d, rva + 40 + 8 * i) for i in range(min(nparams, 15))]
    ctx_size, ctx_rva = u32(d, rva + 160), u32(d, rva + 164)
    print("exception: code=0x%08x flags=0x%x address=0x%x (%s) thread=%d params=%s" % (code, flags, addr, where(addr), tid, [hex(p) for p in params]))
    c = d[ctx_rva:ctx_rva + ctx_size]
    regs = {}
    for name, off in (("rax", 0x78), ("rcx", 0x80), ("rdx", 0x88), ("rbx", 0x90), ("rsp", 0x98), ("rbp", 0xA0), ("rsi", 0xA8), ("rdi", 0xB0),
                      ("r8", 0xB8), ("r9", 0xC0), ("r10", 0xC8), ("r11", 0xD0), ("r12", 0xD8), ("r13", 0xE0), ("r14", 0xE8), ("r15", 0xF0), ("rip", 0xF8)):
        regs[name] = u64(c, off)
    print("registers: " + " ".join("%s=0x%x" % (k, v) for k, v in regs.items()))
    print("rip: %s" % where(regs["rip"]))
    # 崩溃线程的栈内存
    if 3 in streams:
        size, rva = streams[3]
        n = u32(d, rva)
        for i in range(n):
            o = rva + 4 + i * 48
            t_id = u32(d, o)
            if t_id != tid:
                continue
            stack_start = u64(d, o + 24)
            sz, srva = u32(d, o + 32), u32(d, o + 36)
            stack = d[srva:srva + sz]
            print("stack: start=0x%x size=0x%x rsp=0x%x" % (stack_start, sz, regs["rsp"]))
            off = regs["rsp"] - stack_start
            shown = 0
            while off + 8 <= len(stack) and shown < maxstack:
                v = u64(stack, off)
                w = where(v)
                if w:
                    print("  [rsp+0x%04x] 0x%016x  %s" % (off, v, w))
                    shown += 1
                off += 8
            return


if __name__ == "__main__":
    main()
