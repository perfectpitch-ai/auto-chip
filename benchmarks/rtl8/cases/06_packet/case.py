"""Frame-oriented reference. Retain the input frame and slice each completed word."""
from random import Random

TOP = "bench_packet"
TITLE = "带帧边界的字节打包器"
LEVEL = 3
INPUTS = dict(rst_n=1, flush=1, in_valid=1, in_data=8, in_last=1, out_ready=1)
OUTPUTS = dict(in_ready=1, out_valid=1, out_data=32, out_keep=4, out_first=1, out_last=1)
MUTATIONS = [
    ("反压时误收短尾", "(count == 2'd3) || in_last", "(count == 2'd3) || (in_last && (!valid || out_ready))"),
    ("短字掩码多标一字节", "4'b1111 >> (2'd3 - count)", "4'b1111 >> ((count == 2'd3) ? 2'd0 : 2'd2 - count)"),
    ("四字节结束后丢失下一帧首标记", "first_group <= in_last;", "first_group <= in_last && count != 2'd3;"),
]


def trace(seed):
    rng = Random(0)  # Directed traffic, including idle payloads, is seed-independent.
    frame = bytearray()
    output = None
    pending = None
    initialized = False

    def step(word=None, ready=1, *, rst_n=1, flush=0):
        nonlocal output, pending, initialized
        cancel = not rst_n or flush
        assert cancel or pending is None or pending == word
        data, last = word if word is not None else (rng.getrandbits(8), rng.getrandbits(1))
        inputs = (rst_n, flush, int(word is not None), data, last, ready)

        def pins():
            would_emit = last or (len(frame) + 1) % 4 == 0
            blocked = output is not None and not ready and would_emit
            return (int(not blocked), int(output is not None), *(output or (0, 0, 0, 0)))

        pre = pins() if initialized else None
        if cancel:
            frame.clear()
            output = None
            pending = None
        else:
            if ready:
                output = None
            pending = word
            if word is not None and pre[0]:
                pending = None
                frame.append(data)
                if last or len(frame) % 4 == 0:
                    assert output is None
                    start = (len(frame) - 1) // 4 * 4
                    tail = frame[start:]
                    output = (int.from_bytes(tail, "little"), (1 << len(tail)) - 1,
                              int(start == 0), last)
                    if last:
                        frame.clear()
        initialized = True
        return group, inputs, pre, pins()

    group = "basic"
    yield step(rst_n=0)
    for i in range(1, 7):
        yield step((0x11 * i, int(i == 6)))
    yield step((0xAA, 1))
    yield step()

    group = "edge"
    yield step(rst_n=0)
    for length in (1, 2, 3, 4, 1, 5, 6, 7, 8, 9, 31, 32, 257):
        for i in range(length):
            yield step(((i + length) & 255, int(i + 1 == length)))
    yield step()

    group = "timing"
    yield step(rst_n=0)
    for length in range(1, 5):
        yield step((0xAB, 1), 0)
        for i in range(length - 1):
            yield step((0xC0 + i, 0), 0)
            yield step(None, 0)
        tail = (0xD0, 1)
        for _ in range(5):
            yield step(tail, 0)
        yield step(tail, 1)
        yield step()
    for i in range(7):
        yield step((i, 0), 0)
    for _ in range(8):
        yield step((7, 0), 0)
    yield step((7, 0))
    for _ in range(6):
        yield step()
    yield step((8, 1))
    yield step()

    group = "reset"
    yield step(rst_n=0)
    for rst_n, flush in ((1, 1), (0, 0), (0, 1)):
        for i in range(7):
            yield step((i, 0), 0)
        yield step((7, 1), 0)
        yield step((7, 1), 1, rst_n=rst_n, flush=flush)
        yield step((0xFF, 1))
        yield step()

    group = "stress"
    rng = Random(seed)
    yield step(rst_n=0)
    for _ in range(2400):
        word = pending
        if word is None and rng.randrange(5):
            word = (rng.getrandbits(8), int(rng.randrange(5) == 0))
        yield step(word, int(rng.randrange(3) == 0), rst_n=int(rng.randrange(181) != 0),
                   flush=int(rng.randrange(71) == 0))
    yield step(pending)
    yield step((0xCD, 1) if frame else None)
    yield step()
