# ZisK call and copy forms

Run with a RISC-V bflat toolchain built from this patch series and `llvm-objdump`:

```sh
python3 tools/tests/ZiskCalls/run.py
```

`BFLAT` and `OBJDUMP` can override the executable paths. The runner builds one
program to an object file, first with no options and then with
`JitZkMemcpyCsr=1`, `JitZkInlineCallPInvokes`, `JitZkThunkCallPInvokes`,
`JitZkNoGSCookie=1`, `JitZkCsrPInvokes` and `RiscV64ElideLeafRaSave=1`, and
checks the instructions of each method:

- `Add`: an inline zkvmcall (`zkvm_u256_le_add:886`) with its operands in a1, a0
  and a2, out of the ABI order. Expected: `csrs 0x886, a1; csrs 0x8e0, a0;
  csrs 0x8e1, a2`, then the declared status set to 0, with no call and no moves.
- `Compare`: the 32-byte DMA compare (`CompareWords:814`). Expected:
  `csrrs a0, 0x814, a1; addi zero, a0, 32`.
- `ComparePair`: the first result is live across a second comparison, which
  writes its result to another register.
- `AddAndRead`: both operands are read after the inline zkvmcall. Expected: the
  sequence on a0, a1 and a2, the registers the operands are in, with no copy.
- `Run`: a precompile of one operand (`Precompile:801` in `JitZkCsrPInvokes`)
  whose operand is in a1 while a0 holds a live value. Expected: `csrs 0x801, a1`.
- `Move`: a DMA copy of three operands (`CopyBytes:813` in `JitZkCsrPInvokes`)
  whose operands are in a1, a2 and a3 while a0 holds a live value. Expected:
  `csrs 0x813, a2; add zero, a1, a3`.
- `Hash`: a precompile of two operands (`Compress:805` in `JitZkCsrPInvokes`,
  the ZisK 1.4 sha256-f shape) whose operands are in a1 and a2 while a0 holds a
  live value. Expected: `csrs 0x805, a1; add zero, a2, zero`.
- `HashStatus`: the same precompile declared to return a value. It has no
  inline form, so it stays a call with the options on and off.
- `Bits`: a leaf method that counts bits. Expected: `cpop`, and with the
  options no store of `ra`.
- `Hint`: the FCALL_UINT256_DIV hint (`DivisionHint:8c0`). Expected: the two
  operands on 0x8f2, `csrwi 0x8c0, 19`, and the 64-byte input copy to the third
  pointer.
- `Divide`: a call to the thunk of `zkvm_u256_le_div` with the mask `420`
  (t0, a0). It stays a call, and the value live across it stays in a3, with no
  move to s1.
- `DivideSigned`: the same for `zkvm_u256_le_sdiv` with no mask. The call kills
  what any call does, so the value moves to s1.
- `Copy`: a 64-byte block copy. Expected: `csrs 0x813, src; addi zero, dst, 64`.
- `Guarded`: a method with a local buffer. With the options, it has no load of
  `__security_cookie`.

A third build uses a thunk-only ID on one import and a three-argument ID on a
two-argument import. Both keep their ordinary calls. A thunk mask containing
`x0` also falls back to the full call kill set.

Without the options, each method is an ordinary call or copy and `Guarded` loads
the cookie.

The sequences only have meaning under the ZisK transpiler, so the program is
compiled, not run. The Nethermind ZisK guest runs them on real blocks with
outputs the same as without the options.
