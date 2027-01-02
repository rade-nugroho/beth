# Snap Sync Stages 1 and 2: Range Proofs and `snap/2` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One Beth node serves accounts, storage, code and access lists over `snap/2`, and another asks for them and accepts only what it can prove.

**Architecture:** `beth-trie` gains a builder that turns sorted leaves into trie nodes in parts, and a range check built on it: it walks the proof along the two edges of the range and
compares everything between them with what the builder makes of the leaves. `beth-net` gains `snap.blood`, which encodes, answers and checks the four `snap/2` exchanges on the session `eth` already has.
Nothing here downloads a state or writes to the store.

**Tech Stack:** Blood 0.0.30, the existing packages `beth-trie`, `beth-net` and `beth-cli`. No new dependency.

**Spec:** [`docs/superpowers/specs/2027-01-01-snap-sync-design.md`](../specs/2027-01-01-snap-sync-design.md), stages 1 and 2.

## Where this fits

| Plan | Design stage | Written |
| --- | --- | --- |
| **1. This one** | 1 Range proofs and partial builds, 2 Messages and serving | 2 January 2027 |
| 2 | 3 Finding and keeping peers | When plan 1 is merged. It depends only on `Peer.has_snap` and could start after Task 4 |
| 3 | 4 Staging and download, with pivot moves | When plan 1 is merged |
| 4 | 5 Build and switch to following | When plan 3 is merged |
| 5 | 6 Command line, limits, RPC, documents | When plans 2 and 4 are merged |
| 6 | 7 Small Hoodi download, 8 Hoodi in full | Runs, not code. Each needs the user's go-ahead on the day |

## Done

Merged to `main` as `aab918d` on 2 January 2027.

Task 7 step 6, the same day: one Hoodi bootnode (Geth v1.17.11, `eth/69`) answered nine requests in 2.7 seconds, and every answer passed the checks: 3,113 accounts in three ranges, one of them to the end of the state; 960 slots in two
answers that were both cut short; 24 codes; 4 access lists; and two empty lists for an unknown state, after which the session went on.

Carried over to later plans:

- **Stage 3, first:** compute at most one state answer at a time for all sessions. One serving thread makes a read of the store 3 times slower, 16 make it 25 times slower, in memory. `README.md` names it as a limit until then.
- **Stage 4:** `Peer.slots` takes no account with empty storage, and storage roots must belong to the state asked for. Ask for at most 2 MiB. A go-ethereum peer whose state goes stale halfway through an answer looks `Malformed`, so one such
  drop does not prove malice. Measure memory and serving again on a state larger than memory.
- **Stage 5:** save the whole `Piece` of a finished bucket, and keep leaves in order and without repeats, since `build` trusts its input.
- **Thin spots in tests, left on purpose:** values changed inside embedded nodes of tiny tries; an empty range inside the list with a proof and a start above zero; a storage answer cut short over a real socket.

## Global Constraints

- No mocks, no stubs, no slop. Tests use `beth.db.Store.Memory`, real tries and real sockets.
- Commit messages: concise imperative style, no `Co-Authored-By` trailers, signed off with `git commit -s`.
- Branch from `main`. Committing and pushing need the user's word.
- `beth-trie` and `beth-net` keep `caps: []`. Anything that touches sockets or files stays in `beth-cli`.
- Peer input must never crash Beth or cost it memory without bound. A peer that breaks the rules gets `Error.Malformed`, which ends the session.
- Answers stop at 2 MiB (`SOFT_REPLY`), whatever the request says.
- All keys in state and storage tries are 32 bytes, so a branch never holds a value.
- Before each commit: `blood check`, `blood lint` and the tests of the package. Before the last one: `blood test --timeout=120`.

## Review Focus

1. **A state that is no longer kept, or is pruned halfway through an answer:** the peer gets an empty answer, the session goes on. Task 5.
2. **A range that starts at zero:** the honest proof holds nodes the check does not need, and must still be accepted. Task 2.
3. **Empty stretches:** nothing between the start and the end of the trie is a valid answer with a proof, and different from "I do not have this state". Tasks 2 and 6.
4. **A limit of 0 bytes, or one of `u64.MAX`:** the answer holds at least one leaf and at most 2 MiB, never nothing forever. Tasks 3 and 5.
5. **Tiny tries whose nodes are shorter than 32 bytes:** they are embedded in their parent, in the builder, in proofs and in the check. Tasks 1 and 2.

## Files

