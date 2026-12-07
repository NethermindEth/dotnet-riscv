#!/usr/bin/env python3
"""Check the ZisK call and copy forms of the riscv64 JIT with a bflat SDK built from this patch series."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

source = """using System.Numerics;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;

unsafe static class Program
{
    [DllImport("*")] static extern int zkvm_u256_le_add(ulong* a, ulong* b, ulong* result);
    [DllImport("*")] static extern int CompareWords(ulong* a, ulong* b);
    [DllImport("*")] static extern void DivisionHint(ulong* a, ulong* b, ulong* words);
    [DllImport("*")] static extern int zkvm_u256_le_div(ulong* a, ulong* b, ulong* quotient);
    [DllImport("*")] static extern int zkvm_u256_le_sdiv(ulong* a, ulong* b, ulong* quotient);
    [DllImport("*")] static extern void Precompile(ulong* block);
    [DllImport("*")] static extern void CopyBytes(byte* destination, byte* source, nuint length);
    [DllImport("*")] static extern void Compress(ulong* state, ulong* input);
    [DllImport("*")] static extern int CompressStatus(ulong* state, ulong* input);

    struct Words { public ulong A, B, C, D, E, F, G, H; }

    // The operands are in a1, a0, a2, out of the ABI order: an inline call reads them where they are.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Add(ulong* b, ulong* a, ulong* result) => zkvm_u256_le_add(a, b, result);

    // Both operands are read after the call: the sequence names the registers they are in, with no copy.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong AddAndRead(ulong* a, ulong* b, ulong* result)
    {
        zkvm_u256_le_add(a, b, result);
        return *a + *b;
    }

    // `keep` is in a0, where a call would need the block.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong Run(ulong keep, ulong* block)
    {
        Precompile(block);
        return keep;
    }

    // As `Run`, for the three operands of a DMA copy.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong Move(ulong keep, byte* destination, byte* source, nuint length)
    {
        CopyBytes(destination, source, length);
        return keep;
    }

    // As `Run`, for the two operands of a ZisK 1.4 precompile such as sha256-f.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong Hash(ulong keep, ulong* state, ulong* input)
    {
        Compress(state, input);
        return keep;
    }

    // A two-operand precompile declared to return a value has no inline form: it stays a call.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int HashStatus(ulong* state, ulong* input) => CompressStatus(state, input);

    // One instruction, with no call: the method is a leaf.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Bits(ulong value) => BitOperations.PopCount(value);

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Compare(ulong* a, ulong* b) => CompareWords(a, b);

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int ComparePair(ulong* a, ulong* b, ulong* c, ulong* d) => CompareWords(a, b) ^ CompareWords(c, d);

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Hint(ulong* a, ulong* b, ulong* words) => DivisionHint(a, b, words);

    // `keep` is live across the call: a kill set without a3 lets it stay there, a full one moves it to s1.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong Divide(ulong* a, ulong* b, ulong* quotient, ulong keep) => (ulong)zkvm_u256_le_div(a, b, quotient) + keep;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static ulong DivideSigned(ulong* a, ulong* b, ulong* quotient, ulong keep) => (ulong)zkvm_u256_le_sdiv(a, b, quotient) + keep;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Copy(Words* destination, Words* source) => *destination = *source;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Fill(byte* buffer) => buffer[0] = 1;

    // A local buffer: the method a GS cookie guards.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Guarded(int index)
    {
        byte* buffer = stackalloc byte[64];
        Fill(buffer);
        return buffer[index & 63];
    }

