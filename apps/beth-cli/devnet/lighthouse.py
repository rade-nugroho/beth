#!/usr/bin/env python3
"""Runs Beth under Lighthouse, on a private chain on 127.0.0.1 that starts in Prague and becomes Osaka, then Amsterdam.

A first pair of clients proposes every block; Beth is killed on the way. A second, empty pair then has to catch up from
the first. Takes about eight minutes. Needs Lighthouse 9 or later, and Foundry's `cast` to send transactions.

usage: lighthouse.py BETH LIGHTHOUSE [--dir DIR] [--ports 19400] [--slot 3]
"""
import argparse, hashlib, json, os, pathlib, shutil, struct, subprocess, tempfile, time, urllib.error, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("beth", type=pathlib.Path)
ap.add_argument("lighthouse", type=pathlib.Path)
ap.add_argument("--dir")
ap.add_argument("--ports", type=int, default=19400)
ap.add_argument("--slot", type=int, default=3, help="seconds")
args = ap.parse_args()
beth, lighthouse = args.beth.resolve(), args.lighthouse.resolve()
root = pathlib.Path(args.dir or tempfile.mkdtemp(prefix="beth-lighthouse-")).resolve()
net = root / "net"
MNEMONIC = "test test test test test test test test test test test junk"
VALIDATORS, OSAKA, AMSTERDAM, EPOCH = 64, 1, 2, 32
GWEI, FAR = 32 * 10**9, 2**64 - 1
FEES, DEPOSITS = "0x" + "00" * 18 + "beef", "0x00000000219ab540356cbb839cbe05303d7705fa"
running = []


def sha(b):
    return hashlib.sha256(b).digest()


# ---- SSZ. A value is (its bytes, whether its length varies, its root).

ZERO = [bytes(32)]
for _ in range(64):
    ZERO.append(sha(ZERO[-1] * 2))


def merkle(leaves, limit):
    leaves, depth = list(leaves), max(limit - 1, 0).bit_length()
    if not leaves:
        return ZERO[depth]
    for level in range(depth):
        if len(leaves) % 2:
            leaves.append(ZERO[level])
        leaves = [sha(leaves[i] + leaves[i + 1]) for i in range(0, len(leaves), 2)]
    return leaves[0]


def chunks(b):
    return [b[i:i + 32].ljust(32, b"\0") for i in range(0, len(b), 32)]


def sized(root, n):
    return sha(root + n.to_bytes(32, "little"))


def uint(v, size=8):
    b = v.to_bytes(size, "little")
    return b, False, b.ljust(32, b"\0")