| File | Responsibility |
| --- | --- |
| `pkg/beth-trie/build.blood` (new) | Trie nodes from sorted leaves, in parts that can be joined |
| `pkg/beth-trie/build_tests.blood` (new) | |
| `pkg/beth-trie/range.blood` (new) | Checking a range against a root; reading a range with its proof |
| `pkg/beth-trie/range_tests.blood` (new) | |
| `pkg/beth-net/snap.blood` (new) | The `snap/2` messages: queries, answers, checks |
| `pkg/beth-net/snap_tests.blood` (new) | |
| `pkg/beth-net/eth.blood` | Negotiates `snap/2` beside `eth`, routes its messages |
| `apps/beth-cli/main_tests.blood` | Two nodes over a real socket |
| `README.md`, `SECURITY.md` | One line each on what is served |

---

### Task 1: Build a trie from sorted leaves, in parts

**Files:**
- Create: `pkg/beth-trie/build.blood`
- Test: `pkg/beth-trie/build_tests.blood`

**Interfaces:**
- Consumes: `Encoded`, `EMPTY_ROOT`, `to_nibbles`, and the private `node_key`, `put_compact`, `common_prefix` of `trie.blood` (same namespace).
- Produces:

```blood
/// A key of a state or storage trie and its value, which is never empty.
pub struct Leaf { pub key: beth.primitives.B256, pub value: Vec<u8> }

/// The top of a part of a trie. A leaf or an extension is not a stored node yet, since it grows when the part turns out to have no neighbours.
pub enum Piece {
    Empty
    Leaf { path: Vec<u8>, value: Vec<u8> }
    /// `child` is how a parent refers to the branch below: its hash as RLP, or the branch itself when shorter than 32 bytes.
    Extension { path: Vec<u8>, child: Vec<u8> }
    Branch { child: Vec<u8> }
}

/// The part below the nibbles `prefix`. Every leaf starts with them, and keys ascend without repeats.
pub fn build(owner: Option<beth.primitives.B256>, prefix: [u8], leaves: Vec<Leaf>, mut fresh: Vec<Encoded>) -> Piece
/// Joins the 16 parts one nibble below `prefix`.
pub fn join(owner: Option<beth.primitives.B256>, prefix: [u8], move parts: Vec<Piece>, mut fresh: Vec<Encoded>) -> Piece requires parts.len() == 16
/// Finishes a part that is the whole trie and returns its root.
pub fn Piece.root(move p: Piece, owner: Option<beth.primitives.B256>, mut fresh: Vec<Encoded>) -> beth.primitives.B256
/// How a parent at `place` without its last nibble refers to this part. RLP, `0x80` when it is empty.
priv fn Piece.seal(move p: Piece, owner: Option<beth.primitives.B256>, place: [u8], mut fresh: Vec<Encoded>) -> Vec<u8>
```

- [x] **Step 1: Write the failing tests**

`word(n)` is the helper in `trie_tests.blood`.

```blood
namespace beth.trie

/// `n` leaves in order. `size` bytes a value.
priv fn sorted_leaves(n: u64, size: u64) -> Vec<Leaf> {
    let keys = Vec.from_fn(n) { i => word(i) }
    keys.sort_by({ a, b => std.bytes.cmp(a, b) })
    keys.map({ k => Leaf { key: beth.primitives.B256.from_slice(k), value: Vec.filled(size, k[31] | 1) } })
}

/// Root and stored nodes, sorted by key, of the trie `Trie.insert` makes.
priv fn inserted(owner: Option<beth.primitives.B256>, leaves: Vec<Leaf>) -> (beth.primitives.B256, Vec<(Vec<u8>, Vec<u8>)>)
/// The same from `build` over the whole, and from 256 parts joined twice.
priv fn built(owner: Option<beth.primitives.B256>, leaves: Vec<Leaf>, parts: bool) -> (beth.primitives.B256, Vec<(Vec<u8>, Vec<u8>)>)

/// Leaves that leave parts empty or with one leaf, share long prefixes, or make nodes shorter than 32 bytes.
priv fn awkward() -> Vec<Vec<Leaf>>

test "a trie built from sorted leaves equals the one inserted" {
    for owner in [Option<beth.primitives.B256>.None, .Some(beth.primitives.keccak(b"owner"))] {
        for size in [1u64, 31, 32, 33, 100] {
            for n in [0u64, 1, 2, 3, 15, 16, 17, 300, 3000] {
                let leaves = sorted_leaves(n, size)
                let want = inserted(owner, leaves)
                assert built(owner, leaves, false) == want && built(owner, leaves, true) == want
            }
        }
        for leaves in awkward() {
            let want = inserted(owner, leaves)
            assert built(owner, leaves, false) == want && built(owner, leaves, true) == want
        }
    }
}
```

