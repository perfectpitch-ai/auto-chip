"""Logical queue model. Physical slots and wrap pointers are intentionally absent."""
from collections import deque
from random import Random

TOP = "bench_fifo"
TITLE = "五项同步 FIFO"
LEVEL = 2
INPUTS = dict(rst_n=1, flush=1, in_valid=1, in_data=16, out_ready=1)
OUTPUTS = dict(in_ready=1, out_valid=1, out_data=16, level=3)
MUTATIONS = [
    ("满队同拍读写时拒绝写入", "(used < DEPTH) || out_ready", "(used < DEPTH)"),
    ("写指针提前回绕", "(tail == LAST)", "(tail == 3'd3)"),
    ("忽略清空", "if (!rst_n || flush)", "if (!rst_n)"),
]


def trace(seed):
    rng = Random(0)  # Directed traffic, including idle payloads, is seed-independent.
    queue = deque()
    initialized = False
    pending = None

    def step(word=None, ready=0, *, rst_n=1, flush=0):
        nonlocal pending, initialized
        cancel = not rst_n or flush
        assert cancel or pending is None or pending == word
        inputs = (rst_n, flush, int(word is not None),
                  word if word is not None else rng.getrandbits(16), ready)

        def pins():
            return (int(len(queue) < 5 or ready), int(bool(queue)),
                    queue[0] if queue else 0, len(queue))

        pre = pins() if initialized else None
        if cancel:
            queue.clear()
            pending = None
        else:
            if ready and queue:
                queue.popleft()
            pending = word
            if word is not None and len(queue) < 5:
                queue.append(word)
                pending = None
        initialized = True
        return group, inputs, pre, pins()

    group = "basic"
    yield step(rst_n=0)
    yield step(0, 1)
    yield step(0xFFFF)
    yield step(0x5678, 1)
    yield step(ready=1)
    yield step(0x8000, 1)
    yield step(ready=1)
    yield step(ready=1)

    group = "edge"
    yield step(rst_n=0)
    for word in range(10, 15):
        yield step(word)
    yield step(15)
    yield step(15, 1)
    for word in range(16, 45):
        yield step(word, 1)
    for _ in range(6):
        yield step(ready=1)
    for word in range(5):
        yield step(word)
    yield step(5, 1, flush=1)
    yield step(ready=1)

    group = "timing"
    yield step(rst_n=0)
    for word in range(0x100, 0x105):
        yield step(word)
    for _ in range(12):
        yield step(0x105)
    for word in range(0x105, 0x119):
        yield step(word, 1)
    for _ in range(12):
        yield step(ready=1)

    group = "reset"
    yield step(rst_n=0)
    for rst_n, flush in ((0, 0), (1, 1), (0, 1)):
        for word in range(100, 105):
            yield step(word)
        yield step(105)
        yield step(105, 1, rst_n=rst_n, flush=flush)
        yield step(0xABCD, 1)
        yield step(ready=1)

    group = "stress"
    rng = Random(seed)
    yield step(rst_n=0)
    for _ in range(1600):
        word = pending
        if word is None and rng.randrange(4):
            word = rng.getrandbits(16)
        yield step(word, rng.getrandbits(1), rst_n=int(rng.randrange(149) != 0),
                   flush=int(rng.randrange(53) == 0))
    yield step(pending, 1)
    for _ in range(5):
        yield step(ready=1)
