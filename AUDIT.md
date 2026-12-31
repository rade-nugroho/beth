# Beth — internal correctness & robustness review

**This is an AI-assisted internal review, not an independent third-party audit.**
It was produced by Claude (Opus 4.8) reading the code and writing/running targeted
tests. It can miss issues an independent audit would find, and its "confirmed"
findings should still be re-checked by a human before relying on them.

> **What this covers.** There were three reviews, all on 1 January 2027. The first, below, came before the Amsterdam
> fork, parallel block import, state pruning, blob transactions and KZG cell proofs, concurrent RPC and peer fetching,
> constant-time signing, and the faster interpreter. The second covers those, and the third peer discovery; their results come first. Line numbers in
> the first refer to the code as it was then. Calls to precompiles no longer copy their input either.

## Third review: peer discovery

**No confirmed finding.** It read the discovery packets, node records, node table and lookups, the dialler, the changes to
sessions and downloads, compressed keys, and the EIP-2124 fork rules. It looked for packets that trap, unbounded work or
memory, answers to unproven or forged addresses, and ways for a discovered peer to hold up sync or named peers. It also
tried to break the fix of F1 below, and could not.

**Not covered:** the RLPx handshake, the RLP reader that discovery relies on to refuse bad input, and any run with several
nodes; `apps/beth-cli/devnet/live.py` does the last, with 20,000 damaged packets.

## Second review: what was added since the first

**One confirmed finding, fixed.**

- **F1, medium: pruning could leave a half-deleted state that looked whole.** `prune_states` deletes the trie nodes that
  a block on the chain replaced. A branch left behind by a reorg can share such a node without ever having written it,
  so it lost the node while its root stayed, and `has_state` looks only at the root. Reading that state then failed with
  a store error instead of "no longer kept". It took a branch leaving the chain more than `--keep-states` blocks
  below the head with no finalized block above it: out of reach with the default of 1,024 and a consensus client that
  finalizes. `keeps_state` in `pkg/beth-evm/chain.blood` now treats the state of a branch that left the chain below the
  pruned blocks as gone, for imports, fork choice and reads. The test is in `prune_tests.blood`.

**Looked at, with no finding:** gas in two dimensions (tests in `amsterdam_gas_tests.blood`: no trap, ether conserved and
the burn exact, on both sides of the 16,777,216 gas limit); block access lists; the interpreter's gas register; the atomic
head change; hashing on several threads; fork choice around the finalized block; malformed input from peers, RPC and the
Engine API; secp256k1, modular inverse and KZG, by reading.

**Not covered:** EIP-7702 together with Amsterdam's state gas, EIP-8024 deep stacks and EIP-7708 logs beyond the official
fixtures; the disk engine's own crash safety; the elliptic curve and FFT arithmetic against independent vectors; and
anything written after it.

## Scope and commit state

- Target: this repository — the Beth execution client (Blood 0.0.28), forks
  Paris → Osaka, ~10.9k lines of Blood across `pkg/`, `apps/`, `tests/`.
- Commit state: **nothing is committed** beyond the single `Initial commit`
  (`81643af`); the entire source tree is uncommitted working state. The review is
  of that working tree. While the review ran, another session made one cosmetic
  edit to `pkg/beth-evm/world.blood` (`beth.trie.Account.EMPTY` in place of an inline
  literal); it does not affect any finding here. Line numbers below are from the
  tree as it stands now.
- Review was read-only on the real tree; the only file written to it is this
  `AUDIT.md`. No commit, no push.

## Method

1. Read the full execution path: `world`, `transaction`, `machine`, `interpreter`,
   `opcodes`, `precompiles`, `block`, `chain`, `env` (beth-evm); the RLP
   reader/decoders (beth-rlp); secp256k1 recovery / low-s (beth-crypto); the
   transaction pool (beth-rpc).
2. Worked against a copy of the tree
   (kept outside this repository, verified
   byte-identical to the original for every file cited here except the one cosmetic
   `world.blood` edit noted above). Toolchain `blood 0.0.28 (#43475fb3)`.
3. Wrote and ran targeted tests driving the private `execute`/`World`/`Pool` APIs
   directly, plus a fuzz loop over the decoders.
4. Ran the official execution-spec-tests v5.4.0 fixtures
   (`.../eest-dev/fixtures`) through the project's own runner.
5. Every "confirmed" item below is backed by a test or measurement that was run,
   survives a clean rebuild (`blood check` = ok, full suite green), and whose cited
   `file:line`/symbols were checked to exist in the current tree.

