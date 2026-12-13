import hashlib
import secrets
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import get_db
from .gacha import draw
from .models import Card, GachaLog, User, UserCard

app = FastAPI()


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
    return {"user_id": user.user_id, "username": user.username}


class GachaRequest(BaseModel):
    user_id: int
    count: Literal[1, 10]


@app.post("/gacha")
def gacha(req: GachaRequest, db: Session = Depends(get_db)):
    user = db.get(User, req.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    if user.resource < req.count:
        raise HTTPException(status_code=400, detail="insufficient resource")

    pool = list(db.scalars(select(Card)))
    if not pool:
        raise HTTPException(status_code=500, detail="card pool not seeded")

    drawn = draw(pool, req.count)
    user.resource -= req.count
    for card in drawn:
        db.add(UserCard(user_id=user.user_id, card_id=card.card_id))
        db.add(GachaLog(user_id=user.user_id, card_id=card.card_id))
    db.commit()

    return {
        "user_id": user.user_id,
        "resource_left": user.resource,
        "cards": [
            {"card_id": c.card_id, "card_name": c.card_name, "rarity": c.rarity} for c in drawn
        ],
    }


# 静态挂载必须放在所有路由之后，否则 "/" 会吞掉 /health 等 API 路径
app.mount("/", StaticFiles(directory="web", html=True), name="web")
