# Snap sync for Beth

Status: approved on 1 January 2027 with approach A, and changed on 2 January after the peer test: how peers are found and kept, and the order of
the stages. Stages 0 to 2 are done; the rest is not built yet.

## Intent

Beth can follow a chain only from its genesis, and it has done so for 100,000 of Hoodi's 4.3 million blocks. Reaching the
head that way would take longer and more disk than the development machine has. Snap sync fetches the newest state from peers,
proves it against a block the consensus client named, and then runs every later block as usual. That closes the
largest functional gap between Beth and a client people could rely on: following a public network at its head.

## Goals

1. `beth node --sync snap` on an empty data directory reaches Hoodi's head under Lighthouse and stays there.
2. No peer can make Beth accept a wrong state. At worst a peer wastes time.
3. Peak disk use stays close to the final size, and never passes a limit the user sets.
4. A stop or crash at any moment loses at most a few minutes of work.
5. Everything is testable on one machine between two Beth nodes, without mocks.

## Non-goals

- snap/1, trie healing, and chains that are not yet in Amsterdam.
- Mainnet. Nothing forbids it once it forks (26 January 2027 in Beth's configuration), but its state is far larger and it
  is not an acceptance target.
- Blocks, receipts and transaction lookups from before the pivot.
- A smaller trie format. Storing nodes by place alone would save about 43 bytes a slot, but it changes how Beth keeps
  several states at once. It deserves its own design.

What would make this a failure even if it ran: a state accepted without the final root check, a full disk, or dozens of
gigabytes drawn from the three Ethereum Foundation bootnodes.

## What was measured on Hoodi

Around block 4,332,300 on 1 January 2027, with a throwaway probe:

| | Value | How sure |
| --- | --- | --- |
| Accounts | 58 million | Good: 15 samples agree within 2% |
| Contracts with storage | 4.3 million | Good |
| Storage slots | at least about 590 million | Poor: big contracts were found by sampling blocks, and new ones kept appearing |
| Largest contracts | four of about 64.5 million slots each | Good |
| Wire size | 51 bytes an account or slot; code averages 1 kB | Good, the code from 150 samples |
| Download speed | 1.1 to 1.5 MB/s, the same from one peer or three | The local connection limits it |
| Disk, trie nodes | about 180 bytes a slot | 600,000 slots through Beth's own store |
| Disk, flat data | about 65 bytes a slot | The same |

| Projection | 590 million slots | 1 billion slots |
| --- | --- | --- |
| Download | 39 GB, 10 hours | 60 GB, 15 hours |
| Final state | 124 GB | 198 GB |
| Flat data, if kept whole beside it | 44 GB | 70 GB |

One billion is a cautious assumption, not a measurement. All three bootnodes offer
`snap/2` and answered every kind of request, including access lists for 185 blocks since the fork.

### Peers

| Test | Result |
| --- | --- |
| Discovery on Hoodi for 30 minutes | 1,919 nodes answered, 24 were on Hoodi, 6 opened a session. Three of those offered `snap/2`, all bootnodes |
| The public DNS node list `all.hoodi.ethdisco.net` | At least 328 nodes, at least 251 of them with a `snap` entry in their record |
| 257 nodes from it, bootnodes left out, each greeted about every 15 minutes for 8 hours | 12 of 8,046 greetings were accepted, by 8 nodes: 5 Geth, 2 ethrex, 1 Nethermind. All 8 offered `snap/2` |

88% of the greetings were refused for lack of room. The first node accepted after 1 hour 38 minutes, the third after 4 hours, and one accepted five times.
The test hung up after the greeting and asked for no state. How long such a session lasts, how fast it delivers, and whether the state is there
are still unknown. The download times above leave out the wait for peers.

## Approaches

| | Approach | For | Against |
| --- | --- | --- | --- |
| **A, chosen** | snap/2: keep accounts and slots flat, roll them forward with block access lists, build the trie once at the end | Simplest to get right, and go-ethereum's choice. The state is checked on arrival and again as a whole | Needs room for flat data; works only after Amsterdam |
| B | snap/2: build the trie while downloading | Less disk | Nodes on the edge of each piece are incomplete and keep changing as the pivot moves |
| C | snap/1: fetch the trie node by node to repair it | Works before Amsterdam | Slow, and snap/2 removes the messages it needs |

The user chose A on 1 January 2027, with one change: flat data is deleted step by step while the trie is built. The cost is
that a build which ends in the wrong root cannot be retried from the flat data, so the sync starts over. Every piece was
proven when it arrived, so that should only follow a bug or a damaged disk.

## How it works

```
waiting ──► downloading ──► building ──► following
            pivot moves      pivot fixed   ordinary block import
            every ~64 blocks
```

### 1. Waiting: choosing the pivot

- The consensus client names a head (`engine_forkchoiceUpdated` or `engine_newPayload`), as it does today.
- Beth fetches headers down from that head by parent hash, using the existing `ancestors` request. No peer can substitute one.
- The pivot is the block 64 below the head.
- All headers fetched here go to staging, never to the `Header` table. Elsewhere in Beth a stored header means a block that has been run:
  `import_block`, `Download.fetch` and fork choice all rely on that.
- The pivot must have an access list hash, and so must every block after it. If not, Beth stops and says that the chain is not in Amsterdam.

### 2. Downloading

The hashed-address space is split into 16 equal buckets by first hex digit. One session works on one bucket at a time, with
one request outstanding, asking for 500 kB. That size was faster than 2 MB in the measurements.

For a bucket, in order of hashed address:

1. `GetAccountRange` from the bucket's cursor to its end. Verify the range proof against the pivot's state root.
2. For each account in the answer, fetch code not stored yet (`GetByteCodes`, checked by hash) and storage
   (`GetStorageRanges`, checked against that account's storage root). Small contracts share a request. A large one is
   fetched piece by piece and has a slot cursor of its own.
3. Write accounts, slots and code, and move the cursor past every account whose storage and code are complete.

A cursor and the accounts and slots it covers are written in the same commit. Nothing beyond a cursor counts.

Code is shared between buckets, so it goes straight to the main store's `Code` table, and is committed there before the cursor that relies on it.
The same holds for code that arrives in access lists. A crash in between leaves unused code, never missing code.

**When the pivot moves.** Peers keep about 128 recent states. A peer that answers a state request with neither data nor proof is not asked
again at this pivot. Beth chooses a new pivot 64 below the head once the head is 120 blocks past the old one, or once every connected peer has
refused it. A new pivot always has a higher number than the old one; until there is one, Beth waits.

1. Fetch headers from the new pivot down to the old one. If the old pivot, or any block a bucket was last rolled to,
   is not an ancestor, start over.
2. Fetch the access list of each block between them (`GetBlockAccessLists`), at most 28 to a request and 512 in memory. Check each
   against its header.
3. Apply them in block order, to what has already been downloaded only:
   - an account behind its bucket's cursor takes the last balance, nonce and code in the list
   - a slot takes its last value if its account is behind the cursor, its contract's storage is complete, or the slot is
     behind that contract's slot cursor; zero deletes it
   - an account left with no balance, nonce or code is deleted, and one that never existed is not created
   - what lies ahead of the cursors is skipped, since it will be fetched at the new pivot
4. Ask again for the accounts at each cursor. Contracts whose storage was complete or partly done keep it, but need their new
   storage root to go on.

Each bucket records the number and hash of the last block applied to it in the same commit as the changes. Access lists hold final values, so
applying one twice does no harm, and a crash between buckets is repaired by going on from each bucket's own number.

If the gap is longer than peers keep access lists for, the sync starts over. The limit is 90,000 blocks, as in go-ethereum. Within it, a list that
no connected peer has is asked of every new peer, and the progress line says which block is missing. Beth never throws away a download for
that reason by itself; the user can.

This relies on EIP-6780: no contract can lose storage without the list saying so. Amsterdam guarantees it.

### 3. Building

The pivot stays where it is once the download is complete. Before anything is built, Beth waits until the consensus client has finalized the pivot or a
block that descends from it, usually about a quarter of an hour. Flat data cannot be rebuilt once deleted, and a finalized block is not reorganised
away. If the pivot leaves the chain first, the sync starts over. While the network does not finalize, Beth says so and goes on
moving the pivot as before, so that access lists do not run out.

Buckets are then built one after another.

- Flat accounts carry no storage root, because moving the pivot makes it stale. The build computes each contract's root from its
  slots and puts it in the account's leaf.
- A trie with many leaves is built in 256 parts by the first two hex digits, so that no more than about 250,000 leaves are in
  memory at once. The parts are then joined. The result must equal the trie that `Trie.insert` makes of the same leaves, for
  any leaves, including parts that are empty or hold a single one. Anyone who creates storage can aim for those.
- Nodes go to the existing `Node` table in the existing format, with the pivot's number as their height.
- Each account's code hash is looked up in the `Code` table. Missing code is fetched again by hash. The state root cannot reveal it,
  since it covers only hashes.
- A bucket's last nodes, its top piece and the note that it is done go to the main store in one commit. Then its database directory is deleted and
  the space is free at once. On start, directories of buckets noted as done are deleted. Peak use is therefore the finished part plus the
  buckets not built yet.
- At the end the 16 parts are joined and the root is compared with the pivot header's state root. If they differ, Beth
  deletes what it wrote, says so, and stops. It does not try again by itself.

The top piece is more than a reference to a node: a bucket that holds a single leaf, or whose leaves share a longer prefix, has a top node that changes when the 16 parts are
joined.

An interrupted build goes on at the first part not committed.

### 4. Following

One commit makes the pivot the head: the headers from 256 below the pivot up to the pivot itself, because `BLOCKHASH` reaches that far, with their
canonical entries; the head pointer; and `highest` and `pruned` set to the pivot's number. No header above the pivot is stored, so that those blocks are still fetched and run. From there the existing download fetches the blocks up to the consensus client's head, and
each is executed and checked as today. A build of some hours leaves hundreds of blocks to run, which needs no new code.
Blocks are not replayed from access lists, because running them checks more.

## Parts

| Part | Where | Does |
| --- | --- | --- |
| Range proofs | `beth-trie` | Verifies that keys and values are exactly what a trie holds between two keys; makes such proofs |
| Partial builds | `beth-trie` | Builds a trie from sorted leaves in parts and joins them |
| Messages | `beth-net` | Encodes, decodes and checks `snap/2` messages; negotiates it beside `eth`; answers requests |
| Sync | new `beth-snap`, `caps: []` | Cursors, pivot moves, access list application, the build. Knows nothing of sockets, files or clocks |
| Staging | service in `beth-db`, layer in `beth-db.disk` | The 16 temporary databases: get, put, remove, ordered scan, commit, drop a bucket. A memory layer serves the unit tests |
| Peers | `beth-net`, `beth-cli` | Reads the DNS node list, decides whom to dial and when, and which sessions to keep |
| Scheduling | `beth-cli` | Gives buckets to sessions, measures disk use, reports progress |

`snap/2` messages follow those of `eth`, so their first number is 16 plus the length of the negotiated `eth` version: 17
messages for `eth/68`, 18 for `eth/69`.

Once Beth announces `snap/2` it must answer requests, so it serves ranges, code and access lists for the states it keeps. That
is also what lets two Beth nodes test each other. Answers stop at 2 MiB, and each walks a bounded number of nodes. A node that is
still syncing answers with empty results.

## What the user sees

```
beth node --genesis hoodi.json --p2p-port 30303 --discovery on --sync snap --max-disk-gb 230
```

- `--sync full` stays the default. `--sync snap` needs an empty data directory or an unfinished snap sync, and is refused
  otherwise. An unfinished one cannot be opened with `--sync full`.
- `--max-disk-gb N` is required with `--sync snap`. Blood cannot ask how much space is free, so Beth adds up its own
  files every minute. Within 5 GB of the limit it finishes its commit, says how far it is, and stops. Started again with a higher limit it goes on.
- Progress every ten seconds: the phase, the share of the key space done, accounts, slots, MB/s, disk use and peers. Hashes are spread
  evenly, so the share of the key space is honest except while a giant contract is being fetched. Its name and share are shown then.
- `eth_syncing` is true until the head is reached. State requests answer with an error that says the node is syncing.
- After the sync, asking for a block before the pivot returns `null`, as for an unknown block, never an internal error. Every place that
  now fails with `Missing(.Block)` or `Missing(.Receipts)` needs this.
- `eth/69` tells peers the oldest block a node has. Beth always says 0 today and must say the first block it can serve.
- The Engine API answers `SYNCING` throughout, and builds no payloads.

## Trust

| Who | What they can do |
| --- | --- |
| Consensus client | Chooses the head and therefore the state. Beth has not run the blocks before the pivot, so it takes that state from the chain the consensus client follows. Every snap-syncing client does this. `SECURITY.md` must say so |
| Peer | Withhold or delay. Every account, slot, code and access list is proven against a header that descends from the head |

Peer input must never crash Beth or cost it memory without bound. In particular: keys out of order, outside the range or repeated;
gaps the proof does not cover; values that are not canonical RLP; proof nodes that lead nowhere; more items than were asked for; answers
over the message limit. A peer that sends any of these is dropped. One that answers with nothing is asked for something else, later.

## Finding and keeping peers

Peers with room are rare and come one at a time, so Beth looks in more places, asks again patiently, and holds on to what it gets.

**Where nodes come from.** `--peer`, discovery as today, and with `--discovery on` also the public DNS node list of the chain (EIP-1459), for Hoodi and mainnet.

- The list's root is signed. Beth carries go-ethereum's public key for it and refuses a root with another signature, or with a lower sequence number than
  one it has seen in this run. Every other entry must hash to the name it was found under, and every node record has its own signature.
- A walk fetches at most 4,096 entries, one at a time, and starts again after 30 minutes. A list that cannot be read is reported once and does not
  stop anything.
- The lookups go to the resolver the system is set to use, which then knows that this machine looks for Ethereum nodes. The help text says so. Blood's library resolves
  addresses only, so Beth needs a small client for TXT records. Resolvers lose some of these lookups: here about one in three. Lost ones are asked again.
- Nodes from the list get no special trust. They pass through the same limits for each address range as discovered ones.

**Asking again.** Today a node that refuses waits twice as long each time, up to an hour. That is right for a node that does not answer and wrong for
one that is only full.

- A node that says "too many peers" (devp2p reason 4) is asked again after 2 minutes, plus up to 30 seconds at random, and the wait does not grow. go-ethereum turns
  away an address that returns within 30 seconds, and its own dialer waits 35.
- Other failures keep the growing wait. Nodes on another chain keep theirs of 12 hours.
- During a snap sync, nodes whose record has a `snap` entry are dialled first.

Two minutes is about seven times as often as the overnight test. Whether that finds peers seven times as fast is a guess until stage 7.

**Holding on.** During a snap sync a session with a `snap/2` peer is kept until the peer ends it, even while there is nothing to ask. A peer that refuses the
current pivot is kept for the next one. Of the 16 outgoing sessions at most 4 go to peers without `snap/2`, which still give headers and, later, blocks.

**What stage 4 has to add.** Node records, discovered nodes and the dialler's list do not carry the `snap` entry yet, and Beth's own record does not announce it. A busy Beth answers a question about state with
nothing when no turn comes within two seconds, so an empty answer from another Beth is not proof that it lacks the state: ask again after a pause. Turns go to whoever wakes first, not in order.

**Going on with few.** One peer is enough to make progress. With none, Beth waits without a time limit and the progress line says so: how many nodes it knows, how many
were full, and when a peer was last connected. Nothing downloaded is dropped while it waits.

**Serving without slowing down.** Each state answer makes up to about 87,000 reads of the store that block import also uses. At most one is computed at a time, for all sessions together,
and it is sent after the next may start. This is the first thing stage 3 builds.

**Being fair.** One request outstanding per peer. Bootnodes introduce nodes, and Beth does not ask them for state unless the user names them with
`--peer`.

This remains the largest risk in the plan. Stage 7 tests it with a small download before anyone starts the full one.

## Stages

Each ends with something that runs, and is worth merging alone.

| | Stage | Done when |
| --- | --- | --- |
| 0 | Count peers on Hoodi | Done on 2 January 2027: 8 nodes that are not bootnodes accepted a session over 8 hours and offered `snap/2`. At least three were required |
| 1 | Range proofs and partial builds | Done on 2 January 2027. Both agree with ordinary tries on random and adversarial leaves; every altered proof is refused |
| 2 | Messages and serving | Done on 2 January 2027. One Beth node serves a range another verifies; then the go-ethereum bootnodes accept our requests and we accept a few of their answers |
| 3 | Finding and keeping peers | On one machine: a signed list is read, damaged ones are refused, and a node that was full at first becomes a peer once it has room |
| 4 | Staging and download, with pivot moves. Also what peers are chosen and kept for during a snap sync, which has no use before | A node copies the state of a busy private chain while that chain moves on |
| 5 | Build and switch to following | That node then follows the head and its states equal the source's |
| 6 | Command line, limits, RPC, documents | The behaviour under "What the user sees" |
| 7 | A small download from Hoodi | The trial below |
| 8 | Hoodi in full | The acceptance run below |

Stages 1 to 6 are built and tested on private chains. The only contact with Hoodi before stage 7 is the handful of requests to bootnodes at the end of stage 2, to
show that the messages are understood. Each stage gets its own work plan, written once the one before it is merged, since it builds on names that do not exist until then.

## Tests

- **Range proofs:** random tries and ranges, empty ranges, ranges past the last key, whole tries without proof. Then every single change to
  a key, value or proof node must be refused, and so must every omitted leaf.
- **Partial builds:** compared with `Trie.insert` over random leaves, and over leaves chosen to leave parts empty, with one leaf, or sharing long prefixes.
- **Access lists:** run a chain with `import_block`, take a flat copy at block N, apply the lists to block M, and compare with the state at M. Random cursors,
  slots set to zero, accounts that vanish, and storage written before code.
- **Crashes:** stop between every two commits of a small sync and go on. Code must never be missing, and a reorg during the stop must be noticed.
- **Live (`live.py snap`):** two or more nodes on a private Amsterdam chain that keeps producing blocks. The syncing node is killed at random moments in each phase. A
  relay cuts and stalls connections, as the existing `pull` check does.
- **Lighthouse:** `lighthouse.py` gets a second pair that joins with `--sync snap`.
- The official fixtures, AddressSanitizer and the existing live checks stay green.

- **Peers:** a list signed in the test, with a wrong signature, an older sequence number, an entry under the wrong name, a loop, and one that is too large. Two nodes where the first
  has no room until the test makes some.

The trial on Hoodi (stage 7) downloads at most 2 GB, for at most 8 hours, without bootnodes, and needs the user's go-ahead on the day. `--max-disk-gb 7` stops it by itself, since Beth stops 5 GB
below the limit. It goes on to stage 8 only if:

1. at least three nodes that are not bootnodes deliver ranges that verify;
2. at least one session lasts an hour;
3. the speed measured, with the waits for peers included, puts the full download within 72 hours.

Otherwise the work stops there and the user decides. The trial also records how long sessions last, how often a node that was full lets us in, and how many pivots each peer could serve.

Acceptance on Hoodi, which downloads tens of gigabytes and needs the user's go-ahead on the day:

1. Reaches the head under Lighthouse, with disk use below the limit throughout.
2. Survives three `kill -9`: while downloading, while building, and while catching up.
3. Follows the head for 24 hours without refusing a block that the network finalized.
4. Balances, slots and code at 1,000 random places match a public RPC server.

## Left to the builder

File layout inside packages, names, the exact staging key format, how range verification rebuilds the edge of a trie, batch sizes other than those
given, and how sessions are handed work, within the rules above.

## Calls made while writing

The user may overrule any of these: waiting for finality before building; `--max-disk-gb` being required; serving `snap/2` to others; not
asking bootnodes for state; 16 buckets; running the last blocks in full; asking a full node again every 2 minutes; the DNS list being part of `--discovery on`; the three
conditions of the trial.

## Open

- How much room the database needs for its own compaction has not been measured. The disk limit counts it, but the projections above do not. Stage 4 measures it.
- The number of slots is known only from below. If the download passes the estimate, the limit stops it safely, and the choice is then a larger disk or the
  smaller trie format.
- Build time has not been measured at this size. Stage 5 should time a contract of 10 million slots before anyone starts stage 8.
- Hoodi's blocks can carry 200 million gas. Whether Beth keeps up with them every 12 seconds on a state this large is unknown until stage 8.
