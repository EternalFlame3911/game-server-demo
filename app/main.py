import hashlib
import secrets

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import get_db
from .models import User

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


# 静态挂载必须放在所有路由之后，否则 "/" 会吞掉 /health 等 API 路径
app.mount("/", StaticFiles(directory="web", html=True), name="web")
