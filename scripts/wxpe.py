#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wxpe.py — Weixin.dll 静态分析小工具（不依赖 IDA）。

用法（python -I scripts/wxpe.py <dll> <cmd> ...）：
  sections                      列出节表
  func-at <rva>                 rva 所在函数的边界（.pdata）
  str <text> [...]              定位 ASCII / UTF-16 字符串 -> rva
  xrefs <rva> [...]             RIP 相对引用 + call/jmp rel32 + 绝对指针引用（带所在函数）
  callers <rva>                 仅 call/jmp rel32 引用
  disasm <rva> [maxbytes]       反汇编 rva 所在函数（带 rip 目标 / 字符串注释）
  find-hex "48 8D ?? ..."       十六进制模式搜索（?? 为通配）
  prologue-funcs "55 41 ..."    以模式匹配且落在函数起点（.pdata）上的位置
  sig-gen <refdll> <rva> [n]    生成掩码签名（屏蔽 rip 位移与 rel32）
  sig-match <bytes|mask>        用掩码签名在目标中匹配（只保留函数起点或函数内位置）
rva / 文件偏移可用 0x 前缀；off:0x... 表示文件偏移。
"""
import argparse
import bisect
import mmap
import re
import struct
import sys

import numpy as np
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_INS_CALL, X86_INS_JMP, X86_OP_IMM, X86_OP_MEM, X86_REG_RIP


def pnum(s):
    s = s.strip()
    if s.lower().startswith("off:"):
        return ("off", int(s[4:], 16) if s[4:].lower().startswith("0x") else int(s[4:]))
    return ("rva", int(s, 16) if s.lower().startswith("0x") else int(s))


class PE:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        self.mm = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        self.u8 = np.frombuffer(self.mm, dtype=np.uint8)
        e_lfanew = struct.unpack_from("<I", self.mm, 0x3C)[0]
        if self.mm[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            raise SystemExit("not a PE")
        machine, nsec, _ts, _symptr, _nsym, opt_size, _chars = struct.unpack_from("<HHIIIHH", self.mm, e_lfanew + 4)
        opt = e_lfanew + 24
        if struct.unpack_from("<H", self.mm, opt)[0] != 0x20B:
            raise SystemExit("only PE32+ (x64) supported")
        self.machine = machine
        self.image_base = struct.unpack_from("<Q", self.mm, opt + 24)[0]
        self.sections = []
        so = opt + opt_size
        for i in range(nsec):
            name, vsize, va, rsize, rptr = struct.unpack_from("<8sIIII", self.mm, so + 40 * i)
            chars = struct.unpack_from("<I", self.mm, so + 40 * i + 36)[0]
            self.sections.append(dict(name=name.rstrip(b"\0").decode("latin1"), vsize=vsize, va=va,
                                      rsize=rsize, rptr=rptr, chars=chars))
        self._pdata_ready = False
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    # ---- basic helpers -------------------------------------------------
    def sec(self, name):
        for s in self.sections:
            if s["name"] == name:
                return s
        return None

    def code_sections(self):
        return [s for s in self.sections if s["chars"] & 0x20000000 and s["rsize"]]

    def rva2off(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                if rva - s["va"] < s["rsize"]:
                    return rva - s["va"] + s["rptr"]
                return None
        return None

    def off2rva(self, off):
        for s in self.sections:
            if s["rptr"] <= off < s["rptr"] + s["rsize"]:
                return off - s["rptr"] + s["va"]
        return None

    def sec_of(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                return s["name"]
        return "?"

    def read(self, rva, n):
        off = self.rva2off(rva)
        return self.mm[off:off + n] if off is not None else b""

    def cstr(self, rva, maxlen=400):
        off = self.rva2off(rva)
        if off is None:
            return None
        end = self.mm.find(b"\0", off, off + maxlen)
        if end < 0:
            end = off + maxlen
        b = self.mm[off:end]
        if len(b) < 4:
            return None
        try:
            s = b.decode("ascii")
        except UnicodeDecodeError:
            try:
                s = b.decode("utf-8")
            except UnicodeDecodeError:
                return None
            return s if all(c.isprintable() or c in "\r\n\t" for c in s) else None
        return s if all(32 <= ord(c) < 127 or c in "\r\n\t" for c in s) else None

    # ---- .pdata ---------------------------------------------------------
    def _pdata(self):
        if self._pdata_ready:
            return
        s = self.sec(".pdata")
        n = s["vsize"] // 12
        dt = np.dtype([("b", "<u4"), ("e", "<u4"), ("u", "<u4")])
        arr = np.frombuffer(self.mm, dtype=dt, count=n, offset=s["rptr"])
        arr = arr[arr["b"] < arr["e"]]
        arr = np.sort(arr, order="b")
        self.pb = arr["b"].astype(np.int64)
        self.pe = arr["e"].astype(np.int64)
        self._pdata_ready = True

    def func_of(self, rva):
        self._pdata()
        i = int(np.searchsorted(self.pb, rva, side="right")) - 1
        if i < 0:
            return None
        if rva < self.pe[i]:
            return int(self.pb[i]), int(self.pe[i])
        return None

    def functions(self):
        self._pdata()
        for b, e in zip(self.pb, self.pe):
            yield int(b), int(e)

    # ---- xrefs ----------------------------------------------------------
    def xrefs_riprel(self, targets):
        """一次遍历：返回 {target: [(insn_rva, insn_size, mnemonic, op_str)]}，RIP 相对操作数指向 target。"""
        targs = np.array(sorted(set(targets)), dtype=np.int64)
        out = {int(t): [] for t in targs}
        if len(targs) == 0:
            return out
        cand = []
        for t in self.code_sections():
            a = self.u8
            delta = t["va"] - t["rptr"]
            n = t["rsize"]
            L = 1 << 23
            for s in range(0, max(1, n - 4), L):
                e = min(s + L, n - 4)
                b0 = a[s:e].astype(np.uint32)
                b1 = a[s + 1:e + 1].astype(np.uint32)
                b2 = a[s + 2:e + 2].astype(np.uint32)
                b3 = a[s + 3:e + 3].astype(np.uint32)
                disp = (b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)).astype(np.int32).astype(np.int64)
                pos_rva = np.arange(s, e, dtype=np.int64) + delta
                for im in (0, 1, 2, 4):
                    tgt = pos_rva + 4 + im + disp
                    sel = np.isin(tgt, targs)
                    idx = np.flatnonzero(sel)
                    cand.extend((int(s + i), int(tgt[i])) for i in idx)
        cache = {}
        for off, target in cand:
            rva = self.off2rva(off)
            fn = self.func_of(rva) if rva is not None else None
            ins = None
            if fn is not None:
                if fn not in cache:
                    cache[fn] = self._decode(fn[0], fn[1])
                for cand_ins in cache[fn].values():
                    if cand_ins.address <= rva < cand_ins.address + cand_ins.size:
                        ins = cand_ins
                        break
            else:
                for k in range(2, 9):
                    st = off - k
                    if st < 0:
                        continue
                    r2 = self.off2rva(st)
                    if r2 is None:
                        continue
                    ins = next(self.md.disasm(self.mm[st:st + 16], r2), None)
                    if ins is not None and ins.address + ins.size > rva:
                        break
            if ins is None:
                continue
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    if ins.address + ins.size + op.mem.disp == target:
                        out[target].append((ins.address, ins.size, ins.mnemonic, ins.op_str))
                        break
        for k in out:
            out[k] = sorted(set(out[k]))
        return out

    def xrefs_rel32(self, targets):
        """一次遍历：返回 {target: [(insn_rva, mnemonic, op_str)]}，call/jmp rel32 到 target（经线性反汇编校验）。"""
        targs = sorted(set(targets))
        out = {t: [] for t in targs}
        if not targs:
            return out
        tset = set(targs)
        sites = []  # (file off, target)
        for t in self.code_sections():
            a = self.u8[t["rptr"]:t["rptr"] + t["rsize"]]
            idx = np.flatnonzero((a == 0xE8) | (a == 0xE9))
            if len(idx) == 0:
                continue
            d = (a[idx + 1].astype(np.uint32) | (a[idx + 2].astype(np.uint32) << 8)
                 | (a[idx + 3].astype(np.uint32) << 16) | (a[idx + 4].astype(np.uint32) << 24))
            d = d.astype(np.int32).astype(np.int64)
            tgt = idx.astype(np.int64) + t["va"] + 5 + d
            sel = np.isin(tgt, np.array(targs, dtype=np.int64))
            sites.extend((int(idx[i]) + t["rptr"], int(tgt[i])) for i in np.flatnonzero(sel))
        cache = {}
        for off, target in sites:
            rva = self.off2rva(off)
            fn = self.func_of(rva)
            if fn is None:
                continue
            if fn not in cache:
                cache[fn] = self._decode(fn[0], fn[1])
            ins = cache[fn].get(rva)
            if ins is not None and ins.id in (X86_INS_CALL, X86_INS_JMP) and ins.operands and ins.operands[0].type == X86_OP_IMM \
                    and ins.operands[0].imm == target:
                out[target].append((rva, ins.mnemonic, ins.op_str))
        for k in out:
            out[k] = sorted(set(out[k]))
        return out

    def _decode(self, begin, end):
        d = {}
        code = self.read(begin, end - begin)
        for ins in self.md.disasm(code, begin):
            d[ins.address] = ins
        return d

    def xrefs_abs(self, rva):
        va = self.image_base + rva
        pat = struct.pack("<Q", va)
        res = []
        i = self.mm.find(pat)
        while i >= 0:
            res.append((i, self.off2rva(i)))
            i = self.mm.find(pat, i + 1)
        return res

    def find_str(self, text):
        res = []
        for enc in ("ascii", "utf-16le"):
            try:
                b = text.encode(enc)
            except UnicodeEncodeError:
                continue
            i = self.mm.find(b)
            while i >= 0:
                rva = self.off2rva(i)
                res.append((enc, i, rva))
                i = self.mm.find(b, i + 1)
        return res

    # ---- disassembly ----------------------------------------------------
    def disasm(self, begin, end, out=sys.stdout, maxbytes=None):
        code = self.read(begin, end - begin)
        if maxbytes:
            code = code[:maxbytes]
        for ins in self.md.disasm(code, begin):
            note = self.annotate(ins)
            print("%08x  %-22s %-8s %s%s" % (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str,
                                             ("    ; " + note) if note else ""), file=out)

    def annotate(self, ins):
        notes = []
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                t = ins.address + ins.size + op.mem.disp
                notes.append("-> rva 0x%x [%s]" % (t, self.sec_of(t)))
                s = self.cstr(t)
                if s:
                    notes.append('"%s"' % s[:80])
            elif op.type == X86_OP_IMM and ins.id in (X86_INS_CALL, X86_INS_JMP):
                notes.append("-> rva 0x%x" % op.imm)
        return " ".join(notes)

    # ---- patterns -------------------------------------------------------
    def find_hex(self, pattern):
        rx = b"".join(b"." if tok == "??" else re.escape(bytes([int(tok, 16)])) for tok in pattern.split())
        return [m.start() for m in re.finditer(rx, self.mm, re.DOTALL)]

    # ---- masked signatures ---------------------------------------------
    def sig_gen(self, rva, n):
        """对 rva 处函数的前 n 字节生成 (bytes, mask)；mask 为 0 表示该字节与位置相关（rip 位移 / rel32 / 映像内立即数）。"""
        fn = self.func_of(rva) or (rva, rva + n)
        begin = fn[0]
        code = self.read(begin, min(n, fn[1] - begin))
        mask = bytearray([1] * len(code))
        for ins in self.md.disasm(code, begin):
            b = ins.address - begin
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    d, ds = ins.disp_offset, ins.disp_size
                    for i in range(d, d + ds):
                        mask[b + i] = 0
                elif op.type == X86_OP_IMM and (ins.id in (X86_INS_CALL, X86_INS_JMP)
                                                or self.image_base <= op.imm < self.image_base + 0x10000000):
                    d, ds = ins.imm_offset, ins.imm_size
                    for i in range(d, d + ds):
                        mask[b + i] = 0
        return bytes(code), bytes(mask), begin

    def sig_match(self, code, mask):
        parts = []
        for c, m in zip(code, mask):
            parts.append(b"." if m == 0 else re.escape(bytes([c])))
        rx = b"".join(parts)
        return [m.start() for m in re.finditer(rx, self.mm, re.DOTALL)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dll")
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    a = ap.parse_args()
    pe = PE(a.dll)
    cmd = a.cmd

    if cmd == "sections":
        print("image_base 0x%x" % pe.image_base)
        for s in pe.sections:
            print("%-8s va=0x%08x vsize=0x%08x raw=0x%08x rsize=0x%08x chars=0x%08x" % (
                s["name"], s["va"], s["vsize"], s["rptr"], s["rsize"], s["chars"]))

    elif cmd == "find-riprel":
        # find-riprel "<pattern>" <dispOffset>：匹配模式，并把位于 dispOffset 处的 4 字节位移反算成 RIP 相对目标
        pat = " ".join(a.args[:-1])
        disp_off = int(a.args[-1], 0)
        for off in pe.find_hex(pat):
            rva = pe.off2rva(off)
            if rva is None:
                continue
            disp = struct.unpack_from("<i", pe.mm, off + disp_off)[0]
            target = rva + disp_off + 4 + disp
            fn = pe.func_of(rva)
            print("match rva=0x%x %s -> target rva=0x%x [%s]" % (
                rva, ("in func 0x%x (size 0x%x)" % (fn[0], fn[1] - fn[0])) if fn else "", target, pe.sec_of(target)))

    elif cmd == "vtable":
        # 找到包含该函数指针的 vtable（.rdata 中的绝对指针），打印前后若干槽位
        rva = pnum(a.args[0])[1]
        before = int(a.args[1]) if len(a.args) > 1 else 4
        after = int(a.args[2]) if len(a.args) > 2 else 16
        for off, r in pe.xrefs_abs(rva):
            if r is None or pe.sec_of(r) == ".text":
                continue
            print("== pointer to 0x%x at rva 0x%x [%s]" % (rva, r, pe.sec_of(r)))
            for k in range(-before, after + 1):
                p = struct.unpack_from("<Q", pe.mm, off + 8 * k)[0]
                fr = p - pe.image_base if p >= pe.image_base else None
                if fr is None or pe.sec_of(fr) != ".text":
                    print("  [%+3d] 0x%x  (non-code 0x%x)" % (k, r + 8 * k, p))
                    continue
                fn = pe.func_of(fr)
                mark = "  <==" if k == 0 else ""
                print("  [%+3d] 0x%x -> func 0x%x %s%s" % (k, r + 8 * k, fr, ("(size 0x%x)" % (fn[1] - fn[0])) if fn else "", mark))

    elif cmd == "func-info":
        # 函数摘要：大小、引用的字符串、直接调用目标、间接调用数量
        for s in a.args:
            rva = pnum(s)[1]
            fn = pe.func_of(rva)
            if not fn:
                print("rva 0x%x: no function" % rva)
                continue
            print("== func 0x%x..0x%x (size 0x%x)" % (fn[0], fn[1], fn[1] - fn[0]))
            strings, calls, indirect, dataref = [], [], 0, []
            for ins in pe._decode(fn[0], fn[1]).values():
                if ins.id in (X86_INS_CALL, X86_INS_JMP):
                    if ins.operands and ins.operands[0].type == X86_OP_IMM:
                        if ins.id == X86_INS_CALL:
                            calls.append((ins.address, ins.operands[0].imm))
                    else:
                        indirect += 1
                for op in ins.operands:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        t = ins.address + ins.size + op.mem.disp
                        cs = pe.cstr(t)
                        if cs:
                            strings.append((ins.address, t, cs))
                        elif ins.mnemonic == "lea":
                            dataref.append((ins.address, t, pe.sec_of(t)))
            print("  indirect calls: %d, direct calls: %d" % (indirect, len(calls)))
            for (ad, t, cs) in strings:
                print("  str  %08x -> 0x%x  %r" % (ad, t, cs[:100]))
            for (ad, t, sn) in dataref[:40]:
                print("  lea  %08x -> 0x%x [%s]" % (ad, t, sn))
            print("  calls: " + " ".join("0x%x" % t for (_, t) in calls[:80]))

    elif cmd == "grep-str":
        # 在 .rdata/.data 中查找匹配正则的 C 字符串，输出其起点 rva（供 xrefs 使用）
        rx = re.compile(a.args[0].encode(), re.IGNORECASE)
        minlen = int(a.args[1]) if len(a.args) > 1 else 4
        for sname in (".rdata", ".data"):
            s = pe.sec(sname)
            if not s:
                continue
            blob = pe.mm[s["rptr"]:s["rptr"] + s["rsize"]]
            for m in re.finditer(rb"[\x20-\x7e]{%d,}" % minlen, blob):
                txt = m.group()
                if rx.search(txt):
                    print("0x%x  [%s]  %s" % (s["va"] + m.start(), sname, txt.decode("ascii")[:140]))

    elif cmd == "cstr-range":
        lo = pnum(a.args[0])[1]
        hi = pnum(a.args[1])[1]
        minlen = int(a.args[2]) if len(a.args) > 2 else 4
        off_lo, off_hi = pe.rva2off(lo), pe.rva2off(hi)
        for m in re.finditer(rb"[\x20-\x7e]{%d,}" % minlen, pe.mm[off_lo:off_hi]):
            print("0x%x  %s" % (lo + m.start(), m.group().decode("ascii")))

    elif cmd == "func-at":
        for s in a.args:
            kind, v = pnum(s)
            rva = pe.off2rva(v) if kind == "off" else v
            fn = pe.func_of(rva)
            print("rva 0x%x -> %s" % (rva, ("func 0x%x..0x%x (size 0x%x)" % (fn[0], fn[1], fn[1] - fn[0])) if fn else "no function"))

    elif cmd == "str":
        for s in a.args:
            for enc, off, rva in pe.find_str(s):
                print("%-8s off=0x%x rva=0x%x [%s] %s" % (enc, off, rva, pe.sec_of(rva) if rva is not None else "?", (pe.cstr(rva) or "")[:50] if enc == "ascii" else ""))

    elif cmd in ("xrefs", "callers"):
        rvas = []
        for s in a.args:
            kind, v = pnum(s)
            rva = pe.off2rva(v) if kind == "off" else v
            rvas.append(rva)
        rip = pe.xrefs_riprel(rvas) if cmd == "xrefs" else {r: [] for r in rvas}
        rel = pe.xrefs_rel32(rvas)
        for rva in rvas:
            print("== xrefs to rva 0x%x [%s]  (%s)" % (rva, pe.sec_of(rva), (pe.cstr(rva) or "")[:60]))
            for (ir, sz, mn, ops) in rip.get(rva, []):
                fn = pe.func_of(ir)
                print("  rip   %08x  %s %s   in %s" % (ir, mn, ops, ("func 0x%x (size 0x%x)" % (fn[0], fn[1] - fn[0])) if fn else "?"))
            for (ir, mn, ops) in rel.get(rva, []):
                fn = pe.func_of(ir)
                print("  %-5s %08x  %s %s   in %s" % (mn, ir, mn, ops, ("func 0x%x (size 0x%x)" % (fn[0], fn[1] - fn[0])) if fn else "?"))
            if cmd == "xrefs":
                for off, r in pe.xrefs_abs(rva):
                    if r is not None and pe.sec_of(r) != ".text":
                        print("  abs   ptr at off=0x%x rva=0x%x [%s]" % (off, r, pe.sec_of(r)))

    elif cmd == "disasm":
        kind, v = pnum(a.args[0])
        rva = pe.off2rva(v) if kind == "off" else v
        mb = int(a.args[1], 0) if len(a.args) > 1 else None
        fn = pe.func_of(rva)
        if fn:
            print("; func 0x%x..0x%x (size 0x%x)" % (fn[0], fn[1], fn[1] - fn[0]))
            pe.disasm(fn[0], fn[1], maxbytes=mb)
        else:
            print("; no function; disassembling linearly")
            pe.disasm(rva, rva + (mb or 64))

    elif cmd == "find-hex":
        for off in pe.find_hex(" ".join(a.args)):
            rva = pe.off2rva(off)
            fn = pe.func_of(rva) if rva is not None else None
            print("off=0x%x rva=%s %s" % (off, ("0x%x" % rva) if rva is not None else "-", ("func 0x%x..0x%x" % fn) if fn else ""))

    elif cmd == "prologue-funcs":
        for off in pe.find_hex(" ".join(a.args)):
            rva = pe.off2rva(off)
            fn = pe.func_of(rva) if rva is not None else None
            if fn and fn[0] == rva:
                print("func 0x%x..0x%x size 0x%x" % (fn[0], fn[1], fn[1] - fn[0]))

    elif cmd == "sig-gen":
        rva = pnum(a.args[0])[1]
        n = int(a.args[1], 0) if len(a.args) > 1 else 96
        code, mask, begin = pe.sig_gen(rva, n)
        print("begin 0x%x len %d" % (begin, len(code)))
        print("code " + code.hex())
        print("mask " + mask.hex())

    elif cmd == "sig-gen-at":
        # sig-gen-at <start_rva> <n>：从任意地址开始生成掩码签名（用于函数中段）
        start = pnum(a.args[0])[1]
        n = int(a.args[1], 0)
        code = pe.read(start, n)
        mask = bytearray([1] * len(code))
        for ins in pe.md.disasm(code, start):
            b = ins.address - start
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    for i in range(ins.disp_offset, ins.disp_offset + ins.disp_size):
                        if 0 <= b + i < len(mask):
                            mask[b + i] = 0
                elif op.type == X86_OP_IMM and (ins.id in (X86_INS_CALL, X86_INS_JMP)
                                                or pe.image_base <= op.imm < pe.image_base + 0x10000000):
                    for i in range(ins.imm_offset, ins.imm_offset + ins.imm_size):
                        if 0 <= b + i < len(mask):
                            mask[b + i] = 0
        print("start 0x%x len %d" % (start, len(code)))
        print("code " + code.hex())
        print("mask " + bytes(mask).hex())

    elif cmd == "sig-match":
        code = bytes.fromhex(a.args[0])
        mask = bytes.fromhex(a.args[1])
        only_func = pe.func_of  # keep all, annotate
        for off in pe.sig_match(code, mask):
            rva = pe.off2rva(off)
            fn = only_func(rva) if rva is not None else None
            print("off=0x%x rva=%s %s" % (off, ("0x%x" % rva) if rva is not None else "-", ("in func 0x%x..0x%x%s" % (fn[0], fn[1], " (at start)" if fn[0] == rva else "")) if fn else "(no function)"))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
