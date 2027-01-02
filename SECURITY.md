# Security

Beth is experimental. No outside party has audited it ([AUDIT.md](AUDIT.md) is an internal, AI-assisted review of an earlier state), and it is built on a pre-alpha language whose cryptography is unaudited too. **Do not rely on it to protect funds or to validate a live network.**

## Reporting a vulnerability

Please do not open a public issue. Use [Report a vulnerability](https://github.com/rade-nugroho/beth/security/advisories/new) on GitHub, which only the maintainers can read. Include:

- the commit you tested and the command you ran
- the smallest input that shows the problem: a block, transaction, message or request
- what happened, and what the specification says should happen

Test only against nodes you run yourself. Only the newest commit on `main` receives fixes.

## What counts

| Severity | Examples |
| --- | --- |
| Critical | Spending from an account without its signature. Creating ETH from nothing. A valid block refused, or an invalid one accepted. Two runs of the same block giving different results. |
| High | A peer, transaction or unauthenticated request that crashes or hangs the node. Reading the node key or the Engine API secret. Getting past Engine API authentication. |
| Medium | Work or memory far out of proportion to the gas or bytes paid for it. Losing committed data after a crash. |
| Low | Wrong results from read-only RPC methods. |

Known limits listed in the [README](README.md#limits) are not vulnerabilities, but tell us if one is worse than described.

## What Beth trusts

| Party | Trust |
| --- | --- |
| Consensus client | Chooses the head and asks for blocks. It must hold the JWT secret. Every block it sends is still executed and checked. |
| devp2p peers | None for validity, and none for the choice of chain when it comes from the Engine API or `beth sync --head`: headers must hash to the named block and bodies must match their headers. A peer can only withhold or delay. `beth sync` without `--head` takes its peer's word, so use it only between your own nodes. Peers can read blocks and receipts, and also recent state, code and access lists, about 2 MiB an answer. All of it is public data. |
| Discovered nodes | None. Until one proves its address it gets a pong and one ping. It can waste a session or slow a download, but not choose the chain. |
| The node list in DNS | Its signer can choose which nodes Beth hears of first, but not the chain, and the public lists cannot name addresses of a local network. The signer of a list that you name with `--node-list` can also make Beth connect to addresses in your local network. Entries that the signer did not sign are refused. The DNS resolver can withhold the list, and learns that this machine looks for Ethereum nodes, and of which network. |
| JSON-RPC callers | Can read public chain data and submit signed transactions. They cannot use the Engine API without the secret. |
| The machine | Trusted. Anyone who can read the data directory can read the node key and the secret. |

## Running a node

- JSON-RPC and the Engine API listen on `127.0.0.1` only. Do not forward that port to the internet: there is no TLS and no limit per caller, only one for all callers together.
- `--p2p-port` listens on every address, over TCP and, with `--discovery on`, UDP. Discovery makes your IP address and node key public, so it is off by default. On Hoodi and mainnet, for which there is a public node list, it also asks your DNS resolver for that list, unless you add `--node-list off`. Every peer you connect to sees your address either way. The node serves at most 25 peers, three per address, and drops silent ones. The 26th is told that there is no room, or hung up on when several wait to be told. Leave it off unless you need it.
- `jwt.hex` and `nodekey` are created readable only by your user. Keep them that way in backups.
- Beth never asks for or stores account private keys. Sign transactions in your wallet.