`awkward` returns exactly these sets, each sorted:
- one leaf at key `00…00`; one at `ff…ff`; both;
- two keys that differ only in the last nibble, with 1-byte values (the branch is embedded), alone and together with one key elsewhere;
- 16 keys `k0…` to `kf…` that share the first 62 nibbles and differ in the 63rd, 1-byte values;
- 40 keys that share their first two nibbles (255 parts empty);
- 40 keys that share their first nibble only, so one of 16 joins has all the leaves and the outer join becomes an extension;
- a leaf in each of two parts under different first nibbles.

`inserted` uses `Trie.empty()` with `owner` set, `insert`, then `seal`; compare `Encoded.key` and `.rlp`.

- [x] **Step 2: Run it and see it fail**

Run: `blood test beth-trie -k "sorted leaves"`
Expected: FAIL, `Leaf`, `build` and `join` are not defined.

- [x] **Step 3: Implement `build.blood`**

The rule that makes parts joinable: a branch is stored as soon as it exists, because its place never changes. A leaf or extension is stored only by `seal`, when its parent's place is known.

- `build`: no leaves give `Empty`. One gives `Leaf` with the key's nibbles after `prefix`. Otherwise take the common prefix of the first and last key beyond `prefix`. If it is
  not empty, build the branch below it and return `Extension`. If it is empty, split the leaves by the next nibble, call `build` on each, and `join`.
- `join`: no part gives `Empty`. One part gives that part with its nibble in front: a leaf's or extension's path grows, a `Branch` becomes an `Extension` of one nibble. Two or more: `seal` each at
  `prefix` plus its nibble, encode the branch with an empty value, and return `Branch`.
- A node of 32 bytes or more is pushed to `fresh` with `node_key(owner, place, hash)`; a shorter one is returned whole.
- `Piece.root` stores the top node whatever its size, as `Trie.seal` does, and gives `EMPTY_ROOT` for `Empty`.
- A `Branch` piece at the top needs its own RLP when it is the root and shorter than 32 bytes: `child` holds it then. When `child` is a hash the node is already in `fresh`.

Slice the leaves by index range instead of copying them: `build` calls a private `build_range(owner, mut place, leaves, from, to, mut fresh)`.

- [x] **Step 4: Run it and see it pass**

Run: `blood test beth-trie`
Expected: PASS, all tests of the package.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-trie/build.blood pkg/beth-trie/build_tests.blood
git commit -s -m "Build tries from sorted leaves in parts"
```

---

### Task 2: Check a range against a root

**Files:**
- Create: `pkg/beth-trie/range.blood`
- Test: `pkg/beth-trie/range_tests.blood`

**Interfaces:**
- Consumes: `Leaf`, `build`, `Piece.seal`, `Piece.root` from Task 1; `Trie.prove`.
- Produces:

```blood
/// The leaves are not exactly what the trie holds there, or the proof does not show that they are.
pub struct BadRange {}

/// Checks that `leaves` are all a trie with this root holds from `from` to the last of them, or from `from` to its end when there are none.
/// `proof` has the nodes on the way to both, in any order. Without a proof the leaves must be the whole trie.
/// Returns whether the trie holds more after them.
pub fn check_range(root: beth.primitives.B256, from: beth.primitives.B256, leaves: Vec<Leaf>, proof: Vec<Vec<u8>>) -> bool fails { BadRange }
```

- [x] **Step 1: Write the failing tests**

```blood
/// The proof a server sends: the nodes towards `from` and towards the last leaf.
priv fn edges(mut t: Trie, from: beth.primitives.B256, leaves: Vec<Leaf>) -> Vec<Vec<u8>> needs { beth.db.Store } fails { beth.db.Error }
/// `k` plus or minus one.
priv fn next_to(k: beth.primitives.B256, up: bool) -> beth.primitives.B256

test "every honest range is accepted, and says whether more follows" {
    // For tries of 1, 2, 17, 300 leaves with values of 1, 33 and 100 bytes, plus the sets of `awkward`:
    // for 40 pairs (i, j) with i <= j, `from` is the key of leaf i, the key before it, or the key after leaf i - 1.
    //   check_range(root, from, leaves[i..j + 1], edges) == (j + 1 < n)
    // Whole trie from zero, with edges and with no proof: false.
    // `from` after the last key, no leaves, with edges: false.
    // EMPTY_ROOT, no leaves, no proof: false.
}

