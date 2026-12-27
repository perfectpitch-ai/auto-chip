"""Match the trailing four samples independently of the FSM implementation."""

from random import Random

SOURCE = "RTLLM/rtllm_sequence_detector"
TITLE = "可重叠的 1001 序列检测"
LEVEL = 2
TOP = "sequence_detector"
INPUTS = {"rst_n": 1, "data_in": 1}
OUTPUTS = {"sequence_detected": 1}
MUTATIONS = [
    ("命中后丢失共享首位", "S1, S4:  prefix <= S2;", "S1:      prefix <= S2;"),
    ("过早报告三位前缀", "assign sequence_detected = (prefix == S4);",
     "assign sequence_detected = (prefix == S3);"),
    ("复位延迟到时钟沿", "@(posedge clk or negedge rst_n)", "@(posedge clk)"),
]


def stimuli(seed):
    for group, sequence in [
        ("basic", "0000100100010010"),
        ("timing", "1001001001001111001100100100001001"),
    ]:
        yield group, (0, 1)
        for bit in sequence:
            yield group, (1, int(bit))

    # Exhaust short streams, including all mismatch/restart patterns.
    for word in range(256):
        yield "edge", (0, word & 1)
        for pos in reversed(range(8)):
            yield "edge", (1, (word >> pos) & 1)

    for n in range(5):
        yield "reset", (0, 1)
        for bit in "1001"[:n]:
            yield "reset", (1, int(bit))
        # At n=4 the output must fall before the next active edge.
        yield "reset", (0, 0)
        yield "reset", (0, 1)
        for bit in "1001"[n:] + "1001":
            yield "reset", (1, int(bit))

    rng = Random(seed)
    yield "stress", (0, 0)
    for _ in range(2048):
        yield "stress", (int(rng.randrange(23) != 0), rng.getrandbits(1))


def trace(seed):
    bits = ""
    last = None
    for group, inputs in stimuli(seed):
        rst_n, data = inputs
        if not rst_n:
            bits = ""  # Active-low asynchronous reset is visible at the pre-edge sample.
        pre = (int(bits == "1001"),) if last == group else None
        if rst_n:
            bits = bits[-3:] + str(data)
        yield group, inputs, pre, (int(bits == "1001"),)
        last = group
