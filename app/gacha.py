import random


def draw(pool, count):
    return random.choices(pool, weights=[c.weight for c in pool], k=count)
