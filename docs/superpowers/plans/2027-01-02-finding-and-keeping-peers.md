# Snap Sync Stage 3: Finding and Keeping Peers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Beth finds nodes on the public DNS node list, asks a full node again until it has room, and answers strangers' questions about state without slowing itself down.

**Architecture:** The `Wire` service that the program lends each session also hands out turns, so that one state answer is computed at a time. `Dialer` learns that a full node is not a failed one. A new pure module in
`beth-net` walks a signed node list one lookup at a time over a `Names` service; `beth-cli` provides it over UDP and passes what it finds to the same `Dialer` that discovery feeds.

**Tech Stack:** Blood 0.0.30, the existing packages `beth-net` and `beth-cli`. No new dependency. Python for the live checks, as today.

**Spec:** [`docs/superpowers/specs/2027-01-01-snap-sync-design.md`](../specs/2027-01-01-snap-sync-design.md), "Finding and keeping peers", stage 3.

## Done

Merged to `main` as `007c2e3` on 2 January 2027. Where the text below and the code differ, the code is right: a guest's 5 seconds start when it is accepted, a long session that ends with "full" clears old failures, 100.64.0.0/10 has
rules of its own, and a walk of the list ends early when the resolver falls silent.

Measured: one `Store.get` beside 16 sessions that ask for state without pause took 13 µs before and 0.76 µs after, 0.16 µs at rest. In the live check a full node let the other in 128 seconds after it had refused.

Task 7 step 5, the same day: 30 minutes on Hoodi with `--discovery on`, no consensus client, no block or state asked for. The list was read whole in about 25 minutes: 336 nodes, 335 on the chain, 5 entries never came. Discovery alone found 17 on the chain among
1,866 that answered. At the end 329 nodes could be dialled and 246 were full. Sessions opened with two Geth and two reth nodes, two bootnodes, and a network scanner at one address 16 times. One Geth node that is no bootnode stayed for the last 18 minutes, the two bootnodes for the last 12 and 13. No
fault in the log.

Not explained yet: both reth nodes accepted several times and were gone within 5 seconds each time. Look into it before stage 4, since it may be something Beth does.

Carried over to stage 4:

- A busy Beth answers questions about state with nothing. Ask again after a pause, and do not count it as a lack. Turns go to whoever wakes first.
- `Record`, `Node` and `Prospect` need the `snap` entry, and Beth's own record should announce it.
- A node that moved can stay at its old address until the list changes or discovery meets it: keep the address the list offered and switch when a visit fails.
- A list of thousands is not read to its end on a bad resolver, always in the same order: shuffle the names below a branch.

## What is left for stage 4

The design asks for three things *during a snap sync*: dial nodes with a `snap` entry first, give at most 4 of 16 sessions to peers without `snap/2`, and keep an idle `snap/2` session. Beth has no snap sync until stage 4, so nothing could use or
test them now. They go into that plan. A session is already kept until the peer ends it unless the peer lacks a block twelve times in a row.

## Measured before writing this

- The live root of `all.hoodi.ethdisco.net` carries a signature that fits go-ethereum's key. The example root in EIP-1459 does **not** fit the key beside it, so no test uses that signature. Its entry names do fit their contents.
- Answers are small: 186 bytes for a branch, 307 for a record.
- The resolver here lost about one lookup in three and often needed a second or third try. A lost branch hides everything below it, so lost lookups are asked again.
- go-ethereum walks a list at no more than 3 lookups a second, waits 5 seconds for each, and looks at the root again after 30 minutes.

## Global Constraints

- No mocks, no stubs, no slop. Tests use `beth.db.Store.Memory`, real sessions, real signatures and real sockets.
- Commit messages: concise imperative style, no `Co-Authored-By` trailers, signed off with `git commit -s`.
- Branch from `main`. Pushing needs the user's word.
- `beth-net` keeps `caps: []`. Sockets and files stay in `beth-cli`.
- Peer input, DNS answers included, must never crash Beth or cost it memory without bound.
- "Nodes from the list get no special trust. They pass through the same limits for each address range as discovered ones."
- "A node that says 'too many peers' (devp2p reason 4) is asked again after 2 minutes, plus up to 30 seconds at random, and the wait does not grow."
- "A walk fetches at most 4,096 entries, one at a time, and starts again after 30 minutes. A list that cannot be read is reported once and does not stop anything."
- No test and no check contacts anything but 127.0.0.1, except Task 7 step 5, which needs the user's word.
- Before each commit: `blood check`, `blood lint` and the tests of the package. Before the last one also `blood test --timeout=120` and `blood build beth.cli.main -o beth`.

