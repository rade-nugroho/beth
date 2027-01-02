"""A discovery v4 speaker made from the specification alone, to test Beth's from outside. Slow and not safe
for real keys."""
import secrets, socket, time

P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)
PING, PONG, FIND, NEIGHBORS, ENR_REQUEST, ENR_RESPONSE = range(1, 7)


def keccak(data):
    rate, mask = 136, 2**64 - 1
    data = bytearray(data + b"\x01" + b"\0" * (-(len(data) + 1) % rate))
    data[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    turn = lambda x, n: (x << n % 64 | x >> (64 - n % 64)) & mask if n % 64 else x
    for at in range(0, len(data), rate):
        for i in range(rate // 8):
            a[i % 5][i // 5] ^= int.from_bytes(data[at + 8 * i:at + 8 * i + 8], "little")
        lfsr = 1
        for _ in range(24):
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[x - 1] ^ turn(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            x, y, lane = 1, 0, a[1][0]
            for t in range(24):
                x, y = y, (2 * x + 3 * y) % 5
                lane, a[x][y] = a[x][y], turn(lane, (t + 1) * (t + 2) // 2)
            for y in range(5):
                row = [a[x][y] for x in range(5)]
                for x in range(5):
                    a[x][y] = row[x] ^ (~row[(x + 1) % 5] & mask & row[(x + 2) % 5])
            for j in range(7):
                if lfsr & 1:
                    a[0][0] ^= 1 << (2**j - 1)
                lfsr = lfsr << 1 ^ (0x171 if lfsr & 0x80 else 0)
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def add(p, q):
    if p is None or q is None:
        return p or q
    if p[0] == q[0]:
        if (p[1] + q[1]) % P == 0:
            return None
        m = 3 * p[0] * p[0] * pow(2 * p[1], -1, P)
    else:
        m = (q[1] - p[1]) * pow(q[0] - p[0], -1, P)
    x = (m * m - p[0] - q[0]) % P
    return x, (m * (p[0] - x) - p[1]) % P


def times(k, p):
    out = None
    while k:
        if k & 1:
            out = add(out, p)
        p, k = add(p, p), k >> 1
    return out


def rlp(x):
    if isinstance(x, int):
        x = x.to_bytes((x.bit_length() + 7) // 8, "big")
    body, base = (b"".join(map(rlp, x)), 0xC0) if isinstance(x, (list, tuple)) else (x, 0x80)
    if base == 0x80 and len(body) == 1 and body[0] < 0x80:
        return body
    if len(body) < 56:
        return bytes([base + len(body)]) + body
    size = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([base + 55 + len(size)]) + size + body


def unrlp(b):
    """The first item of `b` and what follows it."""
    k = b[0]
    if k < 0x80:
        return b[:1], b[1:]
    base = 0xC0 if k >= 0xC0 else 0x80
    n, at = k - base, 1
    if n > 55:
        at, n = 1 + n - 55, int.from_bytes(b[1:1 + n - 55], "big")
    body, rest = b[at:at + n], b[at + n:]
    if base == 0x80:
        return body, rest
    out = []
    while body:
        item, body = unrlp(body)
        out.append(item)
    return out, rest


def sign(secret, data):
    """The signature over the hash of `data`, in 65 bytes."""
    z = int.from_bytes(keccak(data), "big")
    k = secrets.randbelow(N - 1) + 1
    r = times(k, G)
    s = pow(k, -1, N) * (z + r[0] * secret) % N
    odd = r[1] & 1
    if s > N // 2:
        s, odd = N - s, odd ^ 1
    return r[0].to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([odd])


class Speaker:
    """One node identity on a UDP socket of its own."""

    def __init__(self):
        self.secret = secrets.randbelow(N - 1) + 1
        x, y = times(self.secret, G)
        self.key = x.to_bytes(32, "big") + y.to_bytes(32, "big")
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]

    def seal(self, kind, fields):
        signed = bytes([kind]) + rlp(fields)
        rest = sign(self.secret, signed) + signed
        return keccak(rest) + rest

    def soon(self):
        return int(time.time()) + 20

    def ping(self, port):
        home = bytes([127, 0, 0, 1])
        return self.seal(PING, [4, [home, self.port, 0], [home, port, 0], self.soon(), secrets.randbelow(2**32) + 1])

    def pong(self, port, ping):
        return self.seal(PONG, [[bytes([127, 0, 0, 1]), port, 0], ping[:32], self.soon()])

    def send(self, port, packet):
        self.socket.sendto(packet, ("127.0.0.1", port))

    def hear(self, seconds, until=None):
        """Every packet that comes in within `seconds`, or up to the first of type `until`."""
        out, end = [], time.time() + seconds
        while (left := end - time.time()) > 0:
            self.socket.settimeout(left)
            try:
                p = self.socket.recvfrom(65536)[0]
            except socket.timeout:
                break
            assert keccak(p[32:]) == p[:32] and len(p) <= 1280, "a packet with a wrong hash or size"
            out.append(p)
            if p[97] == until:
                break
        return out