test "every changed range is refused" {
    // 300 leaves, 40 ranges that start between two keys and end before the last leaf. Each of these is .Err(BadRange {}):
    //   one leaf left out, for every position; one leaf added next to another; one value changed; one key changed;
    //   two leaves swapped; one repeated; an empty value; `from` above the first key;
    //   any single proof node left out; any single byte of any proof node changed; no proof; another root.
}

test "proof nodes the check does not need are ignored" {
    // From zero the nodes on the left edge lie inside the range. The honest proof is accepted, and also with b"junk" added.
}

test "no leaves with a proof means nothing is left, and nothing else" {
    // For a `from` below the last key, no leaves and honest edges: .Err(BadRange {}).
}
```

Write them as real loops with these assertions; the comments above are the cases, not a sketch to shorten.

- [x] **Step 2: Run them and see them fail**

Run: `blood test beth-trie -k range`
Expected: FAIL, `check_range` is not defined.

- [x] **Step 3: Implement `check_range`**

go-ethereum rebuilds the trie from the proof, cuts out the middle and inserts the leaves. This does less and has fewer cases: it never changes a trie, it only compares.

Order of checks: values not empty; keys strictly ascending; first key not below `from`. Without proof nodes: `build` at the empty prefix must give `root`, return false. Otherwise index the proof by
keccak in a `std.BTreeMap`, and let `end` be the last key, or `ff…ff` when there are no leaves.

Then walk down from the root. At nibble path `P`, with `ref` the way the parent refers to the node and the leaves that start with `P`, compare the lowest and highest key that start with `P` with `from` and `end`:

| Keys under `P` are | Do |
| --- | --- |
| all below `from` | Nothing. There are no such leaves, since keys were checked |
| all above `end` | If `ref` is not `0x80`, more follows |
| all from `from` to `end` | `build(…, P, leaves).seal(P)` must equal `ref`, byte for byte |
| on an edge, `ref` is `0x80` | There must be no leaves |
| on an edge otherwise | Open the node: embedded, or from the proof by its hash, else `BadRange`. Then as below |

- A branch: go down into all 16 children with the leaves split by nibble. A branch with a value is `BadRange`.
- An extension to `Q`: every leaf under `P` must start with `Q`, then go down at `Q`. An empty path, or one past 64 nibbles, is `BadRange`.
- A leaf with key `K`: a key below `from` needs no leaves under `P`; above `end`, no leaves, and more follows; between them, exactly one leaf with that key and value.

The root is opened by its hash even when it is short. Nodes are opened by a new private reader that returns child references as raw RLP. It must not panic on any bytes: bad hex-prefix flags, a wrong item count or trailing
bytes are `BadRange`. Fresh nodes from `build` are thrown away after each call.

- [x] **Step 4: Run them and see them pass**

Run: `blood test beth-trie` and `blood test beth-trie -k range --asan`
Expected: PASS for both.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-trie/range.blood pkg/beth-trie/range_tests.blood
git commit -s -m "Check ranges of a trie against its root"
```

---

### Task 3: Read a range with its proof

**Files:**
- Modify: `pkg/beth-trie/range.blood`
- Test: `pkg/beth-trie/range_tests.blood`

**Interfaces:**
- Consumes: `Leaf`, `check_range`, `Trie.prove`, and the private `load` of `trie.blood`.
- Produces:

```blood
/// Part of a trie in order, with what `check_range` needs to accept it.
pub struct Range { pub leaves: Vec<Leaf>, pub proof: Vec<Vec<u8>>, pub more: bool }

/// The leaves from `from` on. Stops after the first at or above `limit`, or once keys and values come to `max_bytes`, but not before the first leaf.
/// Reads at most 65 nodes for each leaf it returns, and 130 more.
pub fn Trie.range(mut t: Trie, from: beth.primitives.B256, limit: beth.primitives.B256, max_bytes: u64) -> Range needs { beth.db.Store } fails { beth.db.Error }
```

- [x] **Step 1: Write the failing tests**

```blood
test "ranges read one after another are the whole trie" {
    // For every trie of "every honest range is accepted", committed and opened again with `Trie.at_root`, and max_bytes of 0, 500 and u64.MAX:
    // start at zero with limit ff…ff; check_range on each answer equals its `more`; go on from the last key plus one until `more` is false.
    // The leaves together equal the sorted leaves. With max_bytes 0 every answer has one leaf.
}

test "a range ends with the first key at or above the limit" {
    // limit equal to a key: that key is the last leaf. limit between two keys: the higher one is the last leaf.
    // limit below `from`: one leaf.
}

test "a range reports a missing node" {
    // Remove one stored node on the way: .Err(.Missing(.Node)). A root that is not stored: the same.
}
```