## Review Focus

1. **No usable resolver:** no `/etc/resolv.conf`, a network that drops TXT answers, or no network at all. Beth says so once and runs on with discovery. Task 6.
2. **Names that come back damaged or forged:** wrong id, another question, compression pointers that loop, an answer cut off. Ignored like a lost one. Task 4.
3. **A guest that keeps asking for state while Beth waits for a block from the same or another peer:** the block still arrives within its 15 seconds. Task 1.
4. **A full node that never gets room:** it is asked every 2 to 2.5 minutes for days, and does not push better nodes out of the list. Task 3.
5. **A list whose signer went wrong:** an entry that names itself, a tree with no end, records on another chain or without an address. The walk ends. Task 5.

## Files

| File | Responsibility |
| --- | --- |
| `pkg/beth-net/eth.blood` | `Wire` hands out turns; `turn_away` |
| `pkg/beth-net/snap.blood` | The answer for when no turn came |
| `pkg/beth-net/dialer.blood` | Full nodes; counts for the log |
| `pkg/beth-net/names.blood` (new) | TXT questions and answers as bytes (RFC 1035) |
| `pkg/beth-net/nodelist.blood` (new) | A signed node list (EIP-1459), walked one lookup at a time |
| `pkg/beth-net/discovery.blood` | `Settings.fits`, used for list records too |
| `apps/beth-cli/peers.blood` | The turnstile, and the doorman for guests over the limit |
| `apps/beth-cli/names.blood` (new) | The resolver's address, the UDP side of `Names`, and the thread that walks the list |
| `apps/beth-cli/main.blood` | `--node-list`, `--dns-server` |
| `apps/beth-cli/devnet/nodelist.py` (new), `live.py` | A DNS server with a signed list; checks `list` and `full` |

---

### Task 1: One state answer at a time

**Files:**
- Modify: `pkg/beth-net/eth.blood` (`Wire`, `answer`), `pkg/beth-net/snap.blood`, `apps/beth-cli/peers.blood` (`Tcp` and its callers), `apps/beth-cli/main.blood`, `README.md` (the limit added in stage 2)
- Test: `pkg/beth-net/snap_tests.blood`, `apps/beth-cli/main_tests.blood`

**Interfaces:**
- Produces:

```blood
/// In `service Wire`: waits for this session's turn to compute a costly answer. False when none came soon enough.
fn take_turn() -> bool;
/// Gives back a turn that `take_turn` granted.
fn end_turn();

/// In `snap.blood`: the answer of a node that has nothing of what was asked for.
priv fn empty_answer(kind: u64, body: [u8]) -> Option<(u64, Vec<u8>)> fails { Error }

/// In `peers.blood`:
priv layer Tcp(fd: view std.os.Fd, turns: view Shared<Semaphore>, limit: u64): beth.net.Wire needs { std.sys.Net, std.sys.Poll, std.sys.Clock }
/// Longest wait for a turn. Well below `PATIENCE`, since the answer to a question of our own may be waiting behind it.
priv const TURN_WAIT: u64 = 2 * SECOND
```

- [ ] **Step 1: Write the failing tests**

In `snap_tests.blood`, `Pipes` gets two more parameters: whether turns are granted, and a count of turns taken and not given back.

```blood
test "a state question without a turn gets an empty answer" {
    // Turns refused: GetAccountRange and GetStorageRanges get two empty lists, GetByteCodes and GetBlockAccessLists one,
    // each under the id asked with. Nothing is read from the store: it is empty and the root unknown to it.
    // A damaged question is still .Err(.Malformed). Headers are served without a turn. The session goes on.
}

test "a turn is given back whatever becomes of the answer" {
    // After a good answer, an unknown root, a malformed question, and .Err(.Store(.Corrupt(.Node))): no turn is out.
}
```

In `main_tests.blood`, over a real socket:

```blood
test "a peer waits for its turn to be told about state" {
    // The test holds the only permit. A client asks for accounts: .None, after 2 to 4 seconds. It asks for a header: answered.
    // The test releases the permit. The client asks again on the same session: .Some.
}
```

