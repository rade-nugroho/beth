#!/usr/bin/env python3
"""Stands in for a consensus client on a private chain: has Beth build blocks and makes each one the head.

usage: drive.py [--port 8545] [--jwt beth-data/jwt.hex] [--blocks 1] [--every SECONDS]
"""
import argparse, base64, hashlib, hmac, json, time, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8545)
ap.add_argument("--jwt", default="beth-data/jwt.hex")
ap.add_argument("--blocks", type=int, default=1)
ap.add_argument("--every", type=float, default=0)
args = ap.parse_args()
secret = bytes.fromhex(open(args.jwt).read().strip().removeprefix("0x"))


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


def call(method, *params):
    signed = b64(b'{"alg":"HS256","typ":"JWT"}') + b"." + b64(json.dumps({"iat": int(time.time())}).encode())
    token = signed + b"." + b64(hmac.new(secret, signed, hashlib.sha256).digest())
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{args.port}/", body,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + token.decode()})
    reply = json.load(urllib.request.urlopen(req))
    if "error" in reply:
        raise SystemExit(f"{method}: {reply['error']}")
    return reply["result"]


ZERO = "0x" + "00" * 32
for _ in range(args.blocks):
    head = call("eth_getBlockByNumber", "latest", False)
    state = {"headBlockHash": head["hash"], "safeBlockHash": ZERO, "finalizedBlockHash": ZERO}
    attributes = {"timestamp": hex(max(int(time.time()), int(head["timestamp"], 16) + 1)), "prevRandao": ZERO,
                  "suggestedFeeRecipient": "0x" + "00" * 19 + "fe", "withdrawals": [], "parentBeaconBlockRoot": ZERO}
    choose, get, new = "V3", "V5", "V4"
    if "slotNumber" in head:  # Amsterdam
        attributes |= {"slotNumber": hex(int(head["slotNumber"], 16) + 1), "targetGasLimit": head["gasLimit"]}
        choose, get, new = "V4", "V6", "V5"
    payload_id = call("engine_forkchoiceUpdated" + choose, state, attributes)["payloadId"]
    built = call("engine_getPayload" + get, payload_id)
    blobs = ["0x01" + hashlib.sha256(bytes.fromhex(c[2:])).hexdigest()[2:] for c in built["blobsBundle"]["commitments"]]
    status = call("engine_newPayload" + new, built["executionPayload"], blobs, ZERO, built["executionRequests"])
    if status["status"] != "VALID":
        raise SystemExit(f"newPayload: {status}")
    state["headBlockHash"] = built["executionPayload"]["blockHash"]
    call("engine_forkchoiceUpdated" + choose, state)
    print(f"block {int(built['executionPayload']['blockNumber'], 16)} {state['headBlockHash']} "
          f"with {len(built['executionPayload']['transactions'])} transactions")
    time.sleep(args.every)
