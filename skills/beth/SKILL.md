---
name: beth
description: Build, run, query, test and change Beth, an Ethereum execution client written in Blood. Use when a task mentions Beth, its devnet, its JSON-RPC or Engine API, or edits files under pkg/beth-* or apps/beth-cli.
---

# Beth

Beth is a post-merge Ethereum execution client, Paris to Amsterdam. It is experimental and has had no independent audit. **Never point it at real funds, and never put a real private key in a command.** It cannot sync mainnet.

Read `README.md` for the design and limits, `SECURITY.md` before reporting a vulnerability.

## Build

Needs Blood 0.0.30 (`blood --version`) and Clang 16 or newer, or on 64-bit Arm, Clang 18 or Apple Clang 17. If `blood` is missing, ask the user before installing it from <https://github.com/anomalyco/blood>.

```sh
blood build beth.cli.main -o beth
```

## Run a local chain

```sh
./beth node --genesis apps/beth-cli/devnet/genesis.json     # leave running
python3 apps/beth-cli/devnet/drive.py --blocks 1            # in another shell, for every block you want
```

JSON-RPC and the Engine API share `http://127.0.0.1:8545`. Chain id 1337. `beth-data/` holds the chain, the node key and `jwt.hex`.

**Beth makes no blocks by itself.** A consensus client must ask for them, and `drive.py` plays that part here. A transaction stays pending until `drive.py` runs, so send with `--async` and then drive:

```sh
cast send --async --rpc-url http://127.0.0.1:8545 --private-key $DEV_KEY 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 --value 1ether
python3 apps/beth-cli/devnet/drive.py
cast receipt --async --rpc-url http://127.0.0.1:8545 TX_HASH
```

The devnet genesis funds `0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266`, Foundry's first published development account. `DEV_KEY` is the matching key that `anvil` prints; it is public, so use it only here.

To start over, stop the node and delete `beth-data/`. A data directory accepts only the genesis it was made with.

## Second node

```sh
./beth node --genesis apps/beth-cli/devnet/genesis.json --p2p-port 30303     # prints an enode:// address
./beth sync --genesis apps/beth-cli/devnet/genesis.json --datadir other --peer enode://...
```

`sync` copies and checks every block, then exits; `--head HASH` accepts only the chain ending in that block. It dials a lost peer again, and run again after a stop it goes on where it was. A node started with `--peer enode://...` fetches missing blocks itself, up to the head its consensus client names. With `--p2p-port N --discovery on` it also finds peers itself on Hoodi and mainnet; another network needs `--bootnode`, or `--node-list enrtree://KEY@DOMAIN`, too. On Hoodi and mainnet it reads the public node list from DNS: `--node-list off` prevents that, and `--dns-server IP:PORT` names a resolver other than the system's. Discovery is off by default because it makes the node's IP address public and shows the DNS resolver that this machine looks for Ethereum nodes: ask the user before turning it on. One process at a time may open a data directory.

## RPC

- Reads: `eth_blockNumber`, `eth_call`, `eth_estimateGas`, `eth_getBalance`, `eth_getCode`, `eth_getStorageAt`, `eth_getTransactionCount`, `eth_getProof`, `eth_getLogs`, `eth_getBlockByNumber`, `eth_getBlockByHash`, `eth_getBlockReceipts`, `eth_getTransactionByHash`, `eth_getTransactionReceipt`, `eth_feeHistory`, `eth_gasPrice` and a few more: `grep '"eth_' pkg/beth-rpc/eth.blood`.
- Writes: `eth_sendRawTransaction` only. Beth holds no account keys, so there is no `eth_sendTransaction`.
- There are no subscriptions, filters, `debug_` or `trace_` methods.
- Blob transactions need their sidecar in the form the head's fork asks for: cell proofs from Osaka.
- State older than the last 1,024 blocks is dropped, and reading it is an error. `--keep-states 0` keeps everything.
- `engine_` methods need an HS256 JWT made from `jwt.hex`, at most a minute old. `drive.py` shows how.
- `latest` and `pending` are the same block.

## Change the code

| Task | Where |
| --- | --- |
| Opcodes and gas | `pkg/beth-evm/opcodes.blood`, `interpreter.blood` |
| Transaction rules | `pkg/beth-evm/transaction.blood` |
| Amsterdam's gas and block access lists | `pkg/beth-evm/amsterdam.blood`, `access.blood` |
| Block rules, import, building, reorgs | `pkg/beth-evm/block.blood`, `chain.blood` |
| Precompiles | `pkg/beth-evm/precompiles.blood`, `pkg/beth-crypto/` |
| Forks and chain settings | `pkg/beth-primitives/chain.blood` |
| RPC and Engine API | `pkg/beth-rpc/eth.blood`, `engine.blood`, `pool.blood` |
| devp2p | `pkg/beth-net/` |
| Storage, state trie | `pkg/beth-db/`, `pkg/beth-trie/` |

Rules the code relies on:

- Reach the outside only through an effect such as `needs { beth.db.Store }`. Packages declare `caps: []`; do not add a capability to make something compile.
- Bytes from peers, requests, files and contracts are untrusted. Return a typed error. A Blood trap (overflow, out-of-range index, failed `requires`) stops the whole node.
- Consensus results must not depend on clocks, randomness, threads or hash-map order.
- `Invalid` and `BadBlock` are values for rejected input; `fails { beth.db.Error }` means the store itself failed.
- No mocks or stubs. Tests use `beth.db.Store.Memory`.

## Check your work

```sh
blood check && blood test && blood lint
```

After any change to execution, also run the official fixtures (945 MB download, 12 GB unpacked, so ask first):

```sh
tests/execution-spec-tests/fetch.sh
blood build beth.eest.main -o beth-eest
./beth-eest tests/execution-spec-tests/fixtures/state_tests tests/execution-spec-tests/fixtures/blockchain_tests tests/execution-spec-tests/fixtures/blockchain_tests_engine
python3 tests/execution-spec-tests/reorg.py ./beth tests/execution-spec-tests/fixtures/blockchain_tests_engine_reorg
```

Expect `0 failed`. Skipped cases are pre-merge forks. After a change to networking or RPC, run `python3 apps/beth-cli/devnet/live.py ./beth`; after one to the Engine API, also `lighthouse.py` beside it, which needs a Lighthouse binary. For speed, compare before and after with `blood build beth.bench.main -o beth-bench && ./beth-bench`.

Commit with `git commit -s`, on a branch from `main`.