- [ ] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k turn` and `blood test beth-cli -k turn`
Expected: FAIL, `take_turn` is not defined.

- [ ] **Step 3: Implement**

- In `answer`: kinds 0, 2, 4 and 8 of `snap` take a turn before `answer_snap` and give it back with `defer` before the reply is sent. Without a turn the reply is `empty_answer`. Other kinds need no turn.
- `empty_answer` reads the question as strictly as `answer_snap` does, through the same parser.
- `Tcp` uses `Semaphore.acquire_timeout` and `release` on one semaphore with one permit, made in `serve_peers` and shared by every session, those Beth dialled included. `beth sync` makes its own.
- `README.md`: the sentence from stage 2 says that peers can ask as often as they like. It becomes: one state answer is computed at a time, and a peer that cannot get a turn within two seconds is told there is nothing.

- [ ] **Step 4: Run the tests of both packages**

Run: `blood test beth-net` and `blood test beth-cli --timeout=120`
Expected: PASS.

- [ ] **Step 5: Measure**

In a throwaway copy, release build, disk store, 70,000 slots: the time of one `Store.get` while 16 sessions ask for the storage without pause. Stage 2 measured 0.43 µs at rest, 1.4 µs beside one serving thread and 10.9 µs beside 16.
Expected: near the figure for one thread. Put the numbers in the report.

- [ ] **Step 6: Commit**

```bash
git commit -s -m "Compute one state answer at a time"
```

---

### Task 2: Tell a guest that there is no room

**Files:**
- Modify: `pkg/beth-net/eth.blood`, `apps/beth-cli/peers.blood` (`accept_guests`, `serve_guests`)
- Test: `pkg/beth-net/snap_tests.blood` for the session, `apps/beth-cli/main_tests.blood` for the socket

Beth hangs up on guests over its limits without a word, so another Beth takes it for a node that fails. go-ethereum finishes the encrypted handshake and sends reason 4 before any Hello.

**Interfaces:**
- Produces:

```blood
/// Answers a peer that dialled us only to say that there is no room (devp2p reason 4).
pub fn turn_away(id: Identity, e: Entropy) needs { Wire } fails { Error }
```

- [ ] **Step 1: Write the failing tests**

```blood
test "a guest over the limit is told so" {
    // beth-net, both ends in memory: `dial` against `turn_away` gives .Err(.Disconnected(4)).
}

test "a full node says so and still hangs up on a crowd" {
    // beth-cli, real sockets: with every seat taken, one more `dial` gives .Err(.Disconnected(4)) within a second.
    // Ten connections that say nothing, then one that dials: the silent ones are closed within 6 seconds, and no more than 5 are open at once.
}
```

Seats are filled by passing the address list `open` already full, as the tests of `admits` do; no 25 sessions are needed.

- [ ] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k limit`
Expected: FAIL, `turn_away` is not defined.

- [ ] **Step 3: Implement**

- `turn_away`: read the auth packet, send the ack, then `[4]` as an RLP list under `DISCONNECT`. Uncompressed, since no Hello was exchanged. Read nothing more.
- One more thread, the doorman, takes guests over the limits from a channel of 4 and gives each at most 5 seconds. When the channel is full, Beth hangs up as today. A stranger can thus cost one key agreement at a time and no seat.

- [ ] **Step 4: Run the tests of both packages**

Run: `blood test beth-net` and `blood test beth-cli --timeout=120`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -s -m "Tell guests over the limit that there is no room"
```

---

### Task 3: Ask a full node again, soon and without end

**Files:**
- Modify: `pkg/beth-net/dialer.blood`, `apps/beth-cli/peers.blood` (`seek`), `apps/beth-cli/discovery.blood` (the log line)
- Test: `pkg/beth-net/dialer_tests.blood`

**Interfaces:**
- Produces:

```blood
/// In `enum Visit`: it is a peer, but had no room (devp2p reason 4).
Full
/// Wait before a full node is asked again, and the most added to it at random.
priv const REDIAL_FULL: u64 = 2 * MINUTES
priv const REDIAL_SPREAD: u64 = 30_000