def fixed(b):
    return b, False, merkle(chunks(b), (len(b) + 31) // 32)


def packed(b, size, limit):
    return b, True, sized(merkle(chunks(b), (limit * size + 31) // 32), len(b) // size)


def items(xs, limit):
    return b"".join(x[0] for x in xs), True, sized(merkle([x[2] for x in xs], limit), len(xs))


def box(*fields):
    at, head, tail = sum(4 if varies else len(b) for b, varies, _ in fields), b"", b""
    for b, varies, _ in fields:
        head += struct.pack("<I", at + len(tail)) if varies else b
        tail += b if varies else b""
    return head + tail, any(f[1] for f in fields), merkle([f[2] for f in fields], len(fields))


# ---- The sum of public keys, for the sync committee.

P = 0x1a0111ea397fe69a4b1ba7b6434bacd764774b84f38512bf6730d2a0f6b0f6241eabfffeb153ffffb9feffffffffaaab


def point(b):
    x = int.from_bytes(bytes([b[0] & 31]) + b[1:], "big")
    y = pow(x**3 + 4, (P + 1) // 4, P)
    return x, y if (y > P // 2) == bool(b[0] & 32) else P - y


def add(a, b):
    if a is None:
        return b
    m = 3 * a[0]**2 * pow(2 * a[1], -1, P) if a == b else (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (m * m - a[0] - b[0]) % P
    return x, (m * (a[0] - x) - a[1]) % P


def total(points):
    s = None
    for p in points:
        s = add(s, p)
    return s


# ---- The two genesis states.

def make_keys():
    """Voting keys from a public mnemonic. Their encryption is slow on purpose, so several processes share the work."""
    (root / "mnemonic").write_text(MNEMONIC)
    (root / "empty").mkdir()
    write_config(root / "empty", 0)
    share = VALIDATORS // 8
    jobs = [subprocess.Popen([lighthouse, "validator-manager", "create", "--testnet-dir", root / "empty", "--datadir", root / f"lh{i}",
                              "--first-index", str(i * share), "--count", str(share), "--mnemonic-path", root / "mnemonic",
                              "--output-path", root / f"keys{i}", "--suggested-fee-recipient", FEES,
                              "--eth1-withdrawal-address", FEES], stdout=subprocess.DEVNULL, stderr=open(root / f"keys{i}.log", "w"))
            for i in range(8)]
    running.extend(jobs)
    if any([j.wait() for j in jobs]):
        raise SystemExit(f"FAIL lighthouse could not make keys: see {root}/keys*.log")
    keys = []
    for i in range(8):
        for v in json.loads((root / f"keys{i}/validators.json").read_text()):
            store = v["voting_keystore"] if isinstance(v["voting_keystore"], str) else json.dumps(v["voting_keystore"])
            key = json.loads(store)["pubkey"].removeprefix("0x")
            place, secret = root / "vc/validators" / f"0x{key}", root / "vc/secrets" / f"0x{key}"
            place.mkdir(parents=True)
            secret.parent.mkdir(exist_ok=True)
            for path, text in ((place / "voting-keystore.json", store), (secret, v["voting_keystore_password"])):
                path.write_text(text)
                path.chmod(0o600)
            keys.append(bytes.fromhex(key))
    return keys


def write_config(where, start):
    versions = {"GENESIS": 0x10, "ALTAIR": 0x10, "BELLATRIX": 0x20, "CAPELLA": 0x30, "DENEB": 0x40, "ELECTRA": 0x50, "FULU": 0x60, "GLOAS": 0x70}
    epochs = {"FULU": OSAKA, "GLOAS": AMSTERDAM}
    config = {
        "PRESET_BASE": "mainnet", "CONFIG_NAME": "beth-devnet", "TERMINAL_TOTAL_DIFFICULTY": 0,
        "MIN_GENESIS_ACTIVE_VALIDATOR_COUNT": VALIDATORS, "MIN_GENESIS_TIME": start, "GENESIS_DELAY": 0,
        "SECONDS_PER_SLOT": args.slot, "SLOT_DURATION_MS": args.slot * 1000, "SECONDS_PER_ETH1_BLOCK": 14, "ETH1_FOLLOW_DISTANCE": 8,
        "MIN_VALIDATOR_WITHDRAWABILITY_DELAY": 256, "SHARD_COMMITTEE_PERIOD": 256, "INACTIVITY_SCORE_BIAS": 4, "INACTIVITY_SCORE_RECOVERY_RATE": 16,
        "EJECTION_BALANCE": 16 * 10**9, "MIN_PER_EPOCH_CHURN_LIMIT": 4, "CHURN_LIMIT_QUOTIENT": 65536,
        "DEPOSIT_CHAIN_ID": 1337, "DEPOSIT_NETWORK_ID": 1337, "DEPOSIT_CONTRACT_ADDRESS": DEPOSITS,
        **{f"{f}_FORK_VERSION": f"0x{v:02x}000038" for f, v in versions.items()},
        **{f"{f}_FORK_EPOCH": epochs.get(f, 0) for f in versions if f != "GENESIS"},
    }
    (where / "config.yaml").write_text("".join(f"{k}: {v}\n" for k, v in config.items()) + "BLOB_SCHEDULE: []\nGAS_LIMIT_SCHEDULE: []\n")
    (where / "deposit_contract_block.txt").write_text("0\n")
    (where / "deploy_block.txt").write_text("0\n")


def execution_genesis(start):
    g = json.loads(pathlib.Path(__file__).with_name("genesis.json").read_text())
    g["config"]["osakaTime"] = start + OSAKA * EPOCH * args.slot
    g["config"]["amsterdamTime"] = start + AMSTERDAM * EPOCH * args.slot
    g["timestamp"] = hex(start)
    (net / "genesis.json").write_text(json.dumps(g))
    for name in ("one", "two"):
        subprocess.run([beth, "init", "--genesis", net / "genesis.json", "--datadir", root / name / "beth"], check=True, stdout=subprocess.DEVNULL)


def consensus_genesis(start, keys, b):
    """An Electra state whose validators are all active and whose chain begins at execution block `b`."""
    data = lambda name: bytes.fromhex(b[name][2:])
    number = lambda name: int(b[name], 16)
    empty = lambda limit: items([], limit)
    zero, block = uint(0, 32), data("hash")
    vote = lambda root, hash: box(root, uint(0), fixed(hash))
    blank = box(zero, fixed(bytes(20)), zero, zero, fixed(bytes(256)), zero, *[uint(0)] * 4, packed(b"", 1, 32), zero, zero,
                empty(2**20), empty(16), uint(0), uint(0))
    body = box(fixed(bytes(96)), vote(zero, bytes(32)), zero, empty(16), empty(1), empty(8), empty(16), empty(16),
               box(fixed(bytes(64)), fixed(bytes(96))), blank, empty(16), empty(4096), box(empty(8192), empty(16), empty(2)))
    payload = box(fixed(data("parentHash")), fixed(data("miner")), fixed(data("stateRoot")), fixed(data("receiptsRoot")),
                  fixed(data("logsBloom")), fixed(data("mixHash")), uint(0), uint(number("gasLimit")), uint(0), uint(start),
                  packed(data("extraData"), 1, 32), uint(number("baseFeePerGas"), 32), fixed(block),
                  fixed(empty(2**20)[2]), fixed(empty(16)[2]), uint(0), uint(0))
    owner = fixed(b"\x01" + bytes(11) + bytes.fromhex(FEES[2:]))
    validators = items([box(fixed(k), owner, uint(GWEI), uint(0, 1), uint(0), uint(0), uint(FAR), uint(FAR)) for k in keys], 2**40)
    x, y = total([total(point(k) for k in keys)] * (512 // VALIDATORS))
    joint = bytearray(x.to_bytes(48, "big"))
    joint[0] |= 0x80 | (0x20 if y > P // 2 else 0)
    seats = [fixed(keys[i % VALIDATORS]) for i in range(512)]
    committee = box((b"".join(s[0] for s in seats), False, merkle([s[2] for s in seats], 512)), fixed(bytes(joint)))
    version, checkpoint, flags = fixed(bytes.fromhex("50000038")), box(uint(0), zero), packed(bytes(VALIDATORS), 1, 2**40)
    state = box(
        uint(start), fixed(validators[2]), uint(0), box(version, version, uint(0)), box(uint(0), uint(0), zero, zero, fixed(body[2])),
        fixed(bytes(32 * 8192)), fixed(bytes(32 * 8192)), empty(2**24), vote(fixed(sized(ZERO[32], 0)), block), empty(2048), uint(0),
        validators, packed(struct.pack("<Q", GWEI) * VALIDATORS, 8, 2**40), fixed(block * 65536), fixed(bytes(8 * 8192)), flags, flags,
        uint(0, 1), checkpoint, checkpoint, checkpoint, packed(bytes(8 * VALIDATORS), 8, 2**40), committee, committee, payload,
        uint(0), uint(0), empty(2**24), uint(FAR), uint(0), uint(0), uint(0), uint(0), uint(0), empty(2**27), empty(2**27), empty(2**18))
    (net / "genesis.ssz").write_bytes(state[0])


# ---- The clients.

def get(url, body=None):
    """The JSON at `url`, or None while it cannot be had."""
    request = urllib.request.Request(url, body and json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return json.load(r)
    except OSError:
        return None


def wait(ready, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if (got := ready()):
            return got
        time.sleep(0.2)
    raise SystemExit(f"FAIL {what}: not within {seconds} s; logs are in {root}")


class Pair:
    """One Beth and the Lighthouse that drives it."""

    def __init__(self, name, place):
        self.dir, self.name = root / name, name
        self.rpc, self.p2p, self.http, self.gossip = (args.ports + 10 * place + i for i in range(4))

    def run(self, what, *command):
        process = subprocess.Popen(command, stdout=open(self.dir / f"{what}.log", "a"), stderr=subprocess.STDOUT)
        running.append(process)
        return process

    def start_beth(self, *more):
        self.beth = self.run("beth", beth, "node", "--genesis", net / "genesis.json", "--datadir", self.dir / "beth",
                             "--http-port", str(self.rpc), "--p2p-port", str(self.p2p), *more)
        wait(lambda: self.block("latest"), 20, f"Beth {self.name} answers")
        self.enode = next(l for l in (self.dir / "beth.log").read_text().splitlines() if l.startswith("enode://"))

    def start_lighthouse(self, *more):
        p, q = str(self.gossip), str(self.gossip + 1)
        self.run("lighthouse", lighthouse, "bn", "--testnet-dir", net, "--datadir", self.dir / "lighthouse",
                 "--execution-endpoint", f"http://127.0.0.1:{self.rpc}", "--execution-jwt", self.dir / "beth/jwt.hex",
                 "--http", "--http-port", str(self.http), "--listen-address", "127.0.0.1", "--port", p, "--discovery-port", p, "--quic-port", q,
                 "--enr-address", "127.0.0.1", "--enr-udp-port", p, "--enr-tcp-port", p, "--enr-quic-port", q, "--disable-enr-auto-update",
                 "--disable-upnp", "--disable-packet-filter", "--target-peers", "4", "--supernode", "--suggested-fee-recipient", FEES, *more)
        wait(lambda: self.beacon("node/syncing"), 60, f"Lighthouse {self.name} answers")

    def block(self, tag):
        reply = get(f"http://127.0.0.1:{self.rpc}", {"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": [tag, False]})
        return reply and reply["result"]

    def height(self):
        return int(self.block("latest")["number"], 16)

    def beacon(self, path):
        reply = get(f"http://127.0.0.1:{self.http}/eth/v1/{path}")
        return reply and reply["data"]

    def slot(self):
        return int(self.beacon("node/syncing")["head_slot"])

    def finalized(self):
        return int(self.beacon("beacon/states/head/finality_checkpoints")["finalized"]["epoch"])


def send(pair, *what):
    out = subprocess.run(["cast", "send", "--rpc-url", f"http://127.0.0.1:{pair.rpc}", "--mnemonic", MNEMONIC, "--json", *what],
                         capture_output=True, text=True, timeout=60)
    receipt = json.loads(out.stdout) if out.returncode == 0 else {}
    receipt = receipt.get("data") or receipt
    if receipt.get("status") != "0x1":
        raise SystemExit(f"FAIL transaction {what}: {out.stdout}{out.stderr}")
    return receipt


def transact(pair, fork):
    someone = "0x000000000000000000000000000000000000dEaD"
    send(pair, someone, "--value", "1ether")
    send(pair, "--create", "0x600a600c600039600a6000f3602a60005260206000f3")
    if fork == "Prague":
        # Lighthouse 9 expects Osaka's cell proofs even before Osaka, and could not publish the block.
        print("ok   Prague: a transfer and a contract are in the chain", flush=True)
        return
    (root / "blob").write_bytes(os.urandom(200_000))
    blobs = send(pair, "--blob", "--path", str(root / "blob"), someone)
    if int(blobs["blobGasUsed"], 16) != 2 * 131072:
        raise SystemExit(f"FAIL blob transaction: {blobs}")
    print(f"ok   {fork}: a transfer, a contract and a transaction with two blobs are in the chain", flush=True)


def check():
    if not shutil.which("cast"):
        raise SystemExit("this needs Foundry's cast")
    net.mkdir(parents=True)
    keys = make_keys()
    start = int(time.time()) + 20
    write_config(net, start)
    execution_genesis(start)
    one, two = Pair("one", 0), Pair("two", 1)
    one.start_beth()
    consensus_genesis(start, keys, one.block("0x0"))
    one.start_lighthouse("--allow-insecure-genesis-sync")
    one.run("validators", lighthouse, "vc", "--testnet-dir", net, "--validators-dir", root / "vc/validators", "--secrets-dir", root / "vc/secrets",
            "--beacon-nodes", f"http://127.0.0.1:{one.http}", "--init-slashing-protection", "--suggested-fee-recipient", FEES)
    epoch = EPOCH * args.slot
    first = wait(lambda: one.slot() if one.height() else 0, start - time.time() + 60, "the first block")
    print(f"ok   Lighthouse and Beth agree on the genesis block and make blocks from slot {first}", flush=True)
    transact(one, "Prague")
    for fork, at in (("Osaka", OSAKA), ("Amsterdam", AMSTERDAM)):
        wait(lambda: one.slot() > at * EPOCH, 2 * epoch, f"the first block of {fork}")
        transact(one, fork)
    before = one.slot()
    missed = [s for s in range(first, before) if not one.beacon(f"beacon/headers/{s}")]
    if missed:
        raise SystemExit(f"FAIL slots without a block: {missed}")
    print(f"ok   no slot from {first} to {before} is without a block", flush=True)

    one.beth.kill()
    one.beth.wait()
    time.sleep(2 * args.slot)
    one.start_beth()
    height = one.height()
    wait(lambda: one.height() > height + 3, 20 * args.slot, "blocks after Beth was killed")
    print("ok   the chain goes on after Beth is killed and started again", flush=True)
    wait(lambda: one.finalized() >= AMSTERDAM, 4 * epoch, "a finalized Amsterdam block")
    final = int(wait(lambda: one.block("finalized"), 20, "Beth's finalized block")["number"], 16)
    print(f"ok   Lighthouse finalized epoch {one.finalized()}, and Beth block {final}", flush=True)

    two.start_beth("--peer", one.enode)
    two.start_lighthouse("--boot-nodes", one.beacon("node/identity")["enr"], "--checkpoint-sync-url", f"http://127.0.0.1:{one.http}")
    goal = one.height()
    wait(lambda: two.height() > goal, 2 * epoch, "the empty pair catches up")
    # Read twice, as a new block may arrive in between.
    wait(lambda: two.block("latest")["hash"] == one.block("latest")["hash"], 4 * args.slot, "both pairs at one head")
    print(f"ok   an empty pair fetched {two.height()} blocks and follows the head", flush=True)


try:
    check()
finally:
    for process in running:
        process.kill()
if not args.dir:
    shutil.rmtree(root)
