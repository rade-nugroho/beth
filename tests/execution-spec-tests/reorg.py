#!/usr/bin/env python3
"""Runs the official `blockchain_tests_engine_reorg` fixtures against real `beth node` processes: branches of
blocks, fork choices between them, and what the node says about head, state, logs and pool afterwards.

usage: reorg.py BETH PATH... [--jobs 4] [--ports 19400]
"""
import argparse, base64, concurrent.futures, hashlib, hmac, http.client, itertools, json, pathlib, queue, shutil, subprocess, sys, tempfile, time

ap = argparse.ArgumentParser()
ap.add_argument("beth")
ap.add_argument("paths", nargs="+")
ap.add_argument("--jobs", type=int, default=4)
ap.add_argument("--ports", type=int, default=19400)
args = ap.parse_args()

ZERO = "0x" + "00" * 32
FORKS = ["Paris", "Shanghai", "Cancun", "Prague", "Osaka", "BPO1", "BPO2", "Amsterdam"]
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")


class Wrong(Exception):
    pass


def genesis(t):
    """The fixture's genesis in geth's format."""
    first, _, rest = t["network"].partition("To")
    second = rest.removesuffix("AtTime15k")
    config = {"chainId": int(t["config"]["chainid"], 16), "terminalTotalDifficulty": 0, "blobSchedule": {}}
    for i, f in enumerate(FORKS[1:], 1):
        if i <= FORKS.index(first):
            config[f.lower() + "Time"] = 0
        elif second and i <= FORKS.index(second):
            config[f.lower() + "Time"] = 15000
    for f, b in t["config"].get("blobSchedule", {}).items():
        config["blobSchedule"][f.lower()] = {k: int(v, 16) for k, v in b.items()}
    h = t["genesisBlockHeader"]
    same = {k: h[k] for k in ("gasLimit", "timestamp", "extraData", "difficulty", "baseFeePerGas", "coinbase", "mixHash", "nonce")}
    extra = {k: h[k] for k in ("blobGasUsed", "excessBlobGas", "slotNumber") if k in h}
    return {"config": config, "alloc": t["pre"], **same, **extra}


