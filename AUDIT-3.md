# Beth — Third Defensive Review (AUDIT-3): the `discovery` branch

Scope: the new peer-discovery code (branch `discovery`, 9 commits), since merged into `main`, plus an attempt to break the F1 pruning fix. This review changed nothing in
`/Users/macbook/BEX`; all work, tests and commits live in the clone at
`/private/tmp/.../review-3/` (DB `review-3-db`), on top of a `baseline` commit.

Rules kept: defensive review of the user's own code; every cited `file:line` checked; tests
written and run by me; only reproduced findings listed. Areas 2 and 3 were swept by two
delegated agents whose "clean" claims I re-checked against the tree and the test runs below;
I did not relay any claim I could not confirm.

Tests ran on loopback only; nothing was sent to public nodes. `blood check` passes; the full
unit suite is **158 passed / 0 failed** — Blood 0.0.30, `blood test --timeout=120` with the
verdict cache off (`BLOOD_NO_VERDICT_CACHE=1`), run on this branch merged with `main`@`7821bee`,
which is the shape CI's `pull_request` job builds. That is `main`'s 156 plus the two regressions
added here.

---

## Findings by severity

**None.** No reachable trap, unbounded allocation, amplification, privacy leak, lock-across-I/O,
or named-peer displacement survived verification. The branch is defensively careful and bounds
untrusted input consistently. The leads that were examined and dismissed are below, each with
the reason and the check that settled it.

---

## The F1 pruning fix — tried to break it, could not

The fix (`chain.blood`: `keeps_state`, and the `Recent.whole` shortcut in `import_block`) is
sound:

- `keeps_state(h)` is true iff, walking up from `h`, a canonical ancestor is reached before
  descending to or below the pruned height `done` — i.e. iff `h`'s fork point with canonical
  is at height ≥ `done`. That is exactly F1's safe condition: a branch loses a shared node
  only when a canonical block in `(fork_point, done]` orphaned it, and that interval is empty
  when `fork_point ≥ done`. The `.Finalized` clamp keeps the `n ≤ done` part of the walk
  stable.
- The `Recent.whole` shortcut keys on `(done, parent_hash)`. Node deletion happens **only** in
  `prune_states`, which **always** advances `pruned` (`last > done`). So `done` unchanged since
  the last import ⟹ nothing was deleted ⟹ the parent's state is still whole. The shortcut
  cannot fire for a parent whose nodes were pruned.
- Confirmed by `pkg/beth-evm/review3_f1_fix_tests.blood` (passes, committed): after pruning leaves a
  sibling non-whole, `import_block` refuses a child on it with `.Err(.UnknownParent)`
  (`keeps_state` false); a child on the whole canonical head still imports.
