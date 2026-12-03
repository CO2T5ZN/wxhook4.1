# -*- coding: utf-8 -*-
"""callwalk.py — 基于 work/callgraph.npz 的调用图浏览：某函数的字符串、调用者、被调用者，向上/向下走几层。

用法:
  python scripts/callwalk.py build                      重新生成 work/callgraph.npz（全 .text 的 call rel32）
  python scripts/callwalk.py info <rva>                 函数边界 + 引用的字符串 + 调用者 + 直接被调用者
  python scripts/callwalk.py up <rva> [层数=3] [每层最多=12]   调用链向上
  python scripts/callwalk.py down <rva> [层数=2] [每层最多=20]  向下
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DLL = r"D:\Program Files\Tencent\Weixin\4.1.12.55\Weixin.dll"
GRAPH = os.path.join(ROOT, "work", "callgraph.npz")
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def load_pe():
    import importlib.util
    spec = importlib.util.spec_from_file_location("wxpe", os.path.join(ROOT, "scripts", "wxpe.py"))
    wxpe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wxpe)
    return wxpe.PE(DLL)


def build(pe):
    import time
    t = time.time()
    sites, tgts = [], []
    for s in pe.code_sections():
        a = pe.u8
        delta = s["va"] - s["rptr"]
        n = s["rsize"]
        L = 1 << 23
        for st in range(0, max(1, n - 5), L):
            e = min(st + L, n - 5)
            b = a[st:e]
            idx = np.flatnonzero(b == 0xE8)
            if len(idx) == 0:
                continue
            d = (a[st + idx + 1].astype(np.int32) | (a[st + idx + 2].astype(np.int32) << 8)
                 | (a[st + idx + 3].astype(np.int32) << 16) | (a[st + idx + 4].astype(np.int32) << 24)).astype(np.int64)
            pos = idx.astype(np.int64) + st + delta
            sites.append(pos)
            tgts.append(pos + 5 + d)
    sites = np.concatenate(sites)
    tgts = np.concatenate(tgts)
    os.makedirs(os.path.dirname(GRAPH), exist_ok=True)
    np.savez_compressed(GRAPH, sites=sites, tgts=tgts)
    print("call sites %d in %.1fs -> %s" % (len(sites), time.time() - t, GRAPH))


class Graph:
    def __init__(self):
        z = np.load(GRAPH)
        order = np.argsort(z["tgts"], kind="stable")
        self.sites = z["sites"][order]
        self.tgts = z["tgts"][order]
        order2 = np.argsort(z["sites"], kind="stable")
        self.sites_by_site = z["sites"][order2]
        self.tgts_by_site = z["tgts"][order2]

    def callers(self, target):
        lo = np.searchsorted(self.tgts, target, "left")
        hi = np.searchsorted(self.tgts, target, "right")
        return sorted(set(int(x) for x in self.sites[lo:hi]))

    def calls_in(self, lo, hi):
        a = np.searchsorted(self.sites_by_site, lo, "left")
        b = np.searchsorted(self.sites_by_site, hi, "left")
        return [(int(s), int(t)) for s, t in zip(self.sites_by_site[a:b], self.tgts_by_site[a:b])]


def func_strings(pe, start, end):
    """函数里 rip 相对引用的可打印字符串（≥6 个可见字符）。"""
    from capstone import CS_ARCH_X86, CS_MODE_64
    from capstone import x86_const as X
    md = pe.md if getattr(pe, "md", None) is not None else __import__("capstone").Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    out = []
    code = pe.read(start, end - start)
    for ins in md.disasm(code, start):
        for op in ins.operands:
            if op.type == X.X86_OP_MEM and op.mem.base == X.X86_REG_RIP:
                tgt = ins.address + ins.size + op.mem.disp
                for enc in ("latin1", "utf-16le"):
                    try:
                        raw = pe.read(tgt, 160)
                    except Exception:  # noqa: BLE001
                        break
                    if enc == "latin1":
                        s = raw.split(b"\x00")[0]
                        if len(s) >= 6 and all(32 <= c < 127 for c in s):
                            out.append((ins.address, s.decode("latin1")))
                            break
                    else:
                        # 宽字符串：形如 "a\0b\0c\0…"，至少 6 个字符
                        n = 0
                        while n + 1 < len(raw) and raw[n + 1] == 0 and 32 <= raw[n] < 127:
                            n += 2
                        if n >= 12:
                            out.append((ins.address, "L" + raw[:n].decode("utf-16le")))
                            break
    return out


def callers_of_func(g, pe, start):
    return sorted(set(pe.func_of(c)[0] for c in g.callers(start) if pe.func_of(c)))


def show(pe, g, start, indent=""):
    f = pe.func_of(start)
    if not f:
        print("%s%#x: no .pdata entry" % (indent, start))
        return
    ss = func_strings(pe, f[0], f[1])
    strs = "; ".join("`%s`" % s[:60] for _, s in ss[:6])
    print("%s%#x..%#x size=%#x  %s" % (indent, f[0], f[1], f[1] - f[0], strs))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    pe = load_pe()
    if cmd == "build":
        build(pe)
        return
    g = Graph()
    rva = int(sys.argv[2], 16)
    if cmd == "info":
        show(pe, g, rva)
        f = pe.func_of(rva)
        print("  callers:")
        for c in callers_of_func(g, pe, f[0]):
            show(pe, g, c, "    ")
        print("  calls:")
        seen = set()
        for s, t in g.calls_in(f[0], f[1]):
            tf = pe.func_of(t)
            key = tf[0] if tf else t
            if key in seen:
                continue
            seen.add(key)
            show(pe, g, key, "    ")
    elif cmd == "up":
        depth = int(sys.argv[3]) if len(sys.argv) > 3 else 3
        per = int(sys.argv[4]) if len(sys.argv) > 4 else 12
        level = [pe.func_of(rva)[0]]
        seen = set(level)
        for d in range(depth):
            nxt = []
            for fn in level:
                cs = callers_of_func(g, pe, fn)[:per]
                print("%s[%d] %#x <- %s" % ("  " * d, d, fn, ", ".join("%#x" % c for c in cs) or "-"))
                for c in cs:
                    if c not in seen:
                        seen.add(c)
                        nxt.append(c)
            for c in nxt:
                show(pe, g, c, "  " * (d + 1) + "  ")
            level = nxt
    elif cmd == "down":
        depth = int(sys.argv[3]) if len(sys.argv) > 3 else 2
        per = int(sys.argv[4]) if len(sys.argv) > 4 else 20
        level = [pe.func_of(rva)[0]]
        seen = set(level)
        for d in range(depth):
            nxt = []
            for fn in level:
                f = pe.func_of(fn)
                tg = []
                for s, t in g.calls_in(f[0], f[1]):
                    tf = pe.func_of(t)
                    key = tf[0] if tf else t
                    if key not in tg:
                        tg.append(key)
                tg = tg[:per]
                print("%s[%d] %#x -> %s" % ("  " * d, d, fn, ", ".join("%#x" % c for c in tg) or "-"))
                for c in tg:
                    if c not in seen:
                        seen.add(c)
                        nxt.append(c)
            for c in nxt:
                show(pe, g, c, "  " * (d + 1) + "  ")
            level = nxt


if __name__ == "__main__":
    main()
