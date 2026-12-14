import hashlib
import json
import random
import secrets
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import get_db
from .gacha import apply_pity, draw
from .models import BattleResult, Card, GachaLog, Season, User, UserCard
from .redis_client import redis_client

app = FastAPI()

PITY_THRESHOLD = 20  # 演示阈值：两次十连内必触发保底
CARDS_CACHE_KEY = "cards:pool:v1"
CARDS_CACHE_TTL = 3600
SCORE_DELTA = 25


class RegisterRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=64)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/register", status_code=201)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    salt = secrets.token_hex(16)
    hashed = salt + "$" + hashlib.sha256((salt + req.password).encode()).hexdigest()
    user = User(username=req.username, password=hashed)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="username taken")
    db.refresh(user)
    redis_client.hset("user:names", user.user_id, user.username)
    return {"user_id": user.user_id, "username": user.username}


class GachaRequest(BaseModel):
    user_id: int
    count: Literal[1, 10]


@app.get("/users/{user_id}")
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    return {
        "user_id": user.user_id,
        "username": user.username,
        "resource": user.resource,
        "pity": int(redis_client.get(f"pity:{user.user_id}") or 0),
        "created_at": user.created_at.isoformat(sep=" ", timespec="seconds"),
    }


@app.post("/gacha")
def gacha(req: GachaRequest, db: Session = Depends(get_db)):
    user = db.get(User, req.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")

    pool = list(db.scalars(select(Card)))
    if not pool:
        raise HTTPException(status_code=500, detail="card pool not seeded")

    # 判定与扣减在同一条 UPDATE 内完成：并发下后来者要么读到扣减后的值，要么 rowcount=0，
    # 不会把陈旧值写回（少扣）；users 行也因此成为事务的第一个锁，避免与后续 INSERT 形成锁环
    deducted = db.execute(
        update(User)
        .where(User.user_id == req.user_id, User.resource >= req.count)
        .values(resource=User.resource - req.count)
    ).rowcount
    if not deducted:
        db.rollback()
        raise HTTPException(status_code=400, detail="insufficient resource")
    # 持行锁期间读回余额：等提交后再读，行锁已释放，可能拿到别的事务写入的值
    resource_left = db.scalar(select(User.resource).where(User.user_id == req.user_id))

    pity_key = f"pity:{user.user_id}"
    pity_before = int(redis_client.get(pity_key) or 0)
    top_pool = [c for c in pool if c.rarity == max(card.rarity for card in pool)]
    drawn, pity, triggered = apply_pity(draw(pool, req.count), top_pool, pity_before, PITY_THRESHOLD)

    for card in drawn:
        db.add(UserCard(user_id=user.user_id, card_id=card.card_id))
        db.add(GachaLog(user_id=user.user_id, card_id=card.card_id))
    db.commit()

    # Redis 写在 DB 提交之后：提交失败时不会留下脏计数
    if triggered:
        redis_client.delete(pity_key)
        delta = pity
    else:
        delta = req.count
    if delta:
        redis_client.incrby(pity_key, delta)

    return {
        "user_id": user.user_id,
        "resource_left": resource_left,
        "pity": pity,
        "cards": [
            {"card_id": c.card_id, "card_name": c.card_name, "rarity": c.rarity} for c in drawn
        ],
    }


@app.get("/cards")
def list_cards(db: Session = Depends(get_db)):
    cached = redis_client.get(CARDS_CACHE_KEY)
    if cached is not None:
        return {"cards": json.loads(cached), "source": "cache"}
    cards = [
        {
            "card_id": c.card_id,
            "card_name": c.card_name,
            "rarity": c.rarity,
            "power": c.power,
            "weight": c.weight,
        }
        for c in db.scalars(select(Card))
    ]
    redis_client.setex(CARDS_CACHE_KEY, CARDS_CACHE_TTL, json.dumps(cards, ensure_ascii=False))
    return {"cards": cards, "source": "db"}


class BattleRequest(BaseModel):
    user_a_id: int
    user_b_id: int
    deck_a: list[int] = Field(min_length=1, max_length=6)
    deck_b: list[int] = Field(min_length=1, max_length=6)


@app.get("/cards/me")
def my_cards(user_id: int, db: Session = Depends(get_db)):
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")
    rows = db.execute(
        select(
            Card.card_id,
            Card.card_name,
            Card.rarity,
            Card.power,
            func.count(UserCard.id).label("count"),
        )
        .join(UserCard, UserCard.card_id == Card.card_id)
        .where(UserCard.user_id == user_id)
        .group_by(Card.card_id, Card.card_name, Card.rarity, Card.power)
    ).all()
    return {
        "cards": [
            {
                "card_id": r.card_id,
                "card_name": r.card_name,
                "rarity": r.rarity,
                "power": r.power,
                "count": r.count,
            }
            for r in rows
        ]
    }


def owned_card_ids(db: Session, user_id: int) -> set[int]:
    return set(db.scalars(select(UserCard.card_id).where(UserCard.user_id == user_id)))


def deck_power(db: Session, deck: list[int]) -> int:
    total = db.scalar(select(func.sum(Card.power)).where(Card.card_id.in_(deck)))
    return int(total or 0)


@app.post("/battle")
def battle(req: BattleRequest, db: Session = Depends(get_db)):
    if req.user_a_id == req.user_b_id:
        raise HTTPException(status_code=400, detail="cannot battle yourself")
    user_a = db.get(User, req.user_a_id)
    user_b = db.get(User, req.user_b_id)
    if user_a is None or user_b is None:
        raise HTTPException(status_code=404, detail="user not found")
    if len(set(req.deck_a)) != len(req.deck_a) or len(set(req.deck_b)) != len(req.deck_b):
        raise HTTPException(status_code=400, detail="duplicate card in deck")
    if not set(req.deck_a) <= owned_card_ids(db, req.user_a_id):
        raise HTTPException(status_code=400, detail="deck_a contains unowned card")
    if not set(req.deck_b) <= owned_card_ids(db, req.user_b_id):
        raise HTTPException(status_code=400, detail="deck_b contains unowned card")
    season = db.scalars(select(Season).where(Season.status == "active")).first()
    if season is None:
        raise HTTPException(status_code=500, detail="no active season")

    score_a = deck_power(db, req.deck_a) * random.uniform(0.9, 1.1)
    score_b = deck_power(db, req.deck_b) * random.uniform(0.9, 1.1)
    if score_a > score_b:
        winner_id, score_delta = req.user_a_id, SCORE_DELTA
    elif score_b > score_a:
        winner_id, score_delta = req.user_b_id, SCORE_DELTA
    else:
        winner_id, score_delta = None, 0

    result = BattleResult(
        season_id=season.season_id,
        user_a_id=req.user_a_id,
        user_b_id=req.user_b_id,
        deck_a=req.deck_a,
        deck_b=req.deck_b,
        winner_id=winner_id,
        score_delta=score_delta,
    )
    db.add(result)
    db.commit()
    db.refresh(result)

    if winner_id is not None:
        redis_client.zincrby(f"season:{season.season_id}:board", SCORE_DELTA, winner_id)

    return {"battle_id": result.battle_id, "winner_id": winner_id, "score_delta": score_delta}


@app.get("/leaderboard")
def leaderboard(db: Session = Depends(get_db), user_id: int | None = None):
    season = db.scalars(select(Season).where(Season.status == "active")).first()
    if season is None:
        raise HTTPException(status_code=500, detail="no active season")
    key = f"season:{season.season_id}:board"
    raw = redis_client.zrevrange(key, 0, 49, withscores=True)
    # HMGET 至少要一个 field，空榜时直接跳过，否则 Redis 报 wrong number of arguments
    names = redis_client.hmget("user:names", [uid for uid, _ in raw]) if raw else []
    top = [
        {"user_id": int(uid), "username": name or f"user:{uid}", "score": int(score)}
        for (uid, score), name in zip(raw, names)
    ]
    my_rank = None
    if user_id is not None:
        rank = redis_client.zrevrank(key, user_id)
        my_rank = rank + 1 if rank is not None else None
    return {"season_id": season.season_id, "top": top, "my_rank": my_rank}


class SeasonResetRequest(BaseModel):
    season_name: str = Field(min_length=1, max_length=64)


@app.post("/seasons/reset", status_code=201)
def reset_season(req: SeasonResetRequest, db: Session = Depends(get_db)):
    old = db.scalars(select(Season).where(Season.status == "active")).first()
    if old is not None:
        old.status = "closed"
    season = Season(season_name=req.season_name)
    db.add(season)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="season_name taken")
    db.refresh(season)

    # Redis 清理同样置于提交之后：提交失败时不能已经把旧榜删掉
    if old is not None:
        redis_client.delete(f"season:{old.season_id}:board")
    for key in redis_client.scan_iter(match="pity:*", count=100):
        redis_client.delete(key)

    return {
        "season_id": season.season_id,
        "season_name": season.season_name,
        "closed_season_id": old.season_id if old is not None else None,
    }


# 静态挂载必须放在所有路由之后，否则 "/" 会吞掉 /health 等 API 路径
app.mount("/", StaticFiles(directory="web", html=True), name="web")
