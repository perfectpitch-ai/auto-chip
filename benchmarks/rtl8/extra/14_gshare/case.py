"""历史用方向序列表示，训练用带符号偏好值 [-2, 1] 表示。"""
from collections import deque
from random import Random

SOURCE = "VerilogEval/verilogeval_prob153_gshare"
TITLE = "Gshare 分支预测与误判恢复"
LEVEL = 4
RST_ACTIVE = 1
TOP = "TopModule"
INPUTS = {
    "areset": 1, "predict_valid": 1, "predict_pc": 7, "train_valid": 1,
    "train_taken": 1, "train_mispredicted": 1, "train_history": 7, "train_pc": 7,
}
OUTPUTS = {"predict_taken": 1, "predict_history": 7}
GUARD = "predict_valid"
MUTATIONS = [
    ("训练时误用当前推测历史", "train_pc ^ train_history", "train_pc ^ history"),
    ("误判恢复时错误让位给新预测", "train_valid && train_mispredicted",
     "train_valid && train_mispredicted && !predict_valid"),
    ("最强跳转状态反向训练时跳过弱跳转", "default: new_counter = train_taken ? ST : LT;",
     "default: new_counter = train_taken ? ST : LNT;"),
]


def trace(seed):
    bias = {}
    past = deque(maxlen=7)

    def reset():
        bias.clear()
        past.clear()
        past.extend([0] * 7)

    def hist():
        return sum(bit << pos for pos, bit in enumerate(reversed(past)))

    def step(pc=None, train=None, taken=0, missed=0, old=0, clear=0, noise=0):
        ports = (clear, int(pc is not None), noise if pc is None else pc,
                 int(train is not None), taken, missed, old, noise if train is None else train)

        def observe():
            if pc is None:
                return 0, 0  # GUARD=0，评分器屏蔽两路输出。
            return int(bias.get(pc ^ hist(), -1) >= 0), hist()

        if clear:
            reset()  # 异步复位先于沿前观察。
        pre = observe()
        if not clear:
            if train is not None:
                slot = train ^ old
                change = 1 if taken else -1
                bias[slot] = max(-2, min(1, bias.get(slot, -1) + change))
            if train is not None and missed:
                past.extend((old >> i) & 1 for i in reversed(range(7)))
                past.append(taken)
            elif pc is not None:
                past.append(pre[0])
        return group, ports, pre, observe()

    group = "basic"
    yield step(0, clear=1)
    yield step(0, train=0, taken=1)
    yield step(0)
    yield step(1, train=101, taken=0, missed=1, old=101)
    yield step(74)
    yield step(train=15, taken=1)
    yield step(missed=1, taken=1, old=125)
    yield step(15 ^ hist())
    for pc in range(10):
        yield step(pc)

    group = "edge"
    yield step(127, clear=1)
    # 每行都探测四个状态、两个饱和端点和不同 PC/历史别名。
    for slot in range(128):
        for i, taken in enumerate((0, 0, 1, 1, 1, 1, 0, 0, 0, 1)):
            old = (slot * 5 + 17 * i) % 128
            yield step(slot ^ hist(), train=slot ^ old, taken=taken, old=old)
        yield step(slot ^ hist())

    group = "timing"
    yield step(0, clear=1)
    # 只训练基准地址，不修改推测历史，再持续预测以填满七位。
    for pc in range(128):
        yield step(train=pc, taken=1)
    for pc in range(14):
        yield step(pc, missed=1, old=35, noise=72)
    for old in (0, 1, 64, 85, 127):
        for taken in (0, 1):
            yield step(train=23, taken=taken, missed=1, old=old)
            yield step(23 ^ old ^ hist(), train=23, taken=taken, missed=1, old=old)
            yield step(hist() ^ 23, train=23, taken=1, old=0)
            yield step(hist() ^ 23)
            yield step(hist() ^ 23, train=24, taken=0, old=0)
    for i in range(17):
        yield step(taken=1, missed=1, old=i, noise=i)
    yield step(1)

    group = "reset"
    yield step(0, clear=1)
    for slot in (0, 127, 64, 33):
        yield step(train=slot, taken=1)
        yield step(slot ^ hist(), train=slot, taken=1)
        yield step(slot ^ hist(), train=slot, old=7, taken=1, missed=1, clear=1)
        yield step(slot, train=slot, taken=1)
        yield step(slot)
        yield step(clear=1)
        yield step(slot, clear=1)
        yield step(slot)

    group = "stress"
    yield step(0, clear=1)
    rng = Random(seed)
    for _ in range(3000):
        valid = rng.randrange(5) != 0
        pc = rng.randrange(128) if valid else None
        old = rng.randrange(128)
        train = rng.randrange(128) if rng.randrange(4) else None
        if valid and train is not None and rng.randrange(3) == 0:
            train = pc ^ hist() ^ old
        yield step(pc, train, rng.getrandbits(1), int(rng.randrange(6) == 0), old,
                   int(rng.randrange(229) == 0), rng.randrange(128))
    for slot in range(128):
        yield step(slot ^ hist())
