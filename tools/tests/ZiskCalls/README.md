# ZisK call and copy forms

Run with a RISC-V bflat toolchain built from this patch series and `llvm-objdump`:

```sh
python3 tools/tests/ZiskCalls/run.py
```

`BFLAT` and `OBJDUMP` can override the executable paths. The runner builds one
program to an object file, first with no options and then with
`JitZkMemcpyCsr=1`, `JitZkInlineCallPInvokes`, `JitZkThunkCallPInvokes` and
`JitZkNoGSCookie=1`, and checks the instructions of each method:

- `Add`: an inline zkvmcall (`zkvm_u256_le_add:886`) with its operands in a1, a0
  and a2, out of the ABI order. Expected: `csrs 0x886, a1; csrs 0x8e0, a0;
  csrs 0x8e1, a2`, then the declared status set to 0, with no call and no moves.
- `Compare`: the 32-byte DMA compare (`CompareWords:814`). Expected:
  `csrrs a0, 0x814, a1; addi zero, a0, 32`.
- `ComparePair`: the first result is live across a second comparison. Both
  comparisons write `a0` so the normal call-result move preserves the value.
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