/// How the nodes stand that could be dialled.
@derive(Copy, Eq, Show)
pub struct Tally { pub known: u64, pub open: u64, pub full: u64 }
pub fn Dialer.tally(d: Dialer) -> Tally
```

- [ ] **Step 1: Write the failing test**

```blood
test "a full node is asked again every two minutes or so" {
    let d = Dialer.new([], KEY)
    let n = prospect(1, 0x08080801)
    d.offer(n, 0)
    let now: u64 = 0
    let waits: Vec<u64> = []
    for _ in 0..500 {
        assert d.next(now) is .Some(_)
        d.done(n.id, .Full, now)
        assert d.tally() == Tally { known: 1, open: 0, full: 1 }
        let .Some(p) = d.prospects.get_cloned(n.id) else { fail std.NotFound {} }
        assert d.next(p.not_before - 1) is .None
        waits.push(p.not_before - now)
        now = p.not_before
    }
    // The waits lie in [2 min, 2.5 min], and at least 100 of the 500 differ.
}
```

Further cases in the same test:
- `Failed` after `Full` waits 1 minute the first time, as for a node that never failed; `Full` after three `Failed` waits 2 to 2.5 minutes, and the count of failures stays.
- `tally().full` drops to 0 after `Served`, and after `Failed`.
- With `MAX_PROSPECTS` nodes, half of them full and one failed, a new node takes the place of the failed one.

- [ ] **Step 2: Run it and see it fail**

Run: `blood test beth-net -k "full node"`
Expected: FAIL, `Full` is not a variant.

- [ ] **Step 3: Implement**

- The random part comes from `key.hash13` over the node's id and the time, as `beth-net` has no randomness of its own. `Dialer` keeps the key it is given.
- `Full` leaves `failures` as it is. `Prospect` notes `full` for the tally.
- `seek`: `.Disconnected(4)` is `Full`, `is_useless` stays, everything else as today.
- The log line of discovery gains: `; $known nodes to dial, $full of them full, $open dialled or in session`. It is printed when any of its numbers changed, at most every 10 seconds, as today. The live check `discover` reads the start of this line, which stays.

- [ ] **Step 4: Run the tests**

Run: `blood test beth-net` and `blood test beth-cli --timeout=120`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -s -m "Ask full nodes again every two minutes"
```

---

### Task 4: TXT questions and answers

**Files:**
- Create: `pkg/beth-net/names.blood`
- Test: `pkg/beth-net/names_tests.blood`

**Interfaces:**
- Produces:

```blood
/// Largest answer taken; it is also what the question allows.
pub const MAX_ANSWER: u64 = 1232
/// A question for the TXT records of `name`, with recursion and room for `MAX_ANSWER` bytes (EDNS0).
pub fn txt_question(id: u16, name: str) -> Vec<u8> fails { Error }
/// The texts in the answer to that question, each joined from its pieces. Empty when the name has none or does not exist. Fails for anything else, an answer cut off included.
pub fn read_texts(answer: [u8], id: u16, name: str) -> Vec<str> fails { Error }
```

- [ ] **Step 1: Write the failing tests**

```blood
test "a TXT question is written as RFC 1035 says" {
    // id 0x1234, name "a.example": the exact bytes below, which end in the OPT record with 1232.
    // .Err(.Malformed): "", "a..b", a label of 64 bytes, a name of 254, a name with a byte outside letters, digits, '-' and '_'.
}

test "texts are read from real answers" {
    // Two answers captured from the public Hoodi list, below.
    // One made by hand with two strings in one TXT record, one with a CNAME before it, and one without compression.
    // Status 3 (no such name): []. Letters of the name in another case: accepted.
}

test "other answers are refused and nothing panics" {
    // .Err(.Malformed): another id, a question instead of an answer, another name, another type, status 2, the TC bit, a TXT record
    // whose strings run past it, a record past the end, a name whose pointers run in a circle, bytes that are not UTF-8.
    // Every prefix of the captured answers, and every byte changed in four ways: no panic, and either the same texts or an error or other text.
}
```

The question for `a.example` with id 0x1234:

```
1234010000010000000000010161076578616d706c65000010000100002904d0000000000000
```

Two answers from the public Hoodi list to questions with id 0x1234, captured on 2 January 2027. The first, for `WW7OVY6U3VNVPWB537MBMLYLT4.all.hoodi.ethdisco.net`, has one text of 95 bytes; the second, for
`ASEM74AZTORBN2FMVKNB3JUJNQ.all.hoodi.ethdisco.net`, one of 216:

