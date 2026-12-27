"""Service-order model for a four-port locking round-robin arbiter."""

from random import Random

TITLE = "四路轮询与反压锁定"
LEVEL = 2
TOP = "bench_rr_arb"
INPUTS = {"rst_n": 1, "req": 4, "ready": 1}
OUTPUTS = {"grant": 4, "valid": 1, "index": 2}
MUTATIONS = [
    ("从原起点而非成交编号推进", "rr_start <= index +", "rr_start <= rr_start +"),
    ("原请求撤回后改选", "locked ? locked_index :", "locked && req[locked_index] ? locked_index :"),
    ("空闲时错误重置起点", "else if (fire) begin",
     "else if (!valid) begin\n            rr_start <= 2'd0;\n        end else if (fire) begin"),
]


def _stimuli(seed):
    reset = (0, 0, 1)
    yield "basic", reset
    for req in (0, 1, 2, 4, 8, 0, 2, 2, 0, 0xf, 0xf, 0xf, 0xf, 0xf, 0xf, 0xf, 0xf):
        yield "basic", (1, req, 1)

    yield "edge", reset
    for start in range(4):
        for request in range(16):
            # A singleton transfer sets a known start regardless of old state.
            yield "edge", (1, 1 << ((start - 1) % 4), 1)
            yield "edge", (1, 0, 0)
            yield "edge", (1, 0, 1)
            yield "edge", (1, request, 1)
            yield "edge", (1, 0xf, 1)

    yield "timing", reset
    for request, ready in [(10, 1), (9, 0), (4, 0), (4, 1), (15, 1), (0, 1), (3, 1)]:
        yield "timing", (1, request, ready)
    for index in range(4):
        yield "timing", (1, 1 << index, 0)
        for request in (15, 0, 15 ^ (1 << index), 0, 1, 2, 4, 8):
            yield "timing", (1, request, 0)
        yield "timing", (1, 0, 1)
        yield "timing", (1, 15, 1)
    for n in range(48):
        yield "timing", (1, 15, int(n % 3 == 2))

    yield "reset", reset
    for ready in (0, 1):
        yield "reset", (1, 4, 1)
        yield "reset", (1, 8, 0)
        yield "reset", (0, 3, ready)
        yield "reset", (1, 15, 1)
        yield "reset", (0, 15, ready)
        yield "reset", reset
        yield "reset", (1, 15, 1)

    yield "stress", reset
    rng = Random(seed)
    for _ in range(1536):
        yield "stress", (int(rng.randrange(67) != 0), rng.randrange(16), rng.randrange(2))


def _selection(priority, held, request):
    if held is not None:
        return held
    return next((i for i in priority if request & (1 << i)), None)


def _outputs(winner):
    if winner is None:
        return (0, 0, 0)
    return (1 << winner, 1, winner)


def trace(seed):
    priority = None
    held = None
    for group, inputs in _stimuli(seed):
        rst_n, request, ready = inputs
        before = None
        if priority is not None:
            winner = _selection(priority, held, request)
            before = _outputs(winner)
        if not rst_n:
            priority = [0, 1, 2, 3]
            held = None
        elif winner is not None:
            if ready:
                cut = priority.index(winner) + 1
                priority = priority[cut:] + priority[:cut]
                held = None
            else:
                held = winner
        after = _outputs(_selection(priority, held, request))
        yield group, inputs, before, after
