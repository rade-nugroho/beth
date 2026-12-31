#!/usr/bin/env python3
"""Times the same bytecode through eth_call on several JSON-RPC nodes.

usage: compare.py NAME=URL [NAME=URL ...]
Each loop burns 45M gas and must end by running out of gas, so every node does the same work.
"""
import json, sys, time, urllib.request

GAS = 45_000_000
SETUP = ("7fdaf5a779ae972f972197303d7b574746c7ef83eadac0f2791ad23db92e4c8e535f52601b602052"
         "7f28ef61340bd939bc2195fe537567866003e1a15d3c71ff63e1590620aa636276604052"
         "7f67cbe9d8997f761aecb703304b3800ccf555c9f3dc64214b297fb1966a3b6d83606052")
# Loop bodies, each leaving the stack as it found it.
LOOPS = {
    "ADD, MUL": "600360050260070150",
    "DIV, MULMOD": "6005600760030960030450",
    "DUP, SWAP, POP": "5f5f5f82919050505050",
    "MSTORE, MLOAD": "600160805260805150",
    "KECCAK256, 32 bytes": "60205f2050",
    "SLOAD, warm": "5f5450",
    "CALL, empty account": "5f5f5f5f5f60995af150",
    "ecrecover": "5f5f60805f60015afa50",
}


def call(url, body):
    # Memory starts as an ecrecover input: the signature of EIP-155's worked example.
    setup = SETUP
    code = "0x" + setup + "5b" + body * 40 + f"60{len(setup) // 2:02x}56"
    req = {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"data": code, "gas": hex(GAS)}, "latest"]}
    data = json.dumps(req).encode()
    start = time.time()
    reply = json.load(urllib.request.urlopen(urllib.request.Request(url, data, {"Content-Type": "application/json"})))
    took = time.time() - start
    if "OutOfGas" not in json.dumps(reply).replace(" ", "").replace("outofgas", "OutOfGas").replace("outOfGas", "OutOfGas"):
        raise SystemExit(f"{url}: expected out of gas, got {reply}")
    return took


nodes = [a.split("=", 1) for a in sys.argv[1:]]
print(f"{'Mgas/s':22}" + "".join(f"{n:>12}" for n, _ in nodes))
for name, body in LOOPS.items():
    # Nodes take turns, so other load on the machine falls on all of them; the best run counts.
    best = [float("inf")] * len(nodes)
    for _ in range(25):
        for i, (_, url) in enumerate(nodes):
            best[i] = min(best[i], call(url, body))
    row = [GAS / 1e6 / b for b in best]
    print(f"{name:22}" + "".join(f"{r:12.0f}" for r in row))