```
1234818000010001000000011a5757374f5659365533564e565057423533374d424d4c594c543403616c6c05686f6f646908657468646973636f036e65740000100001c00c00100001000150cd00605f656e72747265652d6272616e63683a553447414a5a36374454494257483532584154535349494445592c475458325a5244424e4b34514f454852544c41354f4d453459412c4153454d3734415a544f52424e32464d564b4e42334a554a4e510000291000000000000000

1234818000010001000000011a4153454d3734415a544f52424e32464d564b4e42334a554a4e5103616c6c05686f6f646908657468646973636f036e65740000100001c00c00100001000150e300d9d8656e723a2d4a323451466a41704c7464324c6d45437430686a684e6744744a36635f4a4a4475466f4575775672714979714f42665479654235745a4a526a41585a394b6a5669456458743735577877766a41717237656f4139484742714d474741614c44566d442d67325630614d66476844726773756141676d6c6b676e5930676d6c7768496439517a654a6332566a634449314e6d73786f514c35324666533674786c4271476a774434556d4579386c4c777548494b616c37452d4e666478556d6163326f4e3059334343646c2d4464575277676e5a660000291000000000000000
```

- [ ] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k TXT`
Expected: FAIL, `txt_question` is not defined.

- [ ] **Step 3: Implement**

Names in the answer are skipped and not followed: a name ends at a zero byte or at a pointer. Only the question's name is compared. At most 64 records are looked at.

- [ ] **Step 4: Run them, with ASan too**

Run: `blood test beth-net` and `blood test beth-net --asan`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -s -m "Read and write DNS text records"
```

---

### Task 5: Walk a signed node list

**Files:**
- Create: `pkg/beth-net/nodelist.blood`
- Modify: `pkg/beth-net/discovery.blood` (take `Settings.fits` out of the line that sets `c.fits`)
- Test: `pkg/beth-net/nodelist_tests.blood`

**Interfaces:**
- Consumes: `read_record`, `Record`, `beth.crypto.decompress`, `beth.crypto.verify`.
- Produces:

```blood
/// Looks up names. The program provides it over a resolver.
pub service Names {
    /// The texts under `name`. Fails when no usable answer came.
    fn texts(name: str) -> Vec<str> fails { Error };
}

/// A node list: who signs it and where it is.
pub struct ListAddress { pub key: beth.crypto.PublicKey, pub domain: str }
/// Reads `enrtree://KEY@DOMAIN`.
pub fn parse_list(s: str) -> ListAddress fails { Error }
/// The public list of the chain that begins with `genesis`.
pub fn known_list(genesis: beth.primitives.B256) -> Option<str>

/// What one lookup brought.
pub enum Found {
    Node(Record)
    /// Nothing to report; there is more to look up.
    Nothing
    /// The walk is over. `lost` entries never came.
    Finished { nodes: u64, lost: u64 }
    /// The root did not come, is not a root, has another signature, or is older than one seen before.
    BadRoot(RootFault)
}
@derive(Copy, Eq, Show)
pub enum RootFault { NoAnswer, Malformed, Signature, Older }

pub struct NodeList { .. }
pub fn NodeList.new(at: ListAddress) -> NodeList
/// Starts from the root again. What is known about the sequence number stays.
pub fn NodeList.restart(mut l: NodeList)
/// Makes one lookup.
pub fn NodeList.step(mut l: NodeList) -> Found needs { Names }

/// In `discovery.blood`: whether a record names a fork of our chain and a place to connect to.
pub fn Settings.fits(s: Settings, head_time: u64, r: Record) -> bool
```

`known_list` gives, with go-ethereum's key `AKA3AM6LPBYEUDMVNU3BSVQJ5AD45Y7YPOHJLEF6W26QOE4VTUDPE`, `enrtree://KEY@all.mainnet.ethdisco.net` and `enrtree://KEY@all.hoodi.ethdisco.net`. Note the source and its date beside them, as `bootnodes.blood` does.

- [ ] **Step 1: Write the failing tests**

The tests keep a zone in a layer `Zone` of `Names` (a map from name to texts) and sign it with `beth.crypto.sign`; a signature there is `r`, `s` and the parity byte, 65 bytes.

