<p align="center"><img src="assets/beth-logo-red.svg" alt="Beth" height="96"></p>

# Beth

Beth (Blood + eth) is a modular, high-performance Ethereum execution client written in Blood. Built with zero-GC memory safety and algebraic typed effects.

Beth runs post-merge Ethereum, from Paris to Amsterdam and the blob-parameter forks between. It executes and builds blocks, is driven by a consensus client through the Engine API, answers `eth_` JSON-RPC, exchanges blocks with peers over devp2p, and serves them state. All of it is Blood, including the elliptic curves, pairings and KZG proofs. There is no C code; the program makes one libc call, `getpeername`, through Blood's standard library.

> **Do not put real funds behind Beth.** Blood is pre-alpha, and neither Beth's cryptography nor Blood's own has been audited.

## Conformance

Results on the official [execution-spec-tests](https://github.com/ethereum/execution-specs/releases/tag/tests%40v21.0.3) `v21.0.3`:

| Fixtures | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| `state_tests` | 65,045 | 0 | 18,514 |
| `blockchain_tests` | 83,611 | 0 | 21,290 |
| `blockchain_tests_engine` | 83,694 | 0 | 0 |
| `blockchain_tests_engine_reorg` | 416 | 0 | 0 |

Amsterdam accounts for 69,784 of these. Every skipped case is for a fork before the merge. The engine fixtures go through the JSON-RPC handler as request bodies, and the reorg fixtures through running nodes. The older `v5.4.0` release passes too: 186,344 cases, none failed.

## Build and run

You need [Blood](https://github.com/anomalyco/blood) 0.0.30 and Clang 16 or newer, or on 64-bit Arm, Clang 18 or Apple Clang 17.

```sh
blood build beth.cli.main -o beth
./beth node --genesis apps/beth-cli/devnet/genesis.json --p2p-port 30303
```

That serves JSON-RPC and the Engine API on `127.0.0.1:8545`, and creates `beth-data/` with the chain, a node key and the Engine API secret (`jwt.hex`). A real consensus client needs that secret. For a private chain, a small script can stand in for one:

```sh
python3 apps/beth-cli/devnet/drive.py --blocks 5
```

The devnet genesis funds Foundry's first development account, so `cast send --async` works against it; run `drive.py` again to include the transaction.

A second node can copy the chain, checking every block as it goes. Use the `enode://` address the first one printed, and add `--head HASH` to accept only the chain that ends in a block you trust:

```sh
./beth sync --genesis apps/beth-cli/devnet/genesis.json --datadir other --peer enode://...
```

It says how far it is every ten seconds, and dials the peer again when it is lost. What is already copied is kept, so a sync that was stopped goes on where it was.

A running node also fetches missing blocks itself. Start it with `--peer enode://...`, repeated for more peers, and it follows the head its consensus client names.

With `--p2p-port` and `--discovery on`, a node on Hoodi or mainnet looks for peers by itself: it asks other nodes, and reads the public node list of its network from DNS. This is off by default because it shows your IP address to other nodes, and because your DNS resolver learns that this machine looks for Ethereum nodes, and of which network. `--node-list off` leaves the list alone.

On another network, also name a node to start from with `--bootnode`, where the first node names itself, or a list with `--node-list enrtree://KEY@DOMAIN`. The resolver is the first one in `/etc/resolv.conf` that Beth can read, or the one that `--dns-server IP:PORT` names.

## Layout

| Package | What it does |
| --- | --- |
| [`beth-primitives`](pkg/beth-primitives) | Addresses, hashes, transactions, headers, fork schedules |
| [`beth-rlp`](pkg/beth-rlp) | Strict RLP and the wire form of transactions, blocks and receipts |
| [`beth-crypto`](pkg/beth-crypto) | secp256k1, P-256, BN254, BLS12-381, KZG blob and cell proofs, modexp, RIPEMD-160, BLAKE2f |
| [`beth-db`](pkg/beth-db) | The `Store` effect and its in-memory layer; [`disk`](pkg/beth-db/disk) is the persistent one |
| [`beth-trie`](pkg/beth-trie) | Merkle Patricia trie with lazy loading, parallel hashing, proofs of keys and of ranges |
| [`beth-evm`](pkg/beth-evm) | Journaled state, interpreter, precompiles, block rules and access lists, import, building, state pruning |
| [`beth-rpc`](pkg/beth-rpc) | Genesis files, transaction pool with blobs, `eth_` methods, Engine API |
| [`beth-net`](pkg/beth-net) | RLPx, `eth/68` and `eth/69`, serving state over `snap/2`, node discovery, node lists in DNS, block serving, sync and fetching by hash |
| [`beth-cli`](apps/beth-cli) | The `beth` program: HTTP, sockets, files, JWT |
| [`execution-spec-tests`](tests/execution-spec-tests) | Runners for the official fixtures, and the official KZG vectors |
| [`bench`](tests/bench) | Interpreter loops and whole blocks, in-process and against other nodes |

## How effects shape it

Anything outside a computation appears in a function's type. The EVM reads state through one service:

```blood
pub fn Machine.apply(mut m: Machine, env: BlockEnv, tx: Transaction, from: Address, gas_available: u64)
    -> Result<Applied, Invalid> needs { beth.db.Store } fails { beth.db.Error }
```

- `needs { beth.db.Store }` is all that transaction execution can reach. Tests provide `Store.Memory`, the node provides `beth.db.disk.Disk`, and the code between does not change. Networking works the same way over `beth.net.Wire`.
- An invalid transaction is a value and an unreadable database is a failure, so the two cannot be confused.
- Every package but `beth-db.disk`, `beth-cli` and the two under `tests/` declares `caps: []`. The compiler refuses them files, sockets, clocks and randomness.

There is no garbage collector. Accounts, slots and trie nodes sit in flat vectors and refer to each other by index, and calls use an explicit stack of frames, so 1,024 nested calls do not grow the native stack. Tables keyed by addresses or slots use keyed SipHash, because attackers choose those keys.

The unit tests pass under AddressSanitizer, UBSan and Blood's guard pages, a live two-node chain runs clean under AddressSanitizer, and `leaks` finds nothing after 30 full blocks.

## Tests

```sh
blood test --timeout=120                         # unit tests, also with --asan, --guard or --ubsan
python3 apps/beth-cli/devnet/live.py ./beth      # several nodes on this machine, about six minutes
python3 apps/beth-cli/devnet/lighthouse.py ./beth lighthouse   # under Lighthouse, about eight minutes
tests/execution-spec-tests/fetch.sh              # official fixtures: 945 MB, 12 GB unpacked
blood build beth.eest.main -o beth-eest
./beth-eest tests/execution-spec-tests/fixtures/state_tests
python3 tests/execution-spec-tests/reorg.py ./beth tests/execution-spec-tests/fixtures/blockchain_tests_engine_reorg
```

Both runners take any mix of files and directories.

## Speed

Compared with [revm](https://github.com/bluealloy/revm), the Rust EVM inside reth, as Foundry's `anvil` 1.8.4 runs it, on an Apple M5.

**Interpreter.** The same bytecode sent to both through `eth_call`, in Mgas/s. Beth is ahead on seven loops and behind on `KECCAK256`:

| Loop | Beth | revm in anvil | Difference |
| --- | --- | --- | --- |
| `CALL` to an empty account | 1,758 | 944 | +86% |
| `SLOAD`, warm | 11,407 | 7,145 | +60% |
| `DUP`, `SWAP`, `POP` | 2,095 | 1,315 | +59% |
| `DIV`, `MULMOD` | 1,837 | 1,216 | +51% |
| `ecrecover` precompile | 299 | 214 | +40% |
| `MSTORE`, `MLOAD` | 1,849 | 1,367 | +35% |
| `ADD`, `MUL` | 2,132 | 1,678 | +27% |
| `KECCAK256` of 32 bytes | 319 | 336 | -5% |

Each figure is the median of three rounds, and each round keeps the best of 25 alternating runs. The numbers include whatever `anvil` adds around revm.

**Whole blocks.** 2,000 transfers a block, median of three rounds of nine blocks:

| Step | Time |
| --- | --- |
| Beth builds the block | 4.1 ms |
| Beth executes and checks a block, with its transactions already in the pool | 6.7 ms |
| Beth executes and checks a block it knows nothing about | 11.3 ms |
| Beth makes the block its head and writes it to disk | 7.1 ms |
| anvil mines the block | 9.0 ms |

These steps are not equal work. anvil recovers senders when transactions arrive and keeps state in memory. Beth reuses the senders its pool has recovered, recovers the others, and syncs the disk once a block. After those blocks Beth used 82 MiB of memory and anvil 212 MiB. Contract-heavy blocks and large states have not been compared with another client.

To repeat both, start a fresh Beth and `anvil --hardfork osaka --gas-limit 60000000 --chain-id 1337 --port 8546`:

```sh
python3 tests/bench/compare.py beth=http://127.0.0.1:8545/ revm=http://127.0.0.1:8546/
python3 tests/bench/blocks.py http://127.0.0.1:8545/ beth-data/jwt.hex http://127.0.0.1:8546/
```

## Limits

- **No mainnet sync.** Blocks before the merge are not supported, and Beth follows a chain only from a post-merge genesis, with peers you name or that it finds. Snap sync is being built, by [this design](docs/superpowers/specs/2027-01-01-snap-sync-design.md): Beth already serves state over `snap/2` and can check what others send, but does not download a state yet.
- **Discovery is version 4, over IPv4.** There is no discv5 or NAT traversal: behind a router, forward the port and pass `--external-ip`. Most nodes are full: in a 30-minute run on Hoodi, Beth knew 329 nodes of the chain at the end, nearly all from the public node list, and 246 of them had last answered that they had no room. Sessions opened with six clients, two of them bootnodes, and three lasted until the end, the longest 18 minutes. It downloads only from peers it dialled itself.
- **Run with one consensus client, on private chains only.** Under Lighthouse 9.0.0, Beth builds and follows a chain from Prague through Osaka to Amsterdam, with blobs from Osaka on and with finality, and an empty node catches up from its peer. No other consensus client has been tried.
- **On a public network, only old blocks.** `beth sync --head` has copied and checked Hoodi's first 100,000 blocks, from Cancun into Prague, out of more than four million. Beth has not followed a public network at its head.
- **`beth sync` without `--head` trusts its peer to pick the chain.** It ends at the newest block the peer had when they connected, and checks that every block is valid, not that it is the canonical one. With `--head HASH`, or under `beth node --peer`, a peer can only withhold blocks.
- **Old states go, blocks stay.** The states of the last 1,024 blocks are kept, or as many as `--keep-states` says; 0 keeps all of them. Blocks and receipts are never deleted, nor is state that only a reorged-out block wrote.
- **Blobs are kept in memory only.** The pool holds up to 128 MiB of blobs waiting for a block and 64 MiB from recent blocks, and a restart loses them. Transactions arrive by `eth_sendRawTransaction` alone, since Beth does not gossip them.
- **Bounded concurrency.** Beth answers four public requests at once, queues 60 more and refuses the rest with HTTP 503. It serves 25 peers, three per address, tells the next one that there is no room, and opens up to 16 sessions itself. A node that is full is asked again every 2 to 2.5 minutes.
- **One state answer at a time.** Beth computes one answer about state at a time, for all peers together, and tells a peer that cannot get a turn within two seconds that there is nothing. Nothing limits what else peers ask for, so do not open the p2p port to strangers on a node that matters.
- **Constant-time signing stops at software.** The node's devp2p key is used without secret-dependent branches or memory accesses, but Blood cannot set the CPU's data-independent timing mode, and RLPx's AES uses table lookups. Beth holds no account keys.

## Coding agents

[`skills/beth/SKILL.md`](skills/beth/SKILL.md) teaches a coding agent to build, run, query and change Beth. Agents that read a repository's skills can use it as it is. For Claude Code, copy it into your skills folder:

```sh
mkdir -p ~/.claude/skills && cp -R skills/beth ~/.claude/skills/
```

## Contributing

Beth is public and open to contributions: code, tests, bug reports and reviews. The [limits](#limits) above are good places to start.

- For a bug, [open an issue](https://github.com/rade-nugroho/beth/issues) with the smallest input that shows it. For a security problem, follow [SECURITY.md](SECURITY.md) instead.
- Branch from `main`, keep one change per pull request, and sign off every commit with `git commit -s`.
- Before you open it, run `blood check`, `blood lint`, `blood test --timeout=120` and the build, as CI does. If you touched execution, run the official fixtures too.
- A bug fix comes with a test that fails without it. No mocks or stubs.

## Security

Report vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes.

Nobody independent has audited Beth. [AUDIT.md](AUDIT.md) and, for node discovery, [AUDIT-3.md](AUDIT-3.md) are internal, AI-assisted reviews of earlier states, and say what they do not cover.

## License

[MIT](LICENSE)
