"""双银行行为模型。按请求的银行分组，用字节数组保存内容，返回按绝对拍号预约。"""

from random import Random

TITLE = "双端口分银行存储器"
LEVEL = 4
TOP = "bench_banked_mem"
INPUTS = {
    "rst_n": 1,
    "valid0": 1, "write0": 1, "addr0": 4, "wdata0": 32, "be0": 4,
    "valid1": 1, "write1": 1, "addr1": 4, "wdata1": 32, "be1": 4,
}
OUTPUTS = {
    "ready0": 1, "ready1": 1, "rsp_valid0": 1, "rdata0": 32,
    "rsp_valid1": 1, "rdata1": 32,
}
MUTATIONS = [
    ("两银行错误共用轮转状态", "prefer1[addr0[0]] <= !prefer1[addr0[0]];",
     "prefer1 <= ~prefer1;"),
    ("端口 1 字节掩码顺序颠倒", "write1 && be1[lane]", "write1 && be1[3-lane]"),
    ("端口 0 响应有效位提前一拍", "rsp_valid0 <= read0_p1;",
     "rsp_valid0 <= accept0 && !write0;"),
]

IDLE = (0, 0, 0, 0, 0)


def read(addr):
    return (1, 0, addr, 0, 0)


def write(addr, value, mask=15):
    return (1, 1, addr, value, mask)


class Memory:
    def __init__(self):
        self.cycle = 0

    def arbitrate(self, requests, reset):
        banks = [[], []]
        if not reset:
            for port, (valid, _, addr, _, _) in enumerate(requests):
                if valid:
                    banks[addr % 2].append(port)
        grants = [0, 0]
        contested = []
        for bank, clients in enumerate(banks):
            if len(clients) == 2:
                grants[self.next_port[bank]] = 1
                contested.append(bank)
            elif clients:
                grants[clients[0]] = 1
        return tuple(grants), contested

    def step(self, group, p0=IDLE, p1=IDLE, reset=False):
        requests = (p0, p1)
        inputs = (int(not reset),) + p0 + p1
        grants, contested = self.arbitrate(requests, reset)
        pre = grants + self.response if self.cycle else None
        if reset:
            self.data = bytearray(64)
            self.next_port = [0, 0]
            self.bookings = {}
        else:
            for bank in contested:
                self.next_port[bank] ^= 1
            for port, (_, wr, addr, value, mask) in enumerate(requests):
                if not grants[port]:
                    continue
                start = 4 * addr
                if wr:
                    for k, byte in enumerate(value.to_bytes(4, "little")):
                        if mask & (1 << k):
                            self.data[start + k] = byte
                else:
                    word = int.from_bytes(self.data[start:start + 4], "little")
                    self.bookings[(self.cycle + 1, port)] = (1, word)
        self.response = tuple(
            item for port in (0, 1)
            for item in self.bookings.pop((self.cycle, port), (0, 0))
        )
        post = self.arbitrate(requests, reset)[0] + self.response
        self.cycle += 1
        return group, inputs, pre, post


def trace(seed):
    step = Memory().step
    g = "basic"
    yield step(g, reset=True)
    yield step(g, read(0), read(15))
    for a in range(0, 16, 2):
        yield step(g, write(a, 0x11223344 + a), write(a + 1, 0xFACE1200 + a))
    for a in range(0, 16, 2):
        yield step(g, read(a + 1), read(a))
    yield step(g)
    yield step(g)

    g = "edge"
    yield step(g, reset=True)
    # 每个掩码都使用有历史值的目标字，再从对端读取。
    for mask in range(16):
        yield step(g, write(15, 0xFFFFFFFF), write(0, 0x12345678))
        yield step(g, write(15, 0x00112233, mask), write(0, 0xAABBCCDD, mask))
        yield step(g, read(0), read(15))
    yield step(g, write(0, 0, 0), read(14))
    yield step(g, read(3), write(15, 0xFF))
    yield step(g, read(2), write(0, 0xDEADBEEF))
    yield step(g, read(15), write(15, 0, 0))
    for _ in range(6):
        yield step(g, read(0), read(14))
    for _ in range(6):
        yield step(g, read(15), read(1))
    yield step(g)
    yield step(g)

    g = "timing"
    yield step(g, reset=True)
    yield step(g, write(2, 0x11223344), read(2))
    yield step(g, write(2, 0xAABBCCDD, 5), read(2))
    yield step(g, write(2, 0xAABBCCDD, 5))
    yield step(g, read(2))
    yield step(g)
    for i in range(12):
        yield step(g, read(2), read(3))
        yield step(g, write(3, 0xA000 + i), write(2, 0xB000 + i))
        yield step(g, read(3), read(2))
        yield step(g, read(2), read(3))
    yield step(g)
    yield step(g)

    g = "reset"
    yield step(g, read(0), write(15, 123), reset=True)
    yield step(g, write(14, 1), write(15, 2))
    yield step(g, read(14), read(14))
    yield step(g, read(14), read(15))
    yield step(g, write(14, 3), read(15), reset=True)
    yield step(g, read(14), read(0))
    yield step(g, read(15), read(14))
    yield step(g)
    yield step(g, reset=True)
    yield step(g, reset=True)
    yield step(g)

    g = "stress"
    yield step(g, reset=True)
    rng = Random(seed)

    def request(addr):
        return (int(rng.randrange(8) != 0), rng.getrandbits(1), addr,
                rng.getrandbits(32), rng.randrange(16))

    for _ in range(2400):
        a = rng.randrange(16)
        b = a if rng.randrange(4) == 0 else rng.randrange(16)
        yield step(g, request(a), request(b), reset=rng.randrange(137) == 0)
    # 在结束之前逐字检查尚未读回的写入。
    for a in range(0, 16, 2):
        yield step(g, read(a), read(a + 1))
    yield step(g)
    yield step(g)