class Run:
    def __init__(self, t, port, where):
        self.t, self.port, self.dir = t, port, pathlib.Path(where)
        self.payloads = {k: b["payload"] for k, b in t["blocks"].items()}
        self.hashes = {"genesis": t["genesisBlockHeader"]["hash"], "zero": ZERO, "null": None}
        self.hashes |= {k: p["params"][0]["blockHash"] for k, p in self.payloads.items()}
        self.build = None

    def rpc(self, method, *params):
        """The result, or a negative error code."""
        head = b64(b'{"alg":"HS256"}') + b"." + b64(json.dumps({"iat": int(time.time())}).encode())
        token = head + b"." + b64(hmac.new(self.secret, head, hashlib.sha256).digest())
        self.http.request("POST", "/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                          {"Content-Type": "application/json", "Authorization": "Bearer " + token.decode()})
        reply = json.loads(self.http.getresponse().read())
        return reply["error"]["code"] if "error" in reply else reply["result"]

    def block_hash(self, at):
        block = self.rpc("eth_getBlockByNumber", at, False)
        return block and block["hash"]

    def run(self):
        path = self.dir / "genesis.json"
        path.write_text(json.dumps(genesis(self.t)))
        log = open(self.dir / "log", "w")
        node = subprocess.Popen([args.beth, "node", "--genesis", path, "--datadir", self.dir / "data", "--http-port", str(self.port)], stdout=log, stderr=log)
        try:
            self.http = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
            for _ in range(200):
                try:
                    self.secret = bytes.fromhex((self.dir / "data/jwt.hex").read_text().strip())
                    self.expect("genesis", self.block_hash("0x0"), self.hashes["genesis"])
                    break
                except (OSError, http.client.HTTPException, ValueError):
                    self.http.close()
                    time.sleep(0.02)
            else:
                raise Wrong("the node did not start: " + (self.dir / "log").read_text()[-300:])
            self.steps(self.t["steps"], "")
        finally:
            node.kill()
            node.wait()

    def expect(self, what, got, want):
        if got != want:
            names = {v: k for k, v in self.hashes.items()}
            raise Wrong(f"{what} is {names.get(got, got) if isinstance(got, (str, type(None))) else got}, expected {names.get(want, want) if isinstance(want, (str, type(None))) else want}")

    def steps(self, steps, where):
        for i, s in enumerate(steps):
            at = f"{where}{i}:{s['type']}"
            try:
                outcome = getattr(self, s["type"])(s)
            except Wrong as e:
                raise e if str(e).startswith("step ") else Wrong(f"step {at} {s.get('block') or s.get('head') or ''}: {e}")
            if outcome:
                self.steps(s.get("branches", {}).get(outcome, []), f"{at}/{outcome}/")

    def judge(self, s, status, reply, moved):
        for o in s["expect"]:
            if "errorCode" in o:
                if reply == int(o["errorCode"]):
                    return o["id"]
                continue
            if not isinstance(status, dict) or status["status"] != o["status"]:
                continue
            if o.get("latestValidHash", "any") != "any" and status["latestValidHash"] != self.hashes[o["latestValidHash"]]:
                continue
            if o.get("validationError") == "required" and not status["validationError"]:
                continue
            if o.get("headMoved") is not None and o["headMoved"] != moved:
                continue
            if o.get("payloadId") and (o["payloadId"] == "null") != (reply["payloadId"] is None):
                continue
            return o["id"]
        raise Wrong(f"{json.dumps(reply)[:300]} is none of {[{k: v for k, v in o.items() if k != 'disputed'} for o in s['expect']]}")

    def newPayload(self, s):
        p = self.payloads[s["block"]]
        reply = self.rpc("engine_newPayloadV" + p["newPayloadVersion"], *p["params"])
        return self.judge(s, reply, reply, None)

    def forkchoiceUpdated(self, s):
        state = {k + "BlockHash": self.hashes[s.get(k, "zero")] for k in ("head", "safe", "finalized")}
        reply = self.rpc("engine_forkchoiceUpdatedV" + s["version"], state, s.get("payloadAttributes"))
        if isinstance(reply, dict):
            self.build = reply["payloadId"], s.get("payloadAttributes")
        moved = self.block_hash("latest") == state["headBlockHash"]
        return self.judge(s, reply["payloadStatus"] if isinstance(reply, dict) else None, reply, moved)

    def getPayload(self, s):
        payload_id, attributes = self.build
        reply = self.rpc("engine_getPayloadV" + s["version"], payload_id)
        if not isinstance(reply, dict):
            raise Wrong(f"error {reply}")
        payload = reply.get("executionPayload", reply)
        self.expect("parent", payload["parentHash"], self.hashes[s["parent"]])
        self.expect("timestamp", int(payload["timestamp"], 16), int(attributes["timestamp"], 16))
        have = {self.rpc("web3_sha3", t) for t in payload["transactions"]}
        for ref in s.get("transactionsInclude", []):
            self.expect(f"{ref} in the payload", self.tx(ref)[0] in have, True)
        for ref in s.get("transactionsExclude", []):
            self.expect(f"{ref} in the payload", self.tx(ref)[0] in have, False)
        fork = int(s["version"])
        params = [payload]
        if fork >= 3:
            params += [["0x01" + hashlib.sha256(bytes.fromhex(c[2:])).hexdigest()[2:] for c in reply["blobsBundle"]["commitments"]], attributes["parentBeaconBlockRoot"]]
        if fork >= 4:
            params.append(reply["executionRequests"])
        self.payloads[s["bind"]] = {"params": params, "newPayloadVersion": {5: "4", 6: "5"}.get(fork, str(fork))}
        self.hashes[s["bind"]] = payload["blockHash"]

    def assertHead(self, s):
        for tag in ("latest", "safe", "finalized"):
            if s.get(tag):
                self.expect(tag, self.block_hash(tag), self.hashes[s[tag]])

    def assertCanonical(self, s):
        for n, label in s["blocks"].items():
            self.expect(f"block {int(n, 16)}", self.block_hash(n), self.hashes[label] if label else None)

    def number(self, label):
        return "0x0" if label == "genesis" else self.payloads[label]["params"][0]["blockNumber"]

    def assertState(self, s):
        at = "latest" if s.get("at", "latest") == "latest" else self.number(s["at"])
        for a, want in s["accounts"].items():
            for field, method in (("balance", "eth_getBalance"), ("nonce", "eth_getTransactionCount"), ("code", "eth_getCode")):
                if want.get(field) is not None:
                    self.expect(f"{field} of {a}", self.rpc(method, a, at), want[field])
            for slot, v in (want.get("storage") or {}).items():
                self.expect(f"slot {slot} of {a}", self.rpc("eth_getStorageAt", a, slot, at), "0x%064x" % int(v, 16))

    def tx(self, ref):
        raw = self.payloads[ref["block"]]["params"][0]["transactions"][int(ref["index"])]
        return self.rpc("web3_sha3", raw), raw

    def assertReceipt(self, s):
        r = self.rpc("eth_getTransactionReceipt", self.tx(s["tx"])[0])
        self.expect("receipt's block", r and r["blockHash"], self.hashes[s["block"]] if s.get("block") else None)
        if r and s.get("status") is not None:
            self.expect("receipt status", int(r["status"], 16), int(s["status"], 16))

    def assertLogs(self, s):
        logs = self.rpc("eth_getLogs", {"address": s["address"], "fromBlock": s.get("fromBlock", "earliest"), "toBlock": s.get("toBlock", "latest")})
        self.expect("blocks of the logs", [l["blockHash"] for l in logs], [self.hashes[b] for b in s["blocks"]])

    def sendRawTransaction(self, s):
        h, raw = self.tx(s["tx"])
        got = "accepted" if self.rpc("eth_sendRawTransaction", raw) == h else "rejected"
        self.expect("the transaction accepted", got in s["expect"], True)

    def assertTxStatus(self, s):
        h, _ = self.tx(s["tx"])
        t = self.rpc("eth_getTransactionByHash", h)
        got = "dropped" if t is None else "pending" if t["blockHash"] is None else "included"
        self.expect(f"the transaction, {got}, one of {s['expect']}", got in s["expect"], True)


ports = queue.Queue()
for i in range(args.jobs):
    ports.put(args.ports + i)


def one(name, t):
    port, where = ports.get(), tempfile.mkdtemp(prefix="beth-reorg-")
    try:
        Run(t, port, where).run()
    except Wrong as e:
        return f"FAIL {name}: {e}"
    finally:
        shutil.rmtree(where, ignore_errors=True)
        ports.put(port)


files = [f for p in map(pathlib.Path, args.paths) for f in (sorted(p.rglob("*.json")) if p.is_dir() else [p])]
tests = itertools.chain.from_iterable(json.loads(f.read_text()).items() for f in files)
with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
    results = [f.result() for f in [pool.submit(one, *t) for t in tests]]
for r in filter(None, results):
    print(r)
print(f"{len(files)} files: {results.count(None)} passed, {len(results) - results.count(None)} failed")
sys.exit(any(results))
