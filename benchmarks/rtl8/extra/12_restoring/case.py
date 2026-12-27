"""Independent transaction calendar. divmod predicts data; deadlines predict status."""
from itertools import product
from random import Random

SOURCE = "ArchXBench/divider_restoring"
TITLE = "逐位恢复余数除法器"
TOP = "restoring_div"
LEVEL = 3
RST_ACTIVE = 1
VERILOG_2001 = True
INPUTS = dict(rst=1, start=1, valid_in=1, dividend=16, divisor=16)
OUTPUTS = dict(quotient=16, remainder=16, valid_out=1, done=1)
MUTATIONS = [
    ("除零时商被清零", "take = !diff[WIDTH]", "take = !diff[WIDTH] && (|denominator)"),
    ("完成信号提前一拍", "if (step[WIDTH-1])", "if (step[WIDTH-2])"),
    ("未拉高 valid_in 仍启动", "else if (start && valid_in)", "else if (start)"),
]
WIDTH = 16
MAXIMUM = (1 << WIDTH) - 1
IDLE = (0, 0, 0, 0, 0)
RESET = (1, 1, 1, 391, 0)


def _patterns(seed):
    def request(n, d):
        return (0, 1, 1, n, d)

    yield "basic", RESET
    for n, d in [(100, 3), (12345, 123), (500, 500), (2000, 37), (1234, 56)]:
        yield "basic", request(n, d)
        for _ in range(WIDTH + 2):
            yield "basic", IDLE

    yield "edge", RESET
    for n, d in product((0, 1, 2, 255, 256, 32767, 32768, 65534, 65535),
                        (0, 1, 2, 3, 127, 255, 32768, 65534, 65535)):
        yield "edge", request(n, d)
        for _ in range(WIDTH):
            yield "edge", IDLE
    yield "edge", IDLE

    yield "timing", RESET
    for start, valid in [(0, 1), (1, 0), (0, 0)]:
        yield "timing", (0, start, valid, 1111, 13)
        for _ in range(WIDTH + 1):
            yield "timing", IDLE
    # Even at the completion edge no new request can be accepted.
    for n, d in [(12345, 61), (345, 0), (99, 13), (5876, 64)]:
        yield "timing", request(n, d)
        for index in range(WIDTH):
            yield "timing", request(400 + index, 7)
    for _ in range(WIDTH + 2):
        yield "timing", IDLE

    yield "reset", RESET
    for gap in (0, 1, WIDTH // 2, WIDTH - 1, WIDTH):
        yield "reset", request(17, 4)
        for _ in range(WIDTH):
            yield "reset", IDLE
        yield "reset", request(65535, 257)
        for _ in range(gap):
            yield "reset", IDLE
        yield "reset", RESET
        for _ in range(WIDTH + 1):
            yield "reset", IDLE

    yield "stress", RESET
    rng = Random(seed)
    for _ in range(4000):
        yield "stress", (int(rng.randrange(113) == 0), rng.getrandbits(1), rng.getrandbits(1),
                         rng.getrandbits(WIDTH), 0 if rng.randrange(19) == 0 else rng.getrandbits(WIDTH))
    for _ in range(WIDTH + 1):
        yield "stress", IDLE


def trace(seed):
    deadline, state, previous = None, None, None
    for tick, (group, ports) in enumerate(_patterns(seed)):
        rst, start, valid, n, d = ports
        before = state if previous == group else None
        previous = group
        if rst:
            deadline = None
            state = (0, 0, 0, 0)
        elif tick == deadline:
            state = (*pending, 1, 1)
            deadline = None
        else:
            state = (*state[:2], 0, 0)
            if deadline is None and start and valid:
                pending = divmod(n, d) if d else (MAXIMUM, n)
                deadline = tick + WIDTH
        yield group, ports, before, state
