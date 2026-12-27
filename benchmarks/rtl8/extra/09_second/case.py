"""Rank the complete stream since the last reset, including repeated samples."""

from itertools import product
from random import Random

SOURCE = "Pluto/pluto_second_largest"
TITLE = "无符号数据流第二大值"
LEVEL = 1
TOP = "opt_model"
INPUTS = {"resetn": 1, "din": 32}
OUTPUTS = {"dout": 32}
MUTATIONS = [
    ("错误地去重最大值", "if (runner > dout)", "if ((runner > dout) && (din != peak))"),
    ("最高位误作符号位", "if (din > peak)", "if ($signed(din) > $signed(peak))"),
    ("同步复位误作异步复位", "@(posedge clk)", "@(posedge clk or negedge resetn)"),
]


def stimuli(seed):
    top = (1 << 32) - 1
    for name, data in [
        ("basic", [7, 2, 5, 11, 11, 4, 17, 0]),
        ("timing", [*range(32), *range(64, 32, -1), 1, 65, 5, 65, 0, 3]),
    ]:
        yield name, (0, top)
        for din in data:
            yield name, (1, din)

    # All triples of boundary values, including duplicate maxima in any position.
    limits = (0, 1, 0x7fffffff, 0x80000000, top-1, top)
    for triple in product(limits, repeat=3):
        yield "edge", (0, top)
        for din in triple:
            yield "edge", (1, din)

    for gap in (1, 2, 4):
        for _ in range(gap):
            yield "reset", (0, top)
        for din in (0, 5, 3, top, top):
            yield "reset", (1, din)

    rng = Random(seed)
    yield "stress", (0, 0)
    previous = 0
    for _ in range(1536):
        din = rng.choice((previous, rng.choice(limits), rng.getrandbits(32), rng.getrandbits(32)))
        yield "stress", (int(rng.randrange(31) != 0), din)
        previous = din


def trace(seed):
    prior = None
    history = []
    last = None
    for group, inputs in stimuli(seed):
        resetn, value = inputs
        if resetn:
            history.append(value)
        else:
            history.clear()
        rank = sorted(history)[-2] if len(history) > 1 else 0
        post = (rank,)
        yield group, inputs, prior if last == group else None, post
        prior, last = post, group