- [x] **Step 2: Run them and see them fail**

Run: `blood test beth-trie -k range`
Expected: FAIL, `Trie.range` is not defined.

- [x] **Step 3: Implement `Trie.range`**

Walk in order with an explicit list of `(node, path)` still to visit, pushing a branch's children from `f` to `0` and skipping those whose keys all lie below `from`. A leaf counts 32 bytes plus its value.
`more` is whether a node was left to visit when it stopped. The proof is `prove(from)` followed by the nodes of `prove(last key)` it does not have yet.

- [x] **Step 4: Run them and see them pass**

Run: `blood test beth-trie`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-trie/range.blood pkg/beth-trie/range_tests.blood
git commit -s -m "Read ranges of a trie with their proofs"
```

---

### Task 4: Negotiate `snap/2` beside `eth`

**Files:**
- Modify: `pkg/beth-net/eth.blood` (`Peer`, `hello`, `read_hello`, `introduce`, `request`)
- Test: `pkg/beth-net/snap_tests.blood`

**Interfaces:**
- Produces:

```blood
/// In `Peer`: the number of `snap`'s first message, or `None` when the peer does not speak `snap/2`.
priv snap: Option<u64>
pub fn Peer.has_snap(p: Peer) -> bool
/// Name, best `eth` version, and whether the peer speaks `snap/2`.
priv fn read_hello(body: [u8]) -> (str, u64, bool) fails { Error }
/// `snap` comes after `eth`, which takes 17 numbers in version 68 and 18 in version 69.
priv fn snap_offset(version: u64) -> u64
/// Sends a request and returns what follows the id in the reply that carries it, item by item. What the peer asks meanwhile is answered.
priv fn exchange(mut p: Peer, kind: u64, reply: u64, query: Vec<u8>) -> Vec<Vec<u8>> needs { Wire, beth.db.Store } fails { Error }
```

- [x] **Step 1: Write the failing test**

```blood
namespace beth.net

/// A Hello body with these capabilities.
priv fn hello_with(caps: Vec<(str, u64)>) -> Vec<u8>

test "snap/2 is offered and recognised beside eth" {
    let mine = hello(Identity { secret: uint.U256.from_u64(5), client: "x", config: rules() })?
    assert read_hello(mine)? == ("x", 69, true)
    assert read_hello(hello_with([("eth", 68), ("snap", 1)]))? == ("x", 68, false)
    assert read_hello(hello_with([("eth", 69), ("snap", 1), ("snap", 2)]))? == ("x", 69, true)
    assert read_hello(hello_with([("snap", 2), ("eth", 68)]))? == ("x", 68, true)
    assert (try { read_hello(hello_with([("snap", 2)]))? }) is .Err(.Incompatible)
    assert snap_offset(68) == 33 && snap_offset(69) == 34
}
```

- [x] **Step 2: Run it and see it fail**

Run: `blood test beth-net -k snap`
Expected: FAIL, `read_hello` returns two values and `snap_offset` is not defined.

- [x] **Step 3: Implement**

Add `["snap", 2]` after the `eth` entries in `hello`. Set `snap` in `introduce`. Move the body of `request` into `exchange`, and make `request` call it and read the items of its one list, so that the behaviour for `eth` stays as it is: a
reply with another id is passed over, a reply without a list is `Malformed`.

- [x] **Step 4: Run the package's tests**

Run: `blood test beth-net`
Expected: PASS, the old ones too.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-net/eth.blood pkg/beth-net/snap_tests.blood
git commit -s -m "Negotiate snap/2 beside eth"
```

---

### Task 5: Answer `snap/2` requests

**Files:**
- Create: `pkg/beth-net/snap.blood`
- Modify: `pkg/beth-net/eth.blood` (`answer` hands over numbers from `p.snap` to `p.snap + 9`)
- Test: `pkg/beth-net/snap_tests.blood`

**Interfaces:**
- Consumes: `Trie.range`, `Trie.account_at`, `Trie.storage_at`, `beth.evm.has_state`, `beth.evm.access_list`, `SOFT_REPLY`.
- Produces:

