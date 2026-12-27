"""Timestamped transaction queue, independent of RTL's stage enables and bit slicing."""
from collections import deque
from random import Random

TOP = "bench_mac"
TITLE = "三级弹性定点乘加器"
LEVEL = 3
INPUTS = dict(rst_n=1, in_valid=1, in_a=8, in_b=8, in_c=16, in_tag=4, out_ready=1)
OUTPUTS = dict(in_ready=1, out_valid=1, out_y=8, out_sat=1, out_tag=4)
MUTATIONS = [
    ("中点一律向上取整", "fraction == 4'd8 && base[0]", "fraction == 4'd8"),
    ("恰好为下限也报饱和", "rounded < Y_MIN", "rounded <= Y_MIN"),
    ("反压时覆盖第一级", "!valid_p1 || enable_p2", "!valid_p1 || enable_p2 || in_valid"),
]


def evaluate(a, b, c, tag):
    # Division by 2**4 is exact over this small domain. Python round breaks ties to even.
    rounded = round((a * b + c) / 16)
    y = min(127, max(-128, rounded))
    return y & 255, int(y != rounded), tag


def trace(seed):
    rng = Random(0)  # Directed traffic, including idle payloads, is seed-independent.
    queue = deque()
    tick = 0
    pending = None

    def random_word():
        return (rng.randrange(-128, 128), rng.randrange(-128, 128),
                rng.randrange(-32768, 32768), rng.randrange(16))

    def step(word=None, ready=1, *, rst_n=1):
        nonlocal tick, pending
        assert not rst_n or pending is None or pending == word
        a, b, c, tag = word if word is not None else random_word()
        inputs = (rst_n, int(word is not None), a & 255, b & 255, c & 65535, tag, ready)

        def pins():
            # At most one output per beat. A transaction needs two more edges
            # after admission, even when the output queue was empty.
            valid = bool(queue and queue[0][0] <= tick)
            can_push = len(queue) < 3 or (ready and valid)
            return (int(can_push), int(valid), *(queue[0][1] if valid else (0, 0, 0)))

        pre = pins() if tick else None
        tick += 1
        if not rst_n:
            queue.clear()
            pending = None
        else:
            if ready and pre[1]:
                queue.popleft()
            pending = word
            if word is not None and pre[0]:
                queue.append((tick + 2, evaluate(*word)))
                pending = None
        return group, inputs, pre, pins()

    group = "basic"
    yield step(rst_n=0)
    for word in [(4, 2, 8, 1), None, (17, -5, 1, 2), (12, 16, 16, 2),
                 (-128, -128, 0, 15), (-128, 127, 0, 0)]:
        yield step(word)
    for _ in range(4):
        yield step()

    group = "edge"
    yield step(rst_n=0)
    for a in (-128, 127):
        for b in (-128, 127):
            for c in (-32768, 32767):
                yield step((a, b, c, tick & 15))
    # All signed midpoints nearby, plus clipping transitions on both sides.
    for integral in (-130, -129, -128, -3, -2, -1, 0, 1, 2, 126, 127, 128):
        for remainder in (0, 7, 8, 9, 15):
            yield step((0, 0, 16 * integral + remainder, tick & 15))
    for _ in range(4):
        yield step()

    group = "timing"
    yield step(rst_n=0)
    for i in range(3):
        yield step((i, 16, 0, i), 0)
    for _ in range(14):
        yield step((3, 16, 0, 3), 0)
    for i in range(3, 36):
        yield step((i, 16, 0, i & 15))
    for _ in range(4):
        yield step()
    for ready in (0, 1):
        yield step((-16, 8, 0, 5), ready)
        yield step(None, ready)
        yield step((16, 8, 0, 6), ready)
        yield step(None, ready)
        for _ in range(4):
            yield step()

    group = "reset"
    yield step(rst_n=0)
    for n in (1, 2, 3):
        for i in range(n):
            yield step((17, -1, i, i), 0)
        yield step(random_word(), rst_n=0)
        yield step((15, -1, 0, 10))
        for _ in range(5):
            yield step()

    group = "stress"
    rng = Random(seed)
    yield step(rst_n=0)
    for _ in range(2000):
        word = pending
        if word is None and rng.randrange(5):
            if rng.getrandbits(1):
                a, b, _, tag = random_word()
                word = (a, b, rng.randrange(-2200, 2200) - a * b, tag)
            else:
                word = random_word()
        yield step(word, rng.getrandbits(1), rst_n=int(rng.randrange(157) != 0))
    yield step(pending)
    for _ in range(4):
        yield step()