- Residual (not a defect, same envelope as F1's original precondition): on a **non-finalizing**
  net, a reorg **below** the pruned height could make `keeps_state` misjudge wholeness. It needs
  no finalization plus a reorg deeper than `keep` blocks, and the effect is a **caught** import
  error, not silent corruption. The fix now fails safe where F1 corrupted silently.

---

## Area 1 — input from strangers over UDP (CLEAN)

Read in full: `discv4.blood`, `enr.blood`, `discovery.blood`, `table.blood`, plus the address
helpers. Verified:

- **No trap from any packet.** `packet_hash` bounds len to `(98, 1280]` *before* `p[97]`,
  `read_message` and `packet_signer` (whose `requires p.len() > 98` are thereby met); all RLP
  is wrapped `catch { _ => Malformed }`. `read_port` rejects `> 65535` before the `u16` cast;
  `ipv4_of`/`key_from`/FindNode-target/Neighbors-key are length-guarded; `read_record` caps at
  `MAX_RECORD=300`, enforces canonical key order, verifies the signature. Non-trapping
  arithmetic: `busy -= 1` (only for steps already `.Proving`), `at - 1` (guarded `at > 0`),
  `bucket_of`'s subtraction (`leading_zeros` of a u8-valued u32 ∈ 24..31).
- **No answer beyond a pong + one ping to an unproven address.** `FindNode`/`EnrRequest`
  require `is_proven` (discovery.blood:291); an unproven `Ping` yields a `Pong` plus ≤1 return
  ping, deduped per (ip, udp), capped at `MAX_RETURN_PINGS=128`. `Pong`/`Neighbors`/`EnrResponse`
  are `Unsolicited` unless matched to one of our `asks`.
- **Replay and expiry.** Requests must be new (two-window `seen`, rotated per `MAX_VALIDITY`);
  `check_expiry` requires `expires ∈ [now, now+120]`.
- **Forged source.** Proof binds (id, ip); `may_relay` refuses a public peer advertising a
  loopback/local/special address; `is_special` covers 0/8, multicast+reserved, 198.18/15 and
  the documentation/relay /24s.
- **Bounded memory/work.** Rate limits per-address 20/s and total 300/s; `MAX_CONTACTS=4096`
  (`CONTACTS_PER_SUBNET=32`, `make_room` before every new insert, keyed by node id so IP churn
  cannot grow it), `MAX_ASKS=256`, `MAX_STEPS=64`, table per-/24 caps (`TABLE_PER_SUBNET=10`,
  `BUCKET_PER_SUBNET=2`). Oversized datagrams are rejected by the length check *before* any
  keccak — no CPU amplification.
- **Flooding from few ranges.** Per-/24 caps on contacts, table (all + per-bucket) and lookups
  (`LOOKUP_PER_SUBNET=4`); lookup targets are `sha256(seed ‖ counter)`, so an attacker cannot
  aim a lookup at itself.

## Area 2 — what a hostile discovered peer can do (CLEAN)

Swept by a delegated agent; I re-confirmed the two highest-stakes claims against the tree:

- **Privacy — a private net sends nothing without a bootnode.** `apps/beth-cli/main.blood:183`:
  `search = .None` when `p2p_port == 0 || discovery == "off" || boot.is_empty()`, and
  `bootnodes()` returns `[]` for any genesis other than mainnet/Hoodi. So an unknown genesis
  with no `--bootnode` never starts discovery, never binds the UDP socket, and sends nothing.
  (Confirmed by reading both sites.)
- **Named peers can't be displaced.** `dialer.blood:41` `offer` drops any discovered node whose
  id matches a named peer (and any special IP); `Dialer.next` only ever returns prospects. Named
  peers get dedicated threads and crew slots `[0, peers.len())`; discovered seekers use
  `[peers.len(), …)`; inbound guests never join the download crew. (Confirmed by reading.)
- Agent also confirmed, consistent with Area 1: no lock held across network I/O (the node mutex
  wraps only per-block `fill` and the DB `commit`, not `fetch`); bounded prospects
  (`MAX_PROSPECTS=1024`, `PROSPECTS_PER_SUBNET=8`); `Crew.claim`'s `% n` unreachable with `n==0`.

## Area 3 — secp256k1 + EIP-2124 fork id (CLEAN)

Swept by a delegated agent; I settled its one open item by test rather than by argument:

- **`decompress`/`verify`/`compress` (commit c2a43a8).** Prefix byte and length validated before
  indexing (no OOB); `x ≥ p` and non-residues fail cleanly via `secp_from`/`same`; `verify`
  recovers both y-parities and accepts only on exact `PublicKey` equality, with high-`s` refused.
  The agent flagged `secp256k1.blood:67` (`… .to_u8() == b[0] & 1`) as depending on Blood's
  `&`/`==` precedence. **Settled empirically:** a precedence inversion would pick the wrong `y`
  for ~half of keys and break the compress→decompress round-trip, but `beth-crypto` is
  **39 passed / 0 failed**. Parity selection is correct.
- **`accepts_fork` / `read_fork` (commit 8e497b9).** EIP-2124 behind/ahead/`next` gating; the
  agent hand-traced it against go-ethereum's `TestValidation` cases. `read_fork` guards
  `b.len() != 4` before an exact-4 shift loop; every `?` is inside a `catch → .Incompatible`, so
  a malformed peer fork id never traps. Covered by the **10 passing** `-k fork` tests.

---

## What passed, with numbers

- `blood check`: ok.
- Full unit suite (incl. both new regressions, 158 tests): **158 passed / 0 failed**.
- `beth-crypto`: **39 passed / 0 failed**; `beth-net`: **38 passed / 0 failed**; the `-k fork`
  subset: **10 passed / 0 failed**.
- F1-fix regression `review3_f1_fix_tests.blood`: passes.
- RLP Reader trap-safety `review3_reader_fuzz_tests.blood`: passes — the no-trap assumption is now
  verified, not assumed (see below).

### The formerly-slow simulation test — now settled

`beth.net."lookups go on in a network larger than one answer, half of it dead"`
(`pkg/beth-net/discovery_tests.blood`) used to brush the 30 s default timeout. Since `main`
commit `21682a7` shrank the simulated network (60 → 40 nodes) it runs in ~4.6 s — well under
CI's `blood test --timeout=120` — and passed cleanly in the full run above. No CI cap change is
needed; the earlier suggestion to raise its cap or mark it slow is moot. It was never a node
defect: every per-operation bound in the discovery code is a small constant (`MAX_STEPS=64`,
`MAX_QUESTIONS=48`, `ALPHA=3`, per-/24 caps), so a single node's per-packet work is bounded; the
cost was always the in-process harness, not one node's workload.

## `beth.rlp.Reader` never traps (the load-bearing assumption, now checked)

The whole Area-1 no-trap conclusion rests on `beth.rlp.Reader` failing recoverably, not
trapping, on malformed input. Verified both ways:

- **By reading `head` (rlp.blood:29).** Every subtraction is guarded — `src.len() - start`
  (lines 39, 46) is safe because `start = at+1 ≤ src.len()` (line 30 rejects `at ≥ src.len()`)
  and `start += width` stays `≤ src.len()` by the line-39 check; `b - 0xc0` / `b - 0x80` are
  behind the `b < 0x80` early return; `short - 55` behind `short > 55`. Every index is
  bounds-checked, every slice has `start ≤ end ≤ len`, and `short ≤ 63` caps `width` at 8, so
  the length-accumulation loop fills at most a full u64 — no shift overflow.
- **By test** (`review3_reader_fuzz_tests.blood`): `raw`/`bytes`/`u64`/`u256`/`b256`/`list`/`is_list`
  driven over empty, truncated, non-canonical, and width-8 / u64::MAX-length-prefix inputs —
  all return a recoverable `Error`; a well-formed list still reads back. (The existing
  `rlp_tests.blood:54` already pins the width-8 case `0xbf…ff → .Truncated`.)

## Examined, not a bug (by-design levers worth remembering)

- A hostile peer on its download turn can hold the single shared slot for up to `PATIENCE=15s`
  by trickling, adding ≤~15s latency on its own turns; round-robin + the read deadline + redial
  mean it cannot halt progress.
- A peer that completes the eth handshake can hold an outbound slot while there is nothing to
  sync; filling all 16 needs nodes across ≥4 distinct /16s (`OPEN_PER_16=4`) — the intended
  diversity mitigation.

## Not covered

- `rlpx.blood` handshake internals (pre-existing, outside the discovery diff). (`beth.rlp.Reader`
  trap-safety, previously listed here, is now verified above.)
- The real `Store` backend's durability/atomicity (memory store only, as in prior reviews).
- No live multi-node run; findings are from source + unit tests on loopback.