```blood
/// Answers message `kind`, counted from `snap`'s first. `None` for a reply nobody waits for any more.
priv fn answer_snap(kind: u64, body: [u8]) -> Option<(u64, Vec<u8>)> needs { beth.db.Store } fails { Error }

priv fn account_query(root: beth.primitives.B256, from: beth.primitives.B256, limit: beth.primitives.B256, max_bytes: u64) -> Vec<u8>
priv fn slot_query(root: beth.primitives.B256, accounts: Vec<beth.primitives.B256>, from: beth.primitives.B256, max_bytes: u64) -> Vec<u8>
/// For code and for access lists, which are both asked for by hash.
priv fn hash_list_query(hashes: Vec<beth.primitives.B256>, max_bytes: u64) -> Vec<u8>

/// An account as `snap` sends it: an empty storage root and an empty code hash are empty strings.
priv fn put_slim(mut out: Vec<u8>, a: beth.trie.Account)
priv fn read_slim(mut r: beth.rlp.Reader) -> beth.trie.Account fails { beth.rlp.Error }
```

The messages, each a list that starts with the request id:

| Number | Message | After the id |
| --- | --- | --- |
| 0 | GetAccountRange | root, from, limit, bytes |
| 1 | AccountRange | `[[hash, slim account], …]`, `[proof node, …]` |
| 2 | GetStorageRanges | root, `[account hash, …]`, from, limit, bytes. From and limit may be empty strings, and count for the first account only |
| 3 | StorageRanges | `[[[slot hash, value], …], …]`, `[proof node, …]`. The value is a byte string that holds the RLP of the number, which is the trie's own value |
| 4 | GetByteCodes | `[code hash, …]`, bytes |
| 5 | ByteCodes | `[code, …]`, in the order asked, unknown ones left out |
| 6, 7 | Removed in `snap/2` | `Malformed` |
| 8 | GetBlockAccessLists | `[block hash, …]`, bytes |
| 9 | BlockAccessLists | `[access list or 0x80, …]`, one for each hash asked, cut off at the end when too large |

- [x] **Step 1: Write the failing tests**

```blood
/// A state of 300 accounts. Number 0 to 2 have 1, 40 and 3,000 slots, 3 to 5 have code (4 and 5 the same), the rest a balance only.
/// Returns its root and the accounts sorted by hash.
priv fn make_state() -> (beth.primitives.B256, Vec<(beth.primitives.B256, beth.trie.Account)>) needs { beth.db.Store } fails { beth.db.Error }
/// The parts of an answer after the id, which must be 5.
priv fn parts_of(reply: Option<(u64, Vec<u8>)>, kind: u64) -> Vec<Vec<u8>> fails { Error }

test "a slim account is read as it was written" {
    // EMPTY, one with only a storage root, one with only code, one with both. EMPTY is c4 80 80 80 80.
    // A 32-byte EMPTY_ROOT or EMPTY_CODE in place of the empty string is read as the same account.
}

test "answers stay within their bounds" {
    // bytes of 0 and of u64.MAX: at least one account, and at most SOFT_REPLY plus one leaf and two proofs of 65 nodes.
    // 2,000 hashes in one request for code, slots or lists: 1,024 are looked at.
    // Storage of accounts 0, 1, 2 with 2,000 bytes: 0 and 1 whole, 2 cut, proof present. Account 0 alone: no proof.
}

test "a state that is not kept gets an empty answer" {
    // Unknown root: accounts and slots both answer with two empty lists.
    // One inner node of the state removed from the store: a range that needs it answers with two empty lists.
    // A node that does not decode: .Err(.Store(.Corrupt(.Node))).
}

test "lists and code are found by hash" {
    // Access lists for [known, unknown, known] come back as [list, 0x80, list]; with bytes of 1, only the first.
    // Code for [3's, unknown, 4's] comes back as two items.
}

test "a damaged request is refused and never panics" {
    // Every prefix of each of the four queries, and each with one byte changed at every place: an answer or .Err(.Malformed).
    // Kinds 6 and 7: .Err(.Malformed). Kinds 1, 3, 5, 9: .None.
}
```

The access lists in these tests are stored with `beth.db.Store.put(.AccessList, …)` as the bytes of two valid lists, `b"\xc0"` and one with a single account. Task 7 uses lists that real blocks made.

