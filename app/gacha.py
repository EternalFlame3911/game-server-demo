import random


def draw(pool, count):
    return random.choices(pool, weights=[c.weight for c in pool], k=count)


def apply_pity(pulled, top_pool, pity, threshold):
    drawn = []
    triggered = False
    for card in pulled:
        pity += 1
        if pity >= threshold:
            card = random.choice(top_pool)
            triggered = True
            pity = 0
        drawn.append(card)
    return drawn, pity, triggered