```blood
test "the public roots carry go-ethereum's signature" {
    // enrtree-root:v1 e=WW7OVY6U3VNVPWB537MBMLYLT4 l=FDXN3SN67NA5DKA4J2GOK7BVQI seq=1798853444 sig=hkcQ3Z-WMhfvUKUo623RfNVQ1vNA63MlsIFvE19ApM40ga447whaTBpuxgeTrHLRVcIUhfe0491T0XWvI_bZLwE
    // is accepted under `known_list(HOODI_GENESIS)`. Any character of e, l, seq or the first 64 bytes of sig changed: .BadRoot(.Signature) or .BadRoot(.Malformed).
    // The branch enrtree-branch:U4GAJZ67DTIBWH52XATSSIIDEY,GTX2ZRDBNK4QOEHRTLA5OME4YA,ASEM74AZTORBN2FMVKNB3JUJNQ belongs under WW7OVY6U3VNVPWB537MBMLYLT4.
}

test "a walk finds every record once" {
    // A tree of 300 records, 12 to a branch, three levels; some branches named twice. 300 records come out, then .Finished { nodes: 300, lost: 0 }.
    // One lookup a step. After `restart` with the same root: .Finished { nodes: 0, lost: 0 } after looking up the root alone, unless the last walk lost entries: then it runs again.
    // With a new root, seq higher, and one branch replaced: the walk runs again.
}

test "lost lookups are asked again at the end" {
    // Every name fails twice and then answers: all 300 come. One branch never answers: .Finished { nodes: 288, lost: 1 }, after 5 tries.
}

test "a bad list ends the walk or is stepped over" {
    // .BadRoot: no answer after 5 tries; text that is no root; another key; seq one lower than before, while the same seq is fine.
    // Counted as lost and stepped over: a text that does not hash to its name, a branch with a name that is not 26 letters of base32, a record that does not decode, a link where a record should be.
    // A branch that names itself cannot be made, as its name is its hash; a branch named by many others is looked up once.
    // A tree of more than 4,096 entries: 4,096 lookups after the root, then .Finished.
}
```

- [ ] **Step 2: Run them and see them fail**

Run: `blood test beth-net -k walk`
Expected: FAIL, `NodeList` is not defined.

- [ ] **Step 3: Implement**

- The signature covers the text up to, and not including, ` sig=`. It is checked with the first 64 of its 65 bytes.
- An entry's name is the base32 form, without padding, of the first 16 bytes of the keccak of its text: 26 letters.
- `l=`, the list of other lists, is read and not followed. The design names one list for each chain.
- The names still to look up are a queue. A lookup that failed goes to its end with its count of tries. `seen` holds every name ever queued in this walk, at most 4,096.
- Among several texts under one name, the first that starts with `enrtree` or `enr:` counts.
- `Settings.fits`: a fork that `accepts_fork` accepts, an IPv4 address and a TCP port. Discovery keeps checking the port itself, where it takes the address from the packet.

- [ ] **Step 4: Run them, with ASan too**

Run: `blood test beth-net` and `blood test beth-net --asan`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -s -m "Walk signed DNS node lists"
```

---

### Task 6: Use the list in `beth node`

**Files:**
- Create: `apps/beth-cli/names.blood`
- Modify: `apps/beth-cli/main.blood`, `apps/beth-cli/peers.blood` (`find_peers`)
- Test: `apps/beth-cli/main_tests.blood`

**Interfaces:**
- Consumes: Tasks 3 to 5.
- Produces:

```blood
/// `--node-list`: where else to look for peers with --discovery on. Empty for the chain's public list, `off`, or `enrtree://KEY@DOMAIN`.
/// `--dns-server`: resolver to ask, as IP:PORT. Empty for the first one in /etc/resolv.conf.

/// The first usable `nameserver` line, with port 53.
priv fn resolver_in(text: str) -> Option<std.sys.SocketAddr>
priv layer Resolver(server: std.sys.SocketAddr): beth.net.Names needs { std.sys.Net, std.sys.Poll, std.sys.Clock, std.sys.Random }
/// Walks the list again and again and hands fitting nodes to `dialer`.
priv fn read_list(at: beth.net.ListAddress, server: std.sys.SocketAddr, settings: beth.net.Settings, dialer: view Shared<Mutex<beth.net.Dialer>>)
    needs { std.sys.Net, std.sys.Poll, std.sys.Clock, std.sys.Random, std.sys.Stdio, std.tasks.Tasks, beth.db.Store }
```

- [ ] **Step 1: Write the failing tests**

```blood
test "the resolver is found in resolv.conf" {
    // "nameserver 192.0.2.1\n" gives 192.0.2.1:53. Comments with '#' and ';', tabs, and lines after the first are handled; "nameserver ::1" gives [::1]:53;
    // "", "nameserver", "nameserver x" give .None.
}

