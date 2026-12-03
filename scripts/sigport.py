# -*- coding: utf-8 -*-
"""sigport.py — 用参照版本 DLL 的函数体（掩码签名）在目标 DLL 中定位对应函数。

屏蔽规则：call/jmp rel32、RIP 相对位移、映像内立即数；其余字节必须完全一致。
对每个函数从长到短尝试，取"唯一命中且位于函数起点"的最长签名。

用法: python -I scripts/sigport.py <ref.dll> <tgt.dll> name=rva ...
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wxpe


def port(ref, tgt, rva, sizes=None):
    fn = ref.func_of(rva)
    if not fn:
        return None
    code, mask, begin = ref.sig_gen(rva, fn[1] - fn[0])
    full = len(code)
    if sizes is None:
        sizes = [full, 256, 192, 160, 128, 112, 96, 80, 64, 56, 48, 40, 32, 24]
    best = None
    for n in sizes:
        if n > full:
            continue
        hits = tgt.sig_match(code[:n], mask[:n])
        starts = []
        for h in hits:
            r = tgt.off2rva(h)
            if r is None:
                continue
            f2 = tgt.func_of(r)
            if f2 and f2[0] == r:
                starts.append(r)
        if best is None or (len(starts) and len(starts) < best[2]):
            best = (n, starts, len(hits))
        if len(starts) == 1:
            return dict(rva=rva, ref_size=full, n=n, tgt=starts[0], tgt_size=tgt.func_of(starts[0])[1] - starts[0], raw=len(hits))
    return dict(rva=rva, ref_size=full, n=best[0] if best else 0, tgt=None, tgt_size=0,
                cands=(best[1] if best else []), raw=(best[2] if best else 0))


def main():
    ref = wxpe.PE(sys.argv[1])
    tgt = wxpe.PE(sys.argv[2])
    for spec in sys.argv[3:]:
        name, rva = spec.split("=")
        r = port(ref, tgt, int(rva, 16))
        if r is None:
            print("%-20s ref 0x%x: no function" % (name, int(rva, 16)))
            continue
        if r["tgt"] is not None:
            print("%-20s ref 0x%x (size 0x%x) -> TARGET 0x%x (size 0x%x)  [sig len %d, raw hits %d]" % (
                name, r["rva"], r["ref_size"], r["tgt"], r["tgt_size"], r["n"], r["raw"]))
        else:
            print("%-20s ref 0x%x (size 0x%x) -> no unique match; best sig len %d, func-start cands: %s (raw hits %d)" % (
                name, r["rva"], r["ref_size"], r["n"], " ".join("0x%x" % c for c in r["cands"][:12]), r["raw"]))


if __name__ == "__main__":
    main()