- [x] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k snap`
Expected: FAIL, `answer_snap` is not defined.

- [x] **Step 3: Implement**

- The byte limit is the smaller of the request's and `SOFT_REPLY`. At most 1,024 hashes are read from any list (`MAX_HEADERS`).
- A root that `has_state` does not know, and any `Missing(.Node)` on the way, give two empty lists. Other store errors are `Error.Store`.
- Account ranges always carry their proof, also when empty.
- Storage: one range after another, each with the bytes still left, until they are used up. An account that does not exist ends the answer. A range that starts at zero and reaches the end of its
  storage needs no proof. Any other carries one and is the last. An account without slots adds nothing, as in go-ethereum.
- Storage and code are read with `Trie.storage_at` and the `Code` table, by hash only.

- [x] **Step 4: Run the package's tests**

Run: `blood test beth-net`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-net/snap.blood pkg/beth-net/eth.blood pkg/beth-net/snap_tests.blood
git commit -s -m "Serve state ranges, code and access lists over snap/2"
```

---

### Task 6: Ask for state, and accept only what is proven

**Files:**
- Modify: `pkg/beth-net/snap.blood`
- Test: `pkg/beth-net/snap_tests.blood`

**Interfaces:**
- Consumes: `exchange` (Task 4), the queries and `read_slim` (Task 5), `check_range` (Task 2).
- Produces, for the download in plan 3:

```blood
pub struct AccountRange { pub accounts: Vec<(beth.primitives.B256, beth.trie.Account)>, pub more: bool }
/// Slots of one account, as leaves of its storage trie.
pub struct SlotRange { pub slots: Vec<beth.trie.Leaf>, pub more: bool }

/// Accounts from `from` to `limit`. `None` when the peer does not have this state. `more` is about what lies at or below `limit`.
pub fn Peer.accounts(mut p: Peer, root: beth.primitives.B256, from: beth.primitives.B256, limit: beth.primitives.B256, max_bytes: u64) -> Option<AccountRange>
    needs { Wire, beth.db.Store } fails { Error }
/// Slots of accounts given by hash and storage root, none of them empty. The first starts at `from`. Answers for the first few only, the last one perhaps in part.
pub fn Peer.slots(mut p: Peer, root: beth.primitives.B256, accounts: Vec<(beth.primitives.B256, beth.primitives.B256)>, from: beth.primitives.B256, max_bytes: u64) -> Option<Vec<SlotRange>>
    needs { Wire, beth.db.Store } fails { Error } requires !accounts.is_empty()
/// The codes the peer has, each with the hash it was asked by.
pub fn Peer.codes(mut p: Peer, hashes: Vec<beth.primitives.B256>, max_bytes: u64) -> Vec<(beth.primitives.B256, Vec<u8>)> needs { Wire, beth.db.Store } fails { Error }
/// Access lists of blocks given by hash and by the list hash in their header. `None` where the peer has none; fewer than asked when it stopped early.
pub fn Peer.access_lists(mut p: Peer, blocks: Vec<(beth.primitives.B256, beth.primitives.B256)>, max_bytes: u64) -> Vec<Option<Vec<u8>>> needs { Wire, beth.db.Store } fails { Error }
```

Each is its query, `exchange`, and a private check without a wire, which the tests call: `read_accounts(parts, root, from, limit)`, `read_slots(parts, accounts, from)`, `read_codes(parts, hashes)`, `read_access_lists(parts, blocks)`. `parts` is what
`exchange` returns. All fail with `Error`.

- [x] **Step 1: Write the failing tests**

```blood
test "what one node serves, another accepts" {
    // On make_state(): accounts from zero in steps of 2,000 bytes until `more` is false equal the sorted accounts.
    // The same within one of 16 buckets: nothing past the limit comes back, and `more` is false at its end.
    // Slots of accounts 0, 1, 2, going on from the last slot plus one, equal what was written.
    // Codes and access lists come back under the right hashes.
}

test "an empty stretch is not the same as a missing state" {
    // Limits between two neighbouring accounts: .Some with no accounts and more == false.
    // Slots from past the last one of account 1: .Some([one range without slots, more == false]).
    // Two empty lists: .None for both.
}

test "answers that do not hold up are refused" {
    // Each is .Err(.Malformed):
    // accounts: one left out, balance changed, two past the limit, a proof node dropped, a part missing, a third part, trailing bytes inside an account;
    // slots: more ranges than accounts, ranges of accounts 0 and 1 swapped, a range before the last cut short,
    //        a value of 33 bytes, a value with a leading zero, zero itself;
    // codes: one never asked for, two in the wrong order, one sent twice, a changed byte;
    // lists: more than asked, a changed byte, one that hashes right and is not an access list.
    // And every prefix, and one changed byte at every place, of an honest answer of each kind: accepted with the honest content, .Err(.Malformed),
    // or reported as something the peer does not have. Never other content.
}
```

