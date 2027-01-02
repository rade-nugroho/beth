"""A DNS server on 127.0.0.1 that holds one signed node list (EIP-1459), made from the specification alone to test Beth's
reader from outside. Not safe for real keys."""
import base64, secrets, socket, threading

import discv4

DOMAIN = "nodes.beth.test"


def new_key():
    return secrets.randbelow(discv4.N - 1) + 1


def packed(secret):
    x, y = discv4.times(secret, discv4.G)
    return bytes([2 + (y & 1)]) + x.to_bytes(32, "big")


def base32(b):
    return base64.b32encode(b).rstrip(b"=").decode()


def base64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def record(secret, tcp, fork):
    """The record of the node with the key `secret` at 127.0.0.1, on the chain with the four bytes `fork`."""
    fields = [1, b"eth", [[fork, 0]], b"id", b"v4", b"ip", bytes([127, 0, 0, 1]), b"secp256k1", packed(secret), b"tcp", tcp]
    return "enr:" + base64url(discv4.rlp([discv4.sign(secret, discv4.rlp(fields))[:64]] + fields))


class Server:
    """Answers questions for the tree of `branches`, each a list of records. A walk that goes level by level asks for them in
    that order, after the root and the branch above them all."""

    def __init__(self, port, branches, signer=None, lossy=False):
        key = new_key()
        self.link = f"enrtree://{base32(packed(key))}@{DOMAIN}"
        self.lossy, self.texts, self.asked, self.lost = lossy, {}, [], []
        top = self.branch([self.branch([self.add(r) for r in b]) for b in branches])
        root = f"enrtree-root:v1 e={top} l={self.branch([])} seq=1"
        self.texts[DOMAIN] = f"{root} sig={base64url(discv4.sign(signer or key, root.encode()))}"
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", port))
        self.socket.settimeout(0.2)
        self.address, self.over = f"127.0.0.1:{port}", threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def add(self, text):
        name = base32(discv4.keccak(text.encode())[:16])
        self.texts[f"{name}.{DOMAIN}".lower()] = text
        return name

    def branch(self, names):
        return self.add("enrtree-branch:" + ",".join(names))

    def serve(self):
        while not self.over.is_set():
            try:
                question, sender = self.socket.recvfrom(65536)
            except socket.timeout:
                continue
            labels, at = [], 12
            while question[at]:
                labels.append(question[at + 1:at + 1 + question[at]].decode())
                at += 1 + question[at]
            name = ".".join(labels).lower()
            self.asked.append(name)
            # By count and not by chance, so that every run loses the same ones.
            if self.lossy and len(self.asked) % 3 == 0:
                self.lost.append(name)
                continue
            text = self.texts.get(name, "").encode()
            data = b"".join(bytes([len(text[i:i + 255])]) + text[i:i + 255] for i in range(0, len(text), 255))
            # The name in the answer points to the one in the question.
            answer = b"\xc0\x0c\0\x10\0\x01\0\0\0\x3c" + len(data).to_bytes(2, "big") + data if text else b""
            head = question[:2] + (b"\x81\x80\0\x01\0\x01\0\0\0\0" if text else b"\x81\x83\0\x01\0\0\0\0\0\0")
            self.socket.sendto(head + question[12:at + 5] + answer, sender)

    def close(self):
        self.over.set()
        self.thread.join()
        self.socket.close()
