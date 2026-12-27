"""按活单元逐点向八邻域投票。所有位置和时间步都独立于 RTL 的位平面。"""
from collections import Counter
from random import Random

SOURCE = "Pluto/pluto_prob144_conwaylife"
TITLE = "16×16 环形边界邻域阵列"
LEVEL = 3
RST_ACTIVE = 1
TOP = "opt_model"
INPUTS = {"load": 1, "data": 256}
OUTPUTS = {"q": 256}
MUTATIONS = [
    ("左边缘遗漏同一行的回绕邻居", "((q >> 15) & {16{16'h0001}})", "256'd0"),
    ("两个邻居时误将空单元置一", "(q | odd)", "{256{1'b1}}"),
    ("四个及以上邻居时未排除过密状态", "any_pair & ~multiple", "any_pair"),
]


def cell(row, col):
    return 1 << ((row % 16) * 16 + col % 16)


def evolve(board):
    counts = Counter()
    live = board
    while live:
        bit = live & -live
        row, col = divmod(bit.bit_length() - 1, 16)
        live -= bit
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr or dc:
                    counts[cell(row + dr, col + dc)] += 1
    return sum(bit for bit, n in counts.items() if n == 3 or (n == 2 and board & bit))


def trace(seed):
    state = None

    def step(load=None, noise=0):
        nonlocal state
        old = None if state is None else (state,)
        state = evolve(state) if load is None else load
        return group, (int(load is not None), noise if load is None else load), old, (state,)

    group = "basic"
    for pattern in (0, cell(2, 4), sum(cell(i, j) for i in (7, 8) for j in (9, 10)),
                    sum(cell(4, j) for j in (2, 3, 4)), (1 << 256) - 1):
        yield step(pattern)
        for _ in range(3):
            yield step()

    group = "edge"
    state = None
    for row, col in ((0, 0), (0, 15), (15, 0), (15, 15), (7, 8)):
        neighbors = [cell(row + r, col + c)
                     for r in (-1, 0, 1) for c in (-1, 0, 1) if r or c]
        for count in range(9):
            for center in (0, 1):
                yield step(sum(neighbors[:count]) + center * cell(row, col))
                yield step()
    for pattern in (sum(cell(0, c) for c in (15, 0, 1)),
                    sum(cell(r, 15) for r in (15, 0, 1)),
                    sum(cell(r, c) for r in (0, 15) for c in (0, 15))):
        yield step(pattern)
        yield step()
        yield step()

    group = "timing"
    state = None
    # 64 拍让滑翔图形跨过上下、左右两条接缝，最后回到起点。
    yield step(sum(cell(r, c) for r, c in ((0, 1), (1, 2), (2, 0), (2, 1), (2, 2))))
    for i in range(64):
        yield step(noise=((1 << 256) - 1) ^ cell(i, i))

    group = "reset"
    state = None
    # 无复位，使用首拍装载、连续覆盖和运行中重装检查重新初始化。
    for pos in (2, 6, 15):
        yield step(0)
        yield step((1 << 256) - 1)
        yield step(sum(cell(pos, col) for col in (3, 4, 5)))
        yield step()
        yield step(cell(pos, pos))
        yield step()
        yield step(noise=(1 << 256) - 1)

    group = "stress"
    state = None
    rng = Random(seed)
    yield step(rng.getrandbits(256))
    for i in range(320):
        pattern = rng.getrandbits(256)
        if i % 17 == 16 or rng.randrange(10) == 0:
            if rng.randrange(2):
                pattern &= rng.getrandbits(256)
            yield step(pattern)
        else:
            yield step(noise=pattern)