- [x] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k snap`
Expected: FAIL, `read_accounts` is not defined.

- [x] **Step 3: Implement**

- Accounts: encode each again with `Account.encode` and give those leaves to `check_range`. A server ends with the first account at or above `limit`, so exactly one may lie above it: drop it after the check
  and set `more` to false. A last account at `limit` also ends the range. No accounts with a proof is an empty stretch.
- Slots: every range but the last is whole, so it is checked without a proof and from zero (the first from `from`, which then needs the proof and is the last). The proof belongs to the last range. No ranges with a proof is an empty rest of the first account. A
  range list longer than `accounts` is refused before anything is hashed. Values must decode as one canonical number that is not zero.
- Codes: walk through `hashes` once; a code whose hash does not come up in the rest is refused.
- Access lists: keccak of the bytes must equal the header's hash and `beth.rlp.is_access_list` must accept them. `0x80` is `None`.
- Every `BadRange` and RLP error becomes `Error.Malformed`.
- A call on a peer without `snap/2` fails with `Error.Incompatible`.

- [x] **Step 4: Run the package's tests**

Run: `blood test beth-net` and `blood test beth-net -k snap --asan`
Expected: PASS for both.

- [x] **Step 5: Commit**

```bash
git add pkg/beth-net/snap.blood pkg/beth-net/snap_tests.blood
git commit -s -m "Ask for state over snap/2 and check every answer"
```

---

### Task 7: Two nodes over a real socket, and documents

**Files:**
- Modify: `apps/beth-cli/main_tests.blood`, `README.md`, `SECURITY.md`

**Interfaces:**
- Consumes: everything above; `grow`, `greet`, `identity`, `open_chain`, `Tcp` as the existing socket test uses them.

- [x] **Step 1: Write the test**

```blood
/// Amsterdam from the first block, with the four contracts every block calls at its end and one contract with storage.
priv const AMSTERDAM_GENESIS: str

test "one node reads another's state, code and access lists over a real socket" {
    // The server grows 20 blocks and serves. The client has the genesis only, dials, and asserts:
    //   p.has_snap()
    //   headers of the last 20 blocks, fetched with a Download, name the state root and the list hashes
    //   every account of the head's state arrives in pieces of 300 bytes, with more == false at the end, and equals the server's
    //   the contract's slots and every code arrive
    //   all 20 access lists arrive and each hashes to its header's access_list_hash
    //   asking for the state of an unknown root gives .None, and the session still answers the next question
}
```

The constants named here are private to `beth-evm/block.blood`; copy the addresses. The genesis is `GENESIS` with `pragueTime`, `osakaTime` and `amsterdamTime` of 0 and these in `alloc`, each with nonce 1 and code `0x00`: the addresses of `WITHDRAWAL_REQUESTS`, `CONSOLIDATION_REQUESTS`,
`BUILDER_DEPOSITS` and `BUILDER_EXITS` in `beth-evm`. One more account has code and three slots. `grow` must pass `slot: .Some(h.number + 1)` once `config.amsterdam` is set.

- [x] **Step 2: Run it**

Run: `blood test beth-cli -k "over a real socket"`
Expected: PASS for the new and the old one. If it fails, the fault is in Tasks 4 to 6: fix it there, with a test there.

- [x] **Step 3: Update the documents**

- `README.md`, row `beth-net`: after "`eth/68` and `eth/69`" add ", serving state over `snap/2`". Row `beth-trie`: "and proofs" becomes "proofs of keys and of ranges".
- `SECURITY.md`: say, where it lists what peers can ask for, that peers can also read recent state, code and access lists, at most 2 MiB an answer. It is public data.
- Neither says that Beth can snap sync. It cannot yet.

- [x] **Step 4: Run everything**

Run: `blood check`, `blood lint`, `blood test --timeout=120`, then `python3 apps/beth-cli/devnet/live.py BETH` with a fresh build.
Expected: no warnings, all tests pass, every live check says `ok`.

- [x] **Step 5: Commit**

```bash
git add apps/beth-cli/main_tests.blood README.md SECURITY.md
git commit -s -m "Test snap/2 between two nodes and describe it"
```

- [x] **Step 6: Ask go-ethereum's bootnodes, once the user agrees**

This is not committed. In a throwaway copy of the repository, a small program dials one Hoodi bootnode at a time and sends at most 10 requests in all: two account ranges, two storage ranges, code, access lists, and one unknown
root. At most 5 MB. It passes when every answer goes through the checks of Task 6. Wait 35 seconds before dialling the same address again. Report what was asked and what came back.
