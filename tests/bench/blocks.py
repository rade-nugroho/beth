#!/usr/bin/env python3
"""Times whole blocks of transfers on Beth and on anvil, which must all be fresh and use chain id 1337.

usage: blocks.py NODE_URL JWT_FILE ANVIL_URL [ROUNDS [OTHER_URL OTHER_JWT]]
anvil signs the transactions, so both get the same bytes. Beth builds the block (getPayload), executes and
checks it (newPayload), and makes it the head, which writes it to disk (forkchoiceUpdated). anvil mines it
once, in memory. OTHER is a second Beth that gets the blocks but never the transactions beforehand.
"""
import base64, hashlib, hmac, json, sys, time, urllib.request

beth, jwt, anvil = sys.argv[1:4]
other = sys.argv[5:7]
rounds = int(sys.argv[4]) if len(sys.argv) > 4 else 5
secrets = {url: bytes.fromhex(open(f).read().strip()) for url, f in [(beth, jwt)] + ([other] if other else [])}
COUNT = 2000
FROM = "0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266"
ZERO = "0x" + "00" * 32
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")


def post(url, body, auth=False):
    headers = {"Content-Type": "application/json"}
    if auth:
        signed = b64(b'{"alg":"HS256","typ":"JWT"}') + b"." + b64(json.dumps({"iat": int(time.time())}).encode())
        headers["Authorization"] = "Bearer " + (signed + b"." + b64(hmac.new(secrets[url], signed, hashlib.sha256).digest())).decode()
    start = time.time()
    reply = json.loads(urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers)).read())
    took = time.time() - start
    for r in reply if isinstance(reply, list) else [reply]:
        if "error" in r:
            raise SystemExit(f"{url}: {r['error']}")
    return reply, took


def call(url, method, *params, auth=False):
    reply, took = post(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, auth)
    return reply["result"], took


def batch(url, method, params):
    out = []
    for i in range(0, len(params), 500):
        out += post(url, [{"jsonrpc": "2.0", "id": j, "method": method, "params": [p]} for j, p in enumerate(params[i:i + 500])])[0]
    return [r["result"] for r in out]


call(anvil, "evm_setAutomine", False)
times = {"build": [], "import": [], "head": [], "anvil": [], "unseen": []}
for n in range(rounds):
    txs = [{"from": FROM, "to": "0x%040x" % (0x100000 + n * COUNT + i), "value": "0x1", "gas": "0x5208", "nonce": hex(n * COUNT + i),
            "maxFeePerGas": "0x2540be400", "maxPriorityFeePerGas": "0x1", "type": "0x2", "chainId": "0x539"} for i in range(COUNT)]
    raw = batch(anvil, "eth_signTransaction", txs)
    for url in (beth, anvil):
        batch(url, "eth_sendRawTransaction", raw)
    head, _ = call(beth, "eth_getBlockByNumber", "latest", False)
    state = {"headBlockHash": head["hash"], "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}
    attributes = {"timestamp": hex(max(int(time.time()), int(head["timestamp"], 16) + 1)), "prevRandao": ZERO,
                  "suggestedFeeRecipient": "0x" + "00" * 19 + "fe", "withdrawals": [], "parentBeaconBlockRoot": ZERO}
    choice, _ = call(beth, "engine_forkchoiceUpdatedV3", state, attributes, auth=True)
    built, t_build = call(beth, "engine_getPayloadV5", choice["payloadId"], auth=True)
    payload = built["executionPayload"]
    status, t_import = call(beth, "engine_newPayloadV4", payload, [], ZERO, built["executionRequests"], auth=True)
    assert status["status"] == "VALID" and len(payload["transactions"]) == COUNT, status
    state["headBlockHash"] = payload["blockHash"]
    _, t_head = call(beth, "engine_forkchoiceUpdatedV3", state, auth=True)
    if other:
        status, t = call(other[0], "engine_newPayloadV4", payload, [], ZERO, built["executionRequests"], auth=True)
        assert status["status"] == "VALID", status
        call(other[0], "engine_forkchoiceUpdatedV3", state, auth=True)
        times["unseen"].append(t)
    _, t_anvil = call(anvil, "evm_mine")
    mined, _ = call(anvil, "eth_getBlockByNumber", "latest", False)
    assert len(mined["transactions"]) == COUNT, len(mined["transactions"])
    for k, t in (("build", t_build), ("import", t_import), ("head", t_head), ("anvil", t_anvil)):
        times[k].append(t)
print(f"{COUNT} transfers a block, median of {rounds}")
for k, name in (("build", "Beth builds"), ("import", "Beth checks"), ("head", "Beth stores"), ("unseen", "Beth checks, unseen"), ("anvil", "anvil mines")):
    if not times[k]:
        continue
    t = sorted(times[k])[rounds // 2]
    print(f"{name:22} {t * 1000:7.1f} ms  {COUNT / t:8.0f} tx/s  {COUNT * 21000 / t / 1e6:6.0f} Mgas/s")
