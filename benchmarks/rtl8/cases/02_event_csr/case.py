"""Model pending and masked channels as sets, independent of RTL bit arithmetic."""

from random import Random

TITLE = "八路事件状态与中断屏蔽"
LEVEL = 1
TOP = "bench_event_csr"
INPUTS = {"rst_n": 1, "events": 8, "clear_w1c": 8, "mask_we": 1, "mask_wdata": 8}
OUTPUTS = {"pending": 8, "mask": 8, "irq": 1}
MUTATIONS = [
    ("清除覆盖同拍新事件", "(pending & ~clear_w1c) | events", "(pending | events) & ~clear_w1c"),
    ("屏蔽期间丢弃新事件", "| events;", "| (events & ~mask);"),
    ("中断汇总漏掉最高位", "|(pending & ~mask)", "|(pending[6:0] & ~mask[6:0])"),
]


def _stimuli(seed):
    reset = (0, 0xff, 0xff, 1, 0)
    yield "basic", reset
    for bit in range(8):
        select = 1 << bit
        yield "basic", (1, select, 0, 0, 0)
        yield "basic", (1, 0, 0, 0, select)
        yield "basic", (1, 0, 0, 1, 0xff ^ select)
        yield "basic", (1, 0, 0, 1, 0xff)
        yield "basic", (1, 0, select, 0, 0)

    yield "edge", reset
    for bit in range(8):
        select = 1 << bit
        other = 1 << ((bit + 1) % 8)
        yield "edge", (1, select, 0xff, 1, 0xff ^ select)
        yield "edge", (1, select, select, 0, 0xff)
        yield "edge", (1, other, select, 1, other)
        yield "edge", (1, 0, other, 0, 0)
    for events, clear, mask in [(0xff, 0xff, 0xff), (0, 0x55, 0x55), (0x55, 0xaa, 0x55),
                                (0x80, 0xff, 0x7f), (0xff, 0, 0), (0, 0xff, 0)]:
        yield "edge", (1, events, clear, 1, mask)

    yield "timing", reset
    for inputs in [(0x81, 0, 0, 0), (0, 0, 1, 0xfe), (2, 3, 1, 0xfd),
                   (0, 2, 0, 0), (0, 0, 1, 0x7f), (0, 0, 1, 0xff),
                   (0x80, 0x80, 1, 0), (0x80, 0x80, 0, 0xff), (0, 0, 0, 0xff),
                   (0, 0x80, 0, 0xff), (0, 0, 1, 0xff)]:
        yield "timing", (1, *inputs)

    yield "reset", reset
    for value in (0, 0x55, 0xff):
        yield "reset", (1, 0xff, 0, 1, value)
        yield "reset", (0, 0x55, 0xaa, 0, value)
        yield "reset", (1, 0xff, 0, 1, 0)
        yield "reset", reset
        yield "reset", reset
        yield "reset", (1, 0, 0, 0, 0)

    yield "stress", reset
    rng = Random(seed)
    for _ in range(1024):
        # Empty byte phases check retention and stale interrupts between bursts.
        events = rng.choice((0, 1 << rng.randrange(8), rng.randrange(256)))
        clear = rng.choice((0, events, rng.randrange(256)))
        yield "stress", (int(rng.randrange(53) != 0), events, clear,
                         int(rng.randrange(3) == 0), rng.randrange(256))


def _channels(data):
    return {i for i in range(8) if data & (1 << i)}


def _pack(channels):
    return sum(1 << i for i in channels)


def trace(seed):
    state = None
    for group, inputs in _stimuli(seed):
        rst_n, events, clear, write, value = inputs
        before = state
        if not rst_n:
            pending, masked = set(), set(range(8))
        else:
            pending.difference_update(_channels(clear))
            pending.update(_channels(events))
            if write:
                masked = _channels(value)
        state = (_pack(pending), _pack(masked), int(bool(pending - masked)))
        yield group, inputs, before, state
