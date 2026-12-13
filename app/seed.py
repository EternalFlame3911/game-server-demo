from sqlalchemy import select

from .db import SessionLocal
from .models import Card, Season

# card_name, rarity, power, weight；权重合计 1000，便于口算概率
CARDS = [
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


def main():
    with SessionLocal() as db:
        if db.scalars(select(Card)).first() is None:
            db.add_all([Card(card_name=n, rarity=r, power=p, weight=w) for n, r, p, w in CARDS])
            print(f"cards seeded: {len(CARDS)}")
        else:
            print("cards already seeded, skip")
        if db.scalars(select(Season)).first() is None:
            db.add(Season(season_name="S1"))
            print("season seeded: S1")
        db.commit()
        print("weight total:", sum(w for *_, w in CARDS))


if __name__ == "__main__":
    main()
