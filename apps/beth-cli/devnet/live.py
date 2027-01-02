#!/usr/bin/env python3
"""Runs real nodes on 127.0.0.1 and checks how they behave together. Prints one line per check.

usage: live.py BETH [CHECK...] [--dir DIR] [--ports 19200]     checks: reads guests follow pull discover list full
"""
import argparse, base64, hashlib, hmac, http.client, json, pathlib, random, re, select, shutil, socket, subprocess, tempfile, threading, time, zlib

import discv4, nodelist

ap = argparse.ArgumentParser()
ap.add_argument("beth")
ap.add_argument("checks", nargs="*", default=["reads", "guests", "follow", "pull", "discover", "list", "full"])
ap.add_argument("--dir")
ap.add_argument("--ports", type=int, default=19200)
args = ap.parse_args()
root = pathlib.Path(args.dir or tempfile.mkdtemp(prefix="beth-live-")).resolve()
root.mkdir(parents=True, exist_ok=True)
genesis = pathlib.Path(__file__).with_name("genesis.json")
ZERO = "0x" + "00" * 32
nodes = []


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


class Node:
    """A `beth node` process and a keep-alive connection to it."""

    def __init__(self, name, slot, peers=(), listen=True, more=()):
        self.dir, self.port, self.p2p = root / name, args.ports + 2 * slot, args.ports + 2 * slot + 1 if listen else 0
        self.command = [args.beth, "node", "--genesis", genesis, "--datadir", self.dir, "--http-port", str(self.port),
                        "--p2p-port", str(self.p2p)] + [x for p in peers for x in ("--peer", p)] + list(more)
        self.log = root / f"{name}.log"
        self.start()

    def start(self):
        before = self.log.stat().st_size if self.log.exists() else 0
        self.process = subprocess.Popen(self.command, stdout=open(self.log, "a"), stderr=subprocess.STDOUT)
        nodes.append(self)
        wait(lambda: "json-rpc" in self.log.read_text()[before:], 10, f"{self.dir.name} starts")
        self.enode = next((l for l in self.log.read_text().splitlines() if l.startswith("enode://")), None)
        self.secret = bytes.fromhex((self.dir / "jwt.hex").read_text().strip().removeprefix("0x"))
        self.wire = None
        wait(self.answers, 10, f"{self.dir.name} answers")

    def answers(self):
        try:
            return self.call("eth_chainId")
        except OSError:
            self.wire = None

    def stop(self):
        self.process.kill()
        self.process.wait()
        if self in nodes:
            nodes.remove(self)

    def post(self, body, engine=False, wire=None):
        headers = {"Content-Type": "application/json"}
        if engine:
            signed = b64(b'{"alg":"HS256","typ":"JWT"}') + b"." + b64(json.dumps({"iat": int(time.time())}).encode())
            headers["Authorization"] = "Bearer " + (signed + b"." + b64(hmac.new(self.secret, signed, hashlib.sha256).digest())).decode()
        if wire is None:
            self.wire = wire = self.wire or http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        wire.request("POST", "/", json.dumps(body), headers)
        r = wire.getresponse()
        return r.status, r.read()

    def call(self, method, *params):
        """Asks as the consensus client."""
        status, body = self.post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, True)
        reply = json.loads(body) if status == 200 else {"error": status}
        if "error" in reply:
            raise SystemExit(f"{method}: {reply['error']}")
        return reply["result"]

    def choose(self, head, attributes=None):
        return self.call("engine_forkchoiceUpdatedV3", {"headBlockHash": head, "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}, attributes)

    def head(self):
        return self.call("eth_getBlockByNumber", "latest", False)

    def extend(self, count, step=1):
        """Builds blocks as a consensus client would, and returns their hashes."""
        head, out = self.head(), []
        parent, at = head["hash"], int(head["timestamp"], 16)
        for i in range(count):
            at += step
            payout = [{"index": hex(i), "validatorIndex": "0x1", "address": "0x" + f"{i + 4096:040x}", "amount": "0x1"}]
            job = self.choose(parent, {"timestamp": hex(at), "prevRandao": ZERO, "suggestedFeeRecipient": "0x" + "00" * 19 + "fe",
                                       "withdrawals": payout, "parentBeaconBlockRoot": ZERO})["payloadId"]
            built = self.call("engine_getPayloadV5", job)
            status = self.call("engine_newPayloadV4", built["executionPayload"], [], ZERO, built["executionRequests"])
            assert status["status"] == "VALID", status
            parent = built["executionPayload"]["blockHash"]
            out.append(parent)
        self.choose(parent)
        return out


def wait(ready, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if ready():
            return
        time.sleep(0.05)
    raise SystemExit(f"FAILED: {what} (not within {seconds} s); logs in {root}")


def check(ok, what):
    print(("ok: " if ok else "FAILED: ") + what, flush=True)
    if not ok:
        raise SystemExit(f"logs in {root}")


def percentiles(ms):
    ms = sorted(ms)
    return f"median {ms[len(ms) // 2]:.1f} ms, worst {ms[-1]:.1f} ms of {len(ms)}"


def reads():
    """The Engine API answers while every reader is busy, and callers beyond the limit are told so."""
    n = Node("reads", 0)
    hashes = n.extend(50)
    # ecrecover in a loop until the gas runs out, ten times over: seconds of work in one request.
    burn = {"input": "0x"
            "7fdaf5a779ae972f972197303d7b574746c7ef83eadac0f2791ad23db92e4c8e535f52601b6020527f28ef61340bd939bc2195fe537567"
            "866003e1a15d3c71ff63e1590620aa6362766040527f67cbe9d8997f761aecb703304b3800ccf555c9f3dc64214b297fb1966a3b6d8360"
            "60525b"
            + "5f5f60805f60015afa50" * 40 + "607056"}
    batch = [{"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": [burn, "latest"]} for i in range(10)]
    single = time.time()
    n.post(batch[:1])
    single = time.time() - single

    def timed(count):
        out = []
        for i in range(count):
            start = time.time()
            status = n.choose(hashes[-1 - i % 2])["payloadStatus"]["status"]
            out.append((time.time() - start) * 1000)
            assert status == "VALID"
            time.sleep(0.01)
        return out

    idle = timed(200)
    replies, spare = [], []

    def ask(body, into):
        wire = http.client.HTTPConnection("127.0.0.1", n.port, timeout=120)
        into.append(n.post(body, wire=wire))

    measured = threading.Event()

    def keep_asking():
        while not measured.is_set():
            ask(batch[:3], replies)

    # Twice as many callers as readers, each asking again at once, so no reader rests until the end.
    calls = [threading.Thread(target=keep_asking) for _ in range(8)]
    for t in calls:
        t.start()
    time.sleep(0.3)
    busy = timed(200)
    start = time.time()
    built = n.extend(20)
    pace = (time.time() - start) * 1000 / 20
    done = len(replies)
    measured.set()
    for t in calls:
        t.join()
    # All four readers get seconds of work first, so none of the 64 places frees up while the 100 arrive.
    calls = [threading.Thread(target=ask, args=(batch, replies)) for _ in range(4)]
    for t in calls:
        t.start()
    time.sleep(0.3)
    more = [threading.Thread(target=ask, args=(batch[:1], spare)) for _ in range(100)]
    for t in more:
        t.start()
    for t in calls + more:
        t.join()
    codes = [status for status, _ in spare]
    n.wire = None  # The server closes a connection left idle for a minute, which a slow machine takes to get here.
    print(f"   one eth_call takes {single * 1000:.0f} ms; {done} batches of 3 were answered meanwhile")
    print(f"   forkchoiceUpdated idle: {percentiles(idle)}")
    print(f"   forkchoiceUpdated busy: {percentiles(busy)}; a block built, delivered and chosen in {pace:.1f} ms")
    # Behind a reader it would wait for a batch, three times as long. The bound moves with the machine's speed.
    check(max(busy) < single * 1000, "forkchoiceUpdated never waits as long as one eth_call while they keep every reader busy")
    check(all(s == 200 for s, _ in replies) and (codes.count(200), codes.count(503)) == (60, 40),
          f"callers over the limit get an error ({codes.count(503)} of 100)")
    check(n.head()["hash"] == built[-1], "the head is the last one chosen")
    n.stop()


def guests():
    """Ten peers are served at once, and peers that say nothing or too little are dropped."""
    hub = Node("hub", 0)
    want = hub.extend(300)[-1]
    quiet, slow = [socket.create_connection(("127.0.0.1", hub.p2p)) for _ in range(2)]
    began = time.time()
    ten = [Node(f"guest{i}", 2 + i, [hub.enode], listen=False) for i in range(10)]
    for g in ten:
        assert g.choose(want)["payloadStatus"]["status"] == "SYNCING"
    for g in ten:
        wait(lambda: g.choose(want)["payloadStatus"]["status"] == "VALID", 30, "a guest copies the chain")
    joined = hub.log.read_text().count("joined") - hub.log.read_text().count("peer left")
    check(joined == 10 and all(g.head()["hash"] == want for g in ten), f"ten peers connected at once have the chain after {time.time() - began:.1f} s")
    dropped = {}
    while len(dropped) < 2 and time.time() < began + 30:
        for name, s in (("silent", quiet), ("trickling", slow)):
            s.settimeout(0.25)
            try:
                if name == "trickling":
                    s.send(b"\x01")
                if name not in dropped and s.recv(1) == b"":
                    dropped[name] = time.time() - began
            except socket.timeout:
                pass
            except OSError:
                dropped.setdefault(name, time.time() - began)
    check(len(dropped) == 2 and min(dropped.values()) > 10, "dropped: " + ", ".join(f"{k} peer after {v:.0f} s" for k, v in dropped.items()))
    ten[0].stop()
    more = hub.extend(5)[-1]
    ten[1].choose(more)
    wait(lambda: ten[1].choose(more)["payloadStatus"]["status"] == "VALID", 30, "a session outlives another's end")
    check(True, "the remaining sessions still work")
    for x in ten[1:] + [hub]:
        x.stop()


def follow():
    """An empty node reaches the head its consensus client names, whatever its peers prefer."""
    a, b = Node("right", 0), Node("other", 1)
    chain = a.extend(1500)
    b.extend(400, step=2)
    n = Node("empty", 2, [b.enode, a.enode], listen=False)
    began = time.time()
    check(n.choose(chain[-2])["payloadStatus"]["status"] == "SYNCING", "a head with unknown ancestors is SYNCING")
    half = lambda: n.call("eth_getBlockByHash", chain[700], False)
    wait(half, 40, "half the chain arrives")
    a.stop()
    later = n.call("eth_getBlockByHash", chain[-2], False)
    check(later is None and n.call("eth_syncing"), f"the only peer with the chain leaves halfway; eth_syncing {n.call('eth_syncing')}")
    time.sleep(1)
    a.start()
    # The consensus client moves on to a child of its last choice, as it does every slot.
    wait(lambda: n.choose(chain[-1])["payloadStatus"]["status"] == "VALID", 40, "the chosen head is reached")
    check(n.head()["hash"] == chain[-1], f"the chosen head is reached after {time.time() - began:.1f} s")
    check(n.call("eth_syncing") is False, "eth_syncing is false again")
    for x in (a, b, n):
        x.stop()


def flaky(port, target, limit):
    """Relays to `target`. The first connection is cut after `limit` bytes from there, the second goes silent, later ones work."""
    listener = socket.create_server(("127.0.0.1", port))

    def relay(a, b, allowed, then):
        try:
            while data := a.recv(4096):
                allowed -= len(data)
                if allowed < 0:
                    return then()
                b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            s.close()

    def run():
        for turn in range(100):
            near, far = listener.accept()[0], socket.create_connection(("127.0.0.1", target))
            cut = lambda: [s.shutdown(socket.SHUT_RDWR) for s in (near, far)]
            then = cut if turn == 0 else lambda: None
            threading.Thread(target=relay, args=(near, far, 1 << 60, cut), daemon=True).start()
            threading.Thread(target=relay, args=(far, near, limit if turn < 2 else 1 << 60, then), daemon=True).start()

    threading.Thread(target=run, daemon=True).start()


def pull():
    """`beth sync --head` accepts one chain only, and no `beth sync` gives up when its peer is lost."""
    a = Node("source", 0)
    chain = a.extend(300)

    def sync(name, *more, peer=a.enode):
        r = subprocess.run([args.beth, "sync", "--genesis", genesis, "--datadir", root / name, "--peer", peer, *more],
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    code, text = sync("pulled", "--head", chain[199])
    check(code == 0 and "imported 200 blocks" in text and "word" not in text, "sync --head stops at the block named")
    code, text = sync("pulled", "--head", "0x" + "11" * 32)
    check(code == 1 and "does not have block" in text, "sync --head refuses a block the peer does not have")
    code, text = sync("trusting")
    check(code == 0 and "imported 300 blocks" in text and "word" in text, "sync without --head follows the peer and says so")
    code, text = sync("trusting")
    check(code == 0 and "imported 0 blocks" in text, "sync finds nothing to do when it has the peer's chain")
    # It listens until this program ends, so it stays clear of the nodes of `discover`, which take 24 ports.
    port = args.ports + 24
    flaky(port, a.p2p, 30_000)
    code, text = sync("patient", "--head", chain[-1], peer=a.enode.rsplit(":", 1)[0] + f":{port}")
    check(code == 0 and "imported 300 blocks" in text and text.count("dialling it again") == 2,
          "sync goes on after a peer that hangs up and one that falls silent")
    a.stop()
    code, text = sync("nobody")
    check(code == 1 and "no session" in text and "again" not in text, "sync does not insist on a peer that was never there")
    p = Node("pulled", 1)
    check(p.head()["hash"] == chain[199], "the block named is the head")
    p.stop()


def has_udp(port):
    """Whether something on this machine listens for datagrams at `port`."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


def refuses(node, more, why):
    ran = subprocess.run(node.command + more, capture_output=True, text=True, timeout=30)
    check(ran.returncode != 0 and why in ran.stdout + ran.stderr, f"it refuses to start: {why}")


def discover():
    """Nodes that know one other find the rest, sync from them, shrug off abuse and forget those that vanish."""
    seed = Node("seed", 0)
    check(not has_udp(seed.p2p), "a node that was not told to look for peers opens no UDP port")
    seed.stop()
    refuses(seed, ["--bootnode", seed.enode], "--bootnode needs --discovery on")
    refuses(seed, ["--discovery", "on"], "--discovery on needs a --bootnode or a --node-list on this chain")
    search = ["--discovery", "on", "--bootnode", seed.enode]
    seed.command += search
    seed.start()
    ring = [seed] + [Node(f"node{i}", i, more=search) for i in range(1, 12)]
    began = time.time()
    met = lambda n: set(re.findall(r"connected to \S+ at (\S+)", n.log.read_text()))
    table = lambda n: int((re.findall(r"discovery: (\d+) nodes in the table", n.log.read_text()) or [0])[-1])
    wait(lambda: all(len(met(n)) == 11 for n in ring), 60, "twelve nodes find each other")
    check(True, f"twelve nodes that knew one have sessions with all the others after {time.time() - began:.1f} s")
    want = ring[3].extend(200)[-1]
    ring[7].choose(want)
    wait(lambda: ring[7].choose(want)["payloadStatus"]["status"] == "VALID", 30, "a chain comes from peers that were found")
    check(ring[7].head()["hash"] == want, "one of them copied a chain from peers nobody named")

    s, port = discv4.Speaker(), seed.p2p
    find, enr = s.seal(discv4.FIND, [s.key, s.soon()]), s.seal(discv4.ENR_REQUEST, [s.soon()])
    for p in (find, enr) * 20:
        s.send(port, p)
    check(s.hear(1) == [], "a node that has proven nothing gets no answer to its questions")
    ping = s.ping(port)
    for _ in range(50):
        s.send(port, ping)
    got = s.hear(1)
    check([p[97] for p in got] == [discv4.PONG, discv4.PING] and discv4.unrlp(got[0][98:])[0][1] == ping[:32],
          f"one ping sent 50 times brings one pong and one ping: {sum(map(len, got))} bytes for {50 * len(ping)}")
    flood = [s.ping(port) for _ in range(600)]
    for p in flood:
        s.send(port, p)
    got = s.hear(1.5)
    sent, back = sum(map(len, flood)), sum(map(len, got))
    check(0 < len(got) <= 620 and back < 1.5 * sent, f"600 forged pings bring {len(got)} packets, {back / sent:.2f} times what was sent")
    rng = random.Random(7)
    for i in range(20000):
        base = rng.choice((ping, find, enr))
        junk = rng.randbytes(rng.choice((0, 1, 97, 98, 99, 500, 1280, 1281, 5000))) if i % 2 else bytearray(base)
        if not i % 2:
            junk[rng.randrange(len(junk))] ^= 1 << rng.randrange(8)
            junk = junk[:32] + junk[32:rng.randrange(33, len(junk) + 1)]
            junk = discv4.keccak(bytes(junk[32:])) + junk[32:] if i % 50 == 0 else junk
        s.send(port, bytes(junk))
        if i % 200 == 0:
            time.sleep(0.005)
    s.hear(1)
    # The proof: a ping of theirs, answered. Then questions are answered too.
    s.send(port, s.ping(port))
    # At once, as they wait no longer than a second.
    s.send(port, s.pong(port, s.hear(1, until=discv4.PING)[-1]))
    time.sleep(0.2)
    s.send(port, s.seal(discv4.FIND, [s.key, s.soon()]))
    s.send(port, s.seal(discv4.ENR_REQUEST, [s.soon(), b"extra"]))
    got = s.hear(1)
    told = [n for p in got if p[97] == discv4.NEIGHBORS for n in discv4.unrlp(p[98:])[0][0]]
    record = [discv4.unrlp(p[98:])[0][1] for p in got if p[97] == discv4.ENR_RESPONSE]
    check({int.from_bytes(n[1], "big") for n in told} == {n.p2p for n in ring[1:]}, f"after the flood and 20,000 damaged packets, one that answered is told the {len(told)} others")
    check(len(record) == 1 and b"eth" in record[0], "and gets the node's record")
    check(all(n.process.poll() is None for n in ring) and seed.head(), "all twelve nodes still run")

    for n in ring[8:]:
        n.stop()
    gone = time.time()
    wait(lambda: all(table(n) == 7 for n in ring[:8]), 150, "nodes that vanished leave the table")
    check(True, f"the four that were stopped are out of every table after {time.time() - gone:.0f} s")
    for n in ring[:8]:
        n.stop()


def from_list():
    """A node finds a peer through a signed list in DNS alone, though answers get lost, and a list signed by another is no use."""
    listed = Node("listed", 0)
    want = listed.extend(200)[-1]
    refuses(listed, ["--node-list", "off"], "--node-list needs --discovery on")
    refuses(listed, ["--discovery", "on", "--dns-server", "nowhere"], "--dns-server must be IP:PORT")
    # EIP-2124: every fork of the devnet is active from its genesis on.
    fork = zlib.crc32(bytes.fromhex(listed.call("eth_getBlockByNumber", "0x0", False)["hash"][2:])).to_bytes(4, "big")
    key = int((listed.dir / "nodekey").read_text().strip(), 16)
    other = lambda: nodelist.record(nodelist.new_key(), 9, b"\1\2\3\4")
    # The third question is for the first branch, so the only way to the node starts with a lost answer.
    tree = [[nodelist.record(key, listed.p2p, fork), other()], [other(), other()]]
    search = lambda s: ["--discovery", "on", "--node-list", s.link, "--dns-server", s.address]
    dns = nodelist.Server(args.ports + 9, tree, lossy=True)
    began = time.time()
    n = Node("finder", 1, more=search(dns))
    wait(lambda: f"at 127.0.0.1:{listed.p2p} " in n.log.read_text(), 30, "a session with the listed node")
    check(len(dns.lost) > 0, f"a node that knew nobody has a session with the one in its list after {time.time() - began:.1f} s; {len(dns.lost)} of {len(dns.asked)} questions got no answer")
    n.choose(want)
    wait(lambda: n.choose(want)["payloadStatus"]["status"] == "VALID", 30, "a chain comes from the listed node")
    check(n.head()["hash"] == want, "it copied a chain of 200 blocks from there")
    wait(lambda: "node list: 4 nodes, 1 on this chain\n" in n.log.read_text(), 30, "the walk ends with every entry read")
    check(all(dns.asked.count(name) > 1 for name in dns.lost), f"it read the whole list, asking again for the {len(dns.lost)} lost answers")
    n.stop()
    dns.close()

    dns = nodelist.Server(args.ports + 9, tree, signer=nodelist.new_key())
    n = Node("misled", 2, more=search(dns))
    time.sleep(15)
    log = n.log.read_text()
    check(log.count("is not signed with the list's key") == 1 and dns.asked == [nodelist.DOMAIN], "a root signed by another key is reported once and not followed")
    check("connected to" not in log and n.head(), "that node has no session after 15 s and still answers JSON-RPC")
    n.stop()
    dns.close()
    listed.stop()


def crowd(node, count, over):
    """Keeps `count` connections to `node` open until `over` is set, and says nothing on any of them."""
    held, port = [], node.p2p
    try:
        while not over.is_set():
            # Half a second apart, so that they are not all dropped at once later.
            if len(held) < count:
                held.append(socket.create_connection(("127.0.0.1", port)))
            for s in select.select(held, [], [], 0.5)[0]:
                s.close()
                held[held.index(s)] = socket.create_connection(("127.0.0.1", port))
    except OSError as e:
        try:
            # A node that was killed, as after a failed check, may take a moment to end.
            node.process.wait(0 if over.is_set() else 1)
        except subprocess.TimeoutExpired:
            if not over.is_set():
                print(f"   a guest of the full node failed: {e}", flush=True)
    for s in held:
        s.close()


def full():
    """A node with every seat taken says so, and whoever was told asks again until there is room."""
    hub = Node("crowded", 0)
    hub.stop()
    hub.command += ["--discovery", "on", "--bootnode", hub.enode]
    hub.start()
    over = threading.Event()
    # As many as Beth has seats. More would fill the queue of those to be told, and the node would be hung up on instead.
    guests = threading.Thread(target=crowd, args=(hub, 25, over), daemon=True)
    guests.start()
    time.sleep(25 * 0.5 + 0.5)
    n = Node("late", 1, more=["--discovery", "on", "--bootnode", hub.enode])
    wait(lambda: "1 of them full, 0 dialled or in session" in n.log.read_text(), 30, "a node is told that another is full")
    told = time.time()
    # The full node may still dial this one, since only its seats for guests are taken.
    check("connected to" not in n.log.read_text(), "a node that dials one with 25 guests is told that it is full and gets no session by that")
    over.set()
    guests.join()
    left = time.time()
    # A full node is asked again after 2 to 2.5 minutes, by a thread that looks every half second. Beth drops a guest that
    # says nothing after 15 s at the latest.
    wait(lambda: f"at 127.0.0.1:{hub.p2p} " in n.log.read_text(), 150 + 0.5 + 15, "it asks again and gets a session")
    waited = time.time() - told
    check(True, f"it has its session {time.time() - left:.0f} s after the guests left")
    # It waits at least 120 s from when it is told. The log may be 10 + 0.2 s behind that: 120 - 10.2 = 109.8 s, less some slack.
    check(waited >= 105, f"it did not ask again sooner than it should: {waited:.0f} s after the log said that the other is full")
    for x in (hub, n):
        x.stop()


try:
    for name in args.checks:
        began = time.time()
        {"reads": reads, "guests": guests, "follow": follow, "pull": pull, "discover": discover, "list": from_list, "full": full}[name]()
        print(f"{name}: {time.time() - began:.0f} s", flush=True)
finally:
    for x in list(nodes):
        x.stop()
if not args.dir:
    shutil.rmtree(root)
