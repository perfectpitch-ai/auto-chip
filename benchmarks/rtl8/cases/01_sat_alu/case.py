"""Independent integer oracle for an enabled signed saturating ALU."""

from itertools import product
from random import Random

TITLE = "八位有符号饱和加减器"
LEVEL = 1
TOP = "bench_sat_alu"
INPUTS = {"rst_n": 1, "enable": 1, "sub": 1, "a": 8, "b": 8}
OUTPUTS = {"result": 8, "saturated": 1, "zero": 1, "negative": 1}
MUTATIONS = [
    ("精确下限误报饱和", "exact_value < MIN_VALUE", "exact_value <= MIN_VALUE"),
    ("停顿期间仍执行减法", "else if (enable)", "else if (enable || sub)"),
    ("负标志取截断前低字节的符号", "negative  <= clipped[7]", "negative  <= exact_value[7]"),
]


def _stimuli(seed):
    reset = (0, 1, 1, 127, -128)
    yield "basic", reset
    for sub, a, b in [(0, 12, 7), (0, -11, 3), (0, -45, 45), (1, -4, -8),
                      (1, 0, 41), (1, -17, -17), (0, -3, -1), (1, 27, -13)]:
        yield "basic", (1, 1, sub, a, b)

    yield "edge", reset
    for sub, a, b in product((0, 1), (-128, -127, -1, 0, 1, 126, 127),
                             (-128, -127, -2, -1, 0, 1, 2, 126, 127)):
        yield "edge", (1, 1, sub, a, b)

    yield "timing", reset
    for enable, sub, a, b in [(0, 0, 2, 3), (1, 0, 127, 1), (0, 1, -5, 6),
                              (0, 0, 0, 0), (1, 1, -128, 1), (0, 0, 12, 4),
                              (1, 0, -1, 1), (1, 1, 7, 5), (1, 0, -3, 1),
                              (1, 1, 5, 5), (0, 1, 8, 9)]:
        yield "timing", (1, enable, sub, a, b)

    yield "reset", reset
    for enable in (0, 1):
        yield "reset", (1, 1, 0, -128, -1)
        yield "reset", (0, enable, 0, 1, 3)
        yield "reset", (1, 0, 1, 3, -7)
        yield "reset", (1, 1, 1, 127, -1)
        yield "reset", (0, enable, 1, -8, -8)
        yield "reset", reset
        yield "reset", (1, 1, 1, 42, 88)

    yield "stress", reset
    rng = Random(seed)
    for _ in range(1024):
        yield "stress", (int(rng.randrange(41) != 0), int(rng.randrange(4) != 0),
                         rng.randrange(2), rng.randrange(-128, 128), rng.randrange(-128, 128))

    yield "exhaustive", reset
    for sub, a, b in product((0, 1), range(-128, 128), range(-128, 128)):
        yield "exhaustive", (1, 1, sub, a, b)


def trace(seed):
    state = None
    for group, (rst_n, enable, sub, a, b) in _stimuli(seed):
        before = state
        if not rst_n:
            state = (0, 0, 1, 0)
        elif enable:
            exact = a - b if sub else a + b
            result = min(127, max(-128, exact))
            state = (result % 256, int(result != exact), int(result == 0), int(result < 0))
        yield group, (rst_n, enable, sub, a % 256, b % 256), before, state
