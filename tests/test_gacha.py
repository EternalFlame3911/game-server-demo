import math
import random
from dataclasses import dataclass

from app.gacha import apply_pity, draw

# 与 app/seed.py 的 CARDS 一致：card_name, rarity, power, weight（权重合计 1000）
CARD_ROWS = [
    ("霜刃", 3, 900, 10),
    ("夜枭", 3, 880, 10),
    ("铁垒", 2, 620, 60),
    ("裂风", 2, 600, 60),
    ("潮汐", 2, 580, 60),
    ("游侠", 1, 320, 200),
    ("哨兵", 1, 300, 200),
    ("新兵·盾", 1, 280, 200),
    ("新兵·弓", 1, 260, 200),
]

SEED = 20261214


@dataclass(eq=False)  # eq=False 保留身份比较，"这张就是 top_pool 里的对象"才断言得出来
class FakeCard:
    card_id: int
    card_name: str
    rarity: int
    power: int
    weight: int


def make_pool(rows=CARD_ROWS):
    return [FakeCard(i + 1, n, r, p, w) for i, (n, r, p, w) in enumerate(rows)]


def top_of(pool):
    top_rarity = max(c.rarity for c in pool)
    return [c for c in pool if c.rarity == top_rarity]


def low_batch(pool, n):
    low = [c for c in pool if c.rarity == min(c.rarity for c in pool)]
    return [low[i % len(low)] for i in range(n)]


def test_pool_weights_match_design():
    pool = make_pool()
    assert sum(c.weight for c in pool) == 1000
    by_rarity = {}
    for c in pool:
        by_rarity[c.rarity] = by_rarity.get(c.rarity, 0) + c.weight
    assert by_rarity == {3: 20, 2: 180, 1: 800}  # 即 2% / 18% / 80%


def test_draw_returns_count_and_samples_with_replacement():
    random.seed(SEED)
    drawn = draw(make_pool(), 10)
    assert len(drawn) == 10
    assert len({id(c) for c in drawn}) < 10


def test_draw_respects_weights():
    random.seed(SEED)
    pool = make_pool()
    n = 200_000
    drawn = draw(pool, n)
    total_weight = sum(c.weight for c in pool)
    hits = {}
    for c in drawn:
        hits[c.card_id] = hits.get(c.card_id, 0) + 1
    for c in pool:
        expected = c.weight / total_weight
        # 5 倍标准差容差：随机抖动不会误报，而权重失效（等权重时单卡约 11%）一定被抓到
        tol = 5 * math.sqrt(expected * (1 - expected) / n)
        assert abs(hits.get(c.card_id, 0) / n - expected) < tol, c.card_name


def test_draw_skips_zero_weight():
    random.seed(SEED)
    pool = make_pool([("甲", 3, 900, 0), ("乙", 1, 300, 100)])
    assert all(c.card_name == "乙" for c in draw(pool, 500))


def test_pity_accumulates_below_threshold():
    pool = make_pool()
    pulled = low_batch(pool, 10)
    drawn, pity, triggered = apply_pity(pulled, top_of(pool), 0, 20)
    assert drawn == pulled
    assert pity == 10
    assert triggered is False


def test_pity_triggers_at_threshold_and_resets():
    pool = make_pool()
    low = next(c for c in pool if c.rarity == 1)
    drawn, pity, triggered = apply_pity([low], top_of(pool), 19, 20)
    assert triggered is True
    assert pity == 0
    assert drawn[0] in top_of(pool)
    assert drawn[0] is not low


def test_pity_forced_card_is_random_within_top_pool():
    random.seed(SEED)
    pool = make_pool()
    top_pool = top_of(pool)
    low = next(c for c in pool if c.rarity == 1)
    seen = {apply_pity([low], top_pool, 19, 20)[0][0].card_id for _ in range(200)}
    assert seen == {c.card_id for c in top_pool}


def test_pity_keeps_residual_after_trigger():
    pool = make_pool()
    pulled = low_batch(pool, 10)
    drawn, pity, triggered = apply_pity(pulled, top_of(pool), 15, 20)
    assert triggered is True
    assert pity == 5  # 第 5 抽触发后归零、其后 5 抽重新累计；接口据此 INCRBY 残留值
    assert drawn[:4] == pulled[:4]
    assert drawn[4] in top_of(pool)
    assert drawn[5:] == pulled[5:]


def test_pity_can_trigger_more_than_once_per_batch():
    pool = make_pool()
    pulled = low_batch(pool, 10)
    drawn, pity, triggered = apply_pity(pulled, top_of(pool), 2, 3)
    assert [i for i, (a, b) in enumerate(zip(pulled, drawn)) if a is not b] == [0, 3, 6, 9]
    assert pity == 0
    assert triggered is True