    static int Main(string[] args)
    {
        ulong* w = stackalloc ulong[16];
        Copy((Words*)w, (Words*)(w + 8));
        Hint(w, w + 4, w + 8);
        return Add(w, w + 4, w + 8) + Compare(w, w + 4) + ComparePair(w, w + 4, w + 8, w + 12) +
               (int)AddAndRead(w, w + 4, w + 8) + (int)Run((ulong)args.Length, w) + Bits((ulong)args.Length) +
               (int)Move((ulong)args.Length, (byte*)w, (byte*)(w + 8), (nuint)args.Length) +
               (int)Hash((ulong)args.Length, w, w + 4) + HashStatus(w, w + 4) +
               (int)Divide(w, w + 4, w + 8, (ulong)args.Length) +
               (int)DivideSigned(w, w + 4, w + 8, (ulong)args.Length) + Guarded(args.Length);
    }
}
"""

ZK_OPTIONS = [
    "JitZkMemcpyCsr=1",
    "JitZkInlineCallPInvokes=zkvm_u256_le_add:886,CompareWords:814,DivisionHint:8c0",
    # t0 and a0 for the unsigned routine; the signed one gives no mask and kills what any call does.
    "JitZkThunkCallPInvokes=zkvm_u256_le_div:880:420,zkvm_u256_le_sdiv:883",
    "JitZkNoGSCookie=1",
    "JitZkCsrPInvokes=Precompile:801,CopyBytes:813,Compress:805,CompressStatus:805",
    "RiscV64ElideLeafRaSave=1",
]

INVALID_OPTIONS = [
    # 0x880 is thunk-only. 0x886 is inline and requires three arguments.
    "JitZkInlineCallPInvokes=zkvm_u256_le_add:880,CompareWords:886",
    # x0 is outside the permitted caller-saved mask.
    "JitZkThunkCallPInvokes=zkvm_u256_le_div:880:1",
]

# Each check: method, pattern (multi-line regex over its instructions), whether it must match with the options on
# and with them off or invalid.
CHECKS = [
    # The inline body sets no status: the declared one reads ZKVM_EOK.
    ("Add", r"csrs\s+0x886, a1\ncsrs\s+0x8e0, a0\ncsrs\s+0x8e1, a2\n(li\s+a0, 0x0|mv\s+a0, zero)\n", True, False),
    ("Add", r"(?m)^zkvm_u256_le_add$", False, True),
    ("Compare", r"csrr?s\s+a0, 0x814, a1\naddi\s+zero, a0, 0x20\n", True, False),
    ("Compare", r"(?m)^CompareWords$", False, True),
    # The first result lives across the second sequence, which writes its own to another register.
    ("ComparePair", r"(?s)csrrs\s+(\w+), 0x814, .*?\ncsrrs\s+(?!\1,)\w+, 0x814,", True, False),
    ("AddAndRead", r"csrs\s+0x886, a0\ncsrs\s+0x8e0, a1\ncsrs\s+0x8e1, a2\n", True, False),
    ("Run", r"csrs\s+0x801, a1\n", True, False),
    ("Run", r"(?m)^Precompile$", False, True),
    ("Move", r"csrs\s+0x813, a2\nadd\s+zero, a1, a3\n", True, False),
    ("Move", r"(?m)^CopyBytes$", False, True),
    ("Hash", r"csrs\s+0x805, a1\nadd\s+zero, a2, zero\n", True, False),
    ("Hash", r"(?m)^Compress$", False, True),
    ("HashStatus", r"(?m)^CompressStatus$", True, True),
    ("Bits", r"\bcpop\b", True, True),
    ("Bits", r"sd\s+ra,", False, True),
    ("Hint", r"csrs\s+0x8f2, a0\ncsrs\s+0x8f2, a1\ncsrwi\s+0x8c0, 0x13\ncsrs\s+0x815, a2\naddi\s+zero, a2, 0x40\n",
     True, False),
    ("Divide", r"\bjalr?\b", True, True),
    ("Divide", r"\bs1\b", False, True),
    ("DivideSigned", r"\bs1\b", True, True),
    ("Copy", r"csrs\s+0x813, \w+\naddi\s+zero, \w+, 0x40\n", True, False),
    ("Guarded", r"__security_cookie", False, True),
]


def method_body(asm, name):
    """The instructions of a method, one per line as "mnemonic operands", and the symbols of its relocations.
    llvm-objdump splits a method at each local label (.Lpcrel_hi*), so the body runs to the next global symbol."""
    lines = None
    for line in asm.splitlines():
        label = re.match(r"^[0-9a-f]+ <([^>]*)>:$", line)
        if label:
            if lines is not None and not label[1].startswith(".L"):
                break
            if re.search(r"Program__" + name + "$", label[1]):
                lines = []
            continue
        if lines is None or not line.strip():
            continue
        relocation = re.search(r"R_RISCV_\w+\s+(\S+)", line)
        if relocation:
            lines.append(relocation[1])
        else:
            parts = line.split("\t")
            lines.append(" ".join(p.strip() for p in parts[1:] if p.strip()))
    if lines is None:
        raise RuntimeError(f"{name} missing from object")
    return "\n".join(lines) + "\n"


with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)
    (work / "probe.cs").write_text(source)
    for mode, settings in (("off", []), ("on", ZK_OPTIONS), ("invalid", INVALID_OPTIONS)):
        options = [arg for option in settings for arg in ("--codegenopt", option)]
        subprocess.run([os.environ.get("BFLAT", "bflat"), "build", "--arch", "riscv64", "--os", "linux",
                        "--libc", "musl", "--stdlib", "dotnet", "-c", "-Ot", "--no-reflection", "--no-pie", "-m", "zbb",
                        *options, "-o", "probe.o", "probe.cs"], cwd=work, check=True)
        asm = subprocess.check_output([os.environ.get("OBJDUMP", "llvm-objdump"), "-d", "-r", "--mattr=+zbb", "--no-show-raw-insn",
                                       "probe.o"], cwd=work, text=True)
        failed = False
        for name, pattern, on, off in CHECKS:
            body = method_body(asm, name)
            expected = on if mode == "on" else off
            if bool(re.search(pattern, body)) != expected:
                print(f"options {mode}: {name} {'lacks' if expected else 'has'}"
                      f" /{pattern}/\n{body}", flush=True)
                failed = True
        if failed:
            raise SystemExit(1)
        print(f"options {mode}: passed", flush=True)