test "a text is looked up over a real socket" {
    // A UDP socket in the test answers with the bytes of Task 4. It first sends one with another id, which is ignored, then the right one.
    // A server that says nothing: .Err after 5 seconds, and not before 4.
}
```

- [ ] **Step 2: Run them and see them fail**

Run: `blood test beth-cli -k resolv`
Expected: FAIL, `resolver_in` is not defined.

- [ ] **Step 3: Implement**

- Each lookup has a fresh socket with a port the system picks, a random id, and 5 seconds. Answers from another address are ignored.
- At least a third of a second between two lookups. 30 minutes between the end of a walk and the next root, or 1 minute after a bad root, doubling up to 30.
- Say once: `reading the node list all.hoodi.ethdisco.net`. At the end of a walk, if the numbers changed: `node list: N nodes, M on this chain`. A bad root or a missing resolver is said once until it works again.
- The thread runs beside `discover` and `seek` in `find_peers`. Nothing in it can end the others.
- Messages when the options do not fit together: `--node-list needs --discovery on`, `--dns-server needs --discovery on`, `--node-list must be off or enrtree://KEY@DOMAIN`, `--dns-server must be IP:PORT`.
- `--discovery on` needs a `--bootnode` **or** a node list on this chain.
- The help of `--discovery` gains: "and asks your DNS resolver for a public node list". The usage text lists both options.

- [ ] **Step 4: Run the tests**

Run: `blood test beth-cli --timeout=120`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -s -m "Look for peers on the public node list"
```

---

### Task 7: Live checks and documents

**Files:**
- Create: `apps/beth-cli/devnet/nodelist.py`
- Modify: `apps/beth-cli/devnet/live.py`, `README.md`, `SECURITY.md`, `skills/beth/SKILL.md`

- [ ] **Step 1: Write the DNS server for the checks**

`nodelist.py` builds a signed tree from records and answers TXT questions on a UDP port of 127.0.0.1. It uses the curve and hash of `discv4.py`. It makes a node's record from that node's own `nodekey` file, which the check can read since it started the node. It can lose every third question, and it can serve a root signed
by another key.

- [ ] **Step 2: Write the check `list`**

- A node that is started with `--discovery on`, `--node-list` and `--dns-server`, and no bootnode, has a session with a node nobody named to it, within 30 seconds, while every third question is lost.
- It then reaches a head of 200 blocks that its consensus client names.
- Started against the root with the wrong signature, it says so once, has no session after 15 seconds, and still answers JSON-RPC.
- `--node-list` without `--discovery on`, and a `--dns-server` that is no address, are refused with the messages of Task 6.

- [ ] **Step 3: Write the check `full`**

- 40 sockets in the check connect to a node again and again and say nothing, so that its 25 seats stay taken.
- A second node, whose only bootnode is the first, says within 30 seconds that one node is full, and has no session with it.
- The sockets go away. Within 150 seconds the second node has its session.

Run: `python3 apps/beth-cli/devnet/live.py BETH list` and the same with `full`, `discover`, `guests`, `follow`, `pull`, `reads`, each in its own call.
Expected: every line says `ok`.

- [ ] **Step 4: Update the documents**

- `README.md`: the paragraph on `--discovery on` and the limit "Discovery is version 4, over IPv4" no longer say that there is no DNS node list. They say what the resolver learns and how to turn the list off.
- `SECURITY.md`: a row for the node list. Its signer can choose which nodes Beth hears of first, and cannot choose the chain; the resolver can withhold the list and learns that this machine looks for Ethereum nodes. The line on guests says that the 26th is told there is no room.
- `skills/beth/SKILL.md`: the two options, where it names `--discovery`.

Run everything: `blood check`, `blood lint`, `blood test --timeout=120`, `blood build beth.cli.main -o beth`, and `lighthouse.py`.

```bash
git commit -s -m "Check the node list and full nodes live and describe them"
```

- [ ] **Step 5: Look at the public network, once the user agrees**

`beth node` on Hoodi with `--discovery on` for 30 minutes, in a fresh data directory, with no consensus client, so that it asks for no block and no state. Report how many nodes the list gave, how many were on the chain, how many were full, how
many sessions opened and how long they lasted. Overnight, 12 of 8,046 greetings were accepted, so an evening without a session would not prove a fault.