## What was tested and passed (numbers)

- **execution-spec-tests v5.4.0**, via `tests/execution-spec-tests` (release build):
  `blockchain_tests` + `state_tests` + `blockchain_tests_engine` =
  **8,415 files, 186,344 passed, 0 failed, 10,388 skipped** (skips are
  non-post-merge fixtures the runner does not execute). This corroborates the
  starting claim that Beth passes every post-merge case, and gives broad coverage of
  value accounting, authorization (chain id / nonce / low-s / EIP-7702), the EVM
  gas/semantics rules, SELFDESTRUCT (incl. EIP-6780), CREATE/CREATE2, reverts,
  refunds, precompiles, withdrawals and requests.
- **Full workspace unit suite** (`blood test`): **87 passed, 0 failed**, including the
  9 tests added by this review.
- Tests added by this review (kept in the copy, not in the real tree):
  - `review copy: pkg/beth-evm/review_tests.blood`
    - `AMP call input copy N=0/50000/100000/200000` — input-copy amplification (Finding 1).
    - `determinism: block hash, state root and gas are independent of the SipHash key`
      — builds + imports the same block under 5 different SipHash keys; block hash,
      state root and gas identical in all cases.
    - `accounting: transfer conserves and refuses overdraft; sub never underflows`.
    - `accounting: credit wraps only near 2^256 (supply invariant is load-bearing)`.
    - `ROBUST decoders never trap on random or near-valid bytes` — 40,000 hostile
      byte strings through `decode_tx`/`decode_header`/`decode_block`/`decode_receipt`;
      all return catchable errors, none traps.
  - `review copy: pkg/beth-rpc/review_tests.blood`
    - `POOL one sender cannot displace another sender's transaction at the same nonce`.

## Confirmed findings

### 1. Unmetered per-CALL input copy — latency/DoS amplification (severity: Low–Medium)

**Status: FIXED (2027-01-01).** A regular `CALL` no longer copies its input. `begin_call`
now records the call-data range (`input_at`/`input_len`) into the caller's memory, and
`execute` passes `run` a read-only `[u8]` view of that region (`machine.blood`), which
`CALLDATALOAD`/`CALLDATASIZE`/`CALLDATACOPY` read directly. Precompile calls still copy
(their gas is already ≥ proportional to input length). Re-running the amplification test
after the fix, execution time is flat across input size at a fixed 30M-gas budget
(N=0: 3,968 ms; N=50,000: 3,982 ms; N=100,000: 3,771 ms; N=200,000: 4,003 ms — within
noise), and the full execution-spec-tests suite still passes 186,344 / 0.

**Impact.** Work (CPU + heap allocation) grows out of proportion to the gas charged.
It is a block-validation / block-building latency amplifier. It is **not** a
consensus, accounting, or fund-safety bug: results are still correct, and the
attacker pays normal gas for the transaction.

**Where.** `begin_call` copies the entire call input into a fresh heap `Vec` on every
call, via `take_memory`:
- `pkg/beth-evm/interpreter.blood:506` — `let input = take_memory(f, in_at, in_len)`
- `pkg/beth-evm/interpreter.blood:133`–`136` — `take_memory` does
  `...view_of()[a..b].to_vec()` (a full copy + allocation).

Only the one-time memory growth is charged (quadratic memory gas, paid once when the
buffer is first grown). The copy itself carries no per-byte gas. A contract can grow a
large memory buffer once and then issue many cheap `CALL`s that reuse it as input;
total bytes copied = (#calls) × (buffer size), unbounded relative to the single
memory payment. go-ethereum / revm avoid this by handing the child a read-only
view/slice of the caller's memory (the child cannot mutate caller memory, so a borrow
is sound).

**Reproduce.** `pkg/beth-evm/review_tests.blood`, tests `AMP call input copy N=*`:
a contract loops `CALL(empty, in_len=N)` until out of gas, at a fixed 30M gas budget.
Execution time rises monotonically with N while gas is held constant:

| input size N | execution time (dev build) |
|---|---|
| 0 (baseline) | 7,303 ms |
| 50,000 | 7,728 ms |
| 100,000 | 7,842 ms |
| 200,000 | 9,937 ms |

Same metered gas (30M), ~2.6 s of extra copy/allocation work at N=200,000. The
worst-case total copy volume for a single 30M-gas transaction is on the order of
**~22 GB** (≈220k calls × ~100 KB), paid for with one memory-growth charge.

