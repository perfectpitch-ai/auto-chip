"""四项 ROB 的有序列表模型。按完整标签搜索，独立于具体硬件槽和指针实现。"""

from random import Random

TITLE = "乱序完成与顺序退役 ROB"
LEVEL = 4
TOP = "bench_rob"
INPUTS = {
    "rst_n": 1, "flush": 1, "alloc_valid": 1, "alloc_id": 8,
    "cpl_valid": 1, "cpl_tag": 6, "cpl_data": 16, "cpl_err": 1,
    "ret_ready": 1,
}
OUTPUTS = {
    "alloc_ready": 1, "alloc_tag": 6, "cpl_drop": 1, "ret_valid": 1,
    "ret_tag": 6, "ret_id": 8, "ret_data": 16, "ret_err": 1,
    "occupancy": 3,
}
MUTATIONS = [
    ("只按槽号匹配过期标签", "(tags[write_slot] == cpl_tag)",
     "(tags[write_slot][1:0] == cpl_tag[1:0])"),
    ("满队列退役时误阻塞新分配", "((occupancy < FULL_COUNT) || retire)",
     "(occupancy < FULL_COUNT)"),
    ("清空时错误地重启标签序列", "head      <= next_tag[1:0];",
     "head      <= 2'd0;\n            next_tag  <= 6'd0;"),
]


class Queue:
    def __init__(self):
        self.items = []
        self.serial = None
        self.drop = 0

    def observe(self, active, ready):
        head = self.items[0] if self.items else None
        valid = int(active and head is not None and head["result"] is not None)
        payload = (head["tag"], head["id"]) + head["result"] if valid else (0, 0, 0, 0)
        available = 4 - len(self.items) + (valid and ready)
        can_alloc = int(active and available > 0)
        return ((can_alloc, self.serial if can_alloc else 0, self.drop, valid)
                + payload + (len(self.items),))

    def step(self, group, alloc=None, complete=None, data=0, err=0, ready=0,
             flush=False, reset=False):
        inputs = (int(not reset), int(flush), int(alloc is not None), alloc or 0,
                  int(complete is not None), complete or 0, data, err, ready)
        active = not (flush or reset)
        pre = self.observe(active, ready) if self.serial is not None else None
        self.drop = 0
        if not active:
            self.items.clear()
            if reset:
                self.serial = 0
        else:
            if complete is not None:
                for record in self.items:
                    if record["tag"] == complete and record["result"] is None:
                        record["result"] = (data, err)
                        break
                else:
                    self.drop = 1
            if pre[3] and ready:
                self.items.pop(0)
            if alloc is not None and len(self.items) < 4:
                self.items.append({"tag": self.serial, "id": alloc, "result": None})
                self.serial = (self.serial + 1) % 64
        return group, inputs, pre, self.observe(active, ready)


def trace(seed):
    model = Queue()
    step = model.step
    g = "basic"
    yield step(g, reset=True)
    yield step(g)
    yield step(g, alloc=7)
    yield step(g, complete=0, data=0x1234, ready=1)
    yield step(g, ready=1)
    for value in (0xFF, 0xFF, 0x00, 0x88):
        yield step(g, alloc=value)
    for tag in (4, 3, 2, 1):
        yield step(g, complete=tag, data=0x1000 * tag, err=tag % 2, ready=1)
    for _ in range(5):
        yield step(g, ready=1)

    g = "edge"
    yield step(g, reset=True)
    yield step(g, complete=63)
    yield step(g, alloc=1, complete=0, data=0xAA)
    yield step(g, complete=4, data=0xCC)
    yield step(g, complete=0, data=0xFF, err=1)
    yield step(g, complete=0, data=0xEE)
    yield step(g, complete=0, ready=1)
    # 模 64 回绕两次。每轮都尝试使用槽号相同、完整标签不同的消息。
    for i in range(1, 131):
        yield step(g, alloc=i)
        yield step(g, complete=(i - 4) % 64, data=0xDEAD, err=1)
        yield step(g, complete=i % 64, data=i * 13, ready=1)
        yield step(g, ready=1)
    yield step(g)

    g = "timing"
    yield step(g, reset=True)
    for i in range(4):
        yield step(g, alloc=10 + i)
    yield step(g, complete=1, data=12, ready=1)
    yield step(g, alloc=14, complete=0, data=11, ready=1)
    yield step(g, alloc=14, complete=2, data=13, ready=1)
    yield step(g, complete=4, data=15, ready=1)
    yield step(g, complete=3, ready=1, flush=True)
    yield step(g, alloc=15, complete=4, ready=1)
    yield step(g, complete=5, data=16, err=1)
    # 队头长时间阻塞，其他项可写回。恢复后连续同拍替换。
    for i in (6, 7, 8):
        yield step(g, alloc=i, complete=i - 1, data=100 + i)
    yield step(g, complete=8, data=108)
    for i in range(9, 30):
        yield step(g, alloc=i, complete=i - 1, data=100 + i, ready=1)
    for _ in range(5):
        yield step(g, ready=1)

    g = "reset"
    yield step(g, reset=True)
    yield step(g, alloc=255)
    yield step(g, alloc=1, complete=0, data=13)
    yield step(g, alloc=2, complete=1, ready=1, flush=True)
    yield step(g, complete=1)
    yield step(g, alloc=1, complete=0)
    yield step(g, alloc=2, complete=2, data=0xFFFF, err=1, ready=1)
    yield step(g, alloc=3, complete=3, ready=1, flush=True, reset=True)
    yield step(g, alloc=4)
    yield step(g, complete=0, data=14)
    yield step(g, complete=0)
    yield step(g, reset=True)
    yield step(g)

    g = "stress"
    yield step(g, reset=True)
    rng = Random(seed)
    for _ in range(3600):
        pending = [r["tag"] for r in model.items if r["result"] is None]
        mode = rng.randrange(12)
        if mode < 6 and pending:
            tag = rng.choice(pending)
        elif mode == 6 and model.items:
            tag = rng.choice(model.items)["tag"]
        elif mode == 7:
            tag = model.serial
        elif mode == 8 and pending:
            tag = (rng.choice(pending) - 4) % 64
        elif mode < 10:
            tag = rng.randrange(64)
        else:
            tag = None
        yield step(g, alloc=rng.getrandbits(8) if rng.random() < 0.8 else None,
                   complete=tag, data=rng.getrandbits(16), err=rng.getrandbits(1),
                   ready=int(rng.random() < 0.68), flush=rng.randrange(89) == 0,
                   reset=rng.randrange(233) == 0)
    # 每项最多再需一次完成、一次退役，固定排空时长以便跨种子对比。
    for _ in range(8):
        first = model.items[0] if model.items else None
        tag = first["tag"] if first and first["result"] is None else None
        yield step(g, complete=tag, ready=1)
    yield step(g)