**Suggested fix.** Give the child frame a read-only reference/view of the caller's
memory region for its input instead of a fresh `to_vec()` copy (shared buffer / arena
index / copy-on-write). Do **not** add a per-byte gas charge — that would diverge from
consensus gas and break the spec fixtures; the correct remedy is zero-copy sharing,
matching other clients. Note the same `take_memory().to_vec()` is also used for
RETURN/REVERT output (`interpreter.blood:387`), LOG data (`:361`) and CREATE init
(`:563`); those are bounded and not cheaply repeatable, so only the CALL-input path
amplifies.

## Unconfirmed / notes (no evidence of a bug; recorded for completeness)

- **`World.credit` uses `wrapping_add`** (`pkg/beth-evm/world.blood:208`, comment at
  `:205`: "total supply is far below 2^256, so this cannot wrap"). The claim is
  correct for any real chain: total ETH (~10^26 wei) is ~50 orders of magnitude below
  2^256, and no reachable execution path can push a single balance to 2^256. The
  reliance is load-bearing but sound; the `accounting: credit wraps …` test documents
  that it *would* wrap only at 2^256−1. The two balance subtractions are both guarded
  and cannot underflow: `transfer` checks `b.lt(v)` before `wrapping_sub`
  (`world.blood:217`–`218`), and the upfront fee deduction
  (`transaction.blood:160`) is covered by `check_sender`'s InsufficientFunds check.
  Not a finding; the comment's reasoning holds.
- **Determinism across worker-thread count** was argued structurally, not measured by
  varying thread count. The only parallelism in the block-execution path is pure,
  order-preserving signature recovery (`par_map_dynamic`, `pkg/beth-evm/block.blood:236`);
  the DB `Mutex` guards storage access, not execution order; `seal`/`commit` iterate
  insertion-ordered `Vec`s, not hash-map order. Combined with the key-independence
  test (passes) and 186k fixtures passing (each verifies the state root internally),
  thread-count invariance is strongly supported but not directly exercised by a test.
- **Pool when full** (`pkg/beth-rpc/pool.blood:68`, `MAX_POOLED = 4096`) rejects new
  transactions rather than evicting lower-priced ones. This is a policy choice and a
  known divergence from geth, not a safety issue; a higher-paying transaction cannot
  bump a cheaper one out once the pool is full. Replacement is correctly scoped to the
  same `(sender, nonce)` and requires a ≥10% bump on both fees (confirmed by test).
- **Call-depth limit** (`pkg/beth-evm/machine.blood:121`, `parents.len() + 1 > 1024`)
  was checked for an off-by-one and is **correct**: the top-level frame has
  `parents.len() == 0` (depth 0), so the test fires exactly when `depth + 1 > 1024`,
  matching the execution-specs `message.depth + 1 > STACK_DEPTH_LIMIT`.
- **SELFDESTRUCT** (`pkg/beth-evm/interpreter.blood:390`–`407`) was checked against
  EIP-6780: beneficiary transfer, self-send burn, same-tx-only deletion post-Cancun,
  and end-of-tx zeroing all match the spec; covered by fixtures.
- **CALL value stipend refund on failure** (insufficient-balance / depth-exceeded) was
  checked and matches the execution-specs (the sub-call gas incl. stipend is returned),
  so no gas is created or lost.

## Not covered

- Live networking (rlpx/devp2p handshake, eth wire framing) beyond decoder
  trap-safety — read and fuzzed at the decode boundary only, not exercised against a
  live peer. (Live-node ports 19000–19010 were not used; this was a static +
  fixture + unit-test review.)
- The on-disk store (`pkg/beth-db/disk`) — durability / crash-consistency not tested.
- Cryptographic primitive *internals* (BLS12-381, BN254, KZG, pairings, modexp) beyond
  the fact that the precompile fixtures pass; the field/curve arithmetic was not
  independently re-derived.
- CLI / Engine-API JSON surface beyond the package's existing tests.
- Gas-metering exhaustiveness for every opcode/fork combination beyond fixture
  coverage.

## Risks a client cannot prevent

- **Transaction ordering / MEV / front-running** is chosen by the block proposer
  (consensus layer and builder), not by the execution client; Beth executes whatever
  order it is given deterministically.
- **A contract that is itself flawed** (reentrancy, bad access control, etc.) executes
  faithfully; the EL cannot and must not second-guess it.
- **Consensus-layer inputs** (fork choice, payload attributes, beacon root) are trusted
  from the CL over the authenticated Engine API; their correctness is outside the EL.
