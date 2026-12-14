from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, JSON, String, func, text
from sqlalchemy.dialects.mysql import TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class User(Base):
    __tablename__ = "users"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password: Mapped[str] = mapped_column(String(128), nullable=False)
    resource: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1000"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    __table_args__ = (Index("uk_username", "username", unique=True),)


class Card(Base):
    __tablename__ = "cards"
    card_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    card_name: Mapped[str] = mapped_column(String(64), nullable=False)
    rarity: Mapped[int] = mapped_column(TINYINT, nullable=False)
    power: Mapped[int] = mapped_column(Integer, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (Index("uk_card_name", "card_name", unique=True),)


class UserCard(Base):
    __tablename__ = "user_cards"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), nullable=False)
    card_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cards.card_id"), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    __table_args__ = (Index("idx_user_card", "user_id", "card_id"),)


class GachaLog(Base):
    __tablename__ = "gacha_logs"
    gacha_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), nullable=False)
    card_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cards.card_id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    __table_args__ = (Index("idx_user_time", "user_id", "created_at"),)


class Season(Base):
    __tablename__ = "seasons"
    season_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    season_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False, server_default=text("'active'"))
    __table_args__ = (Index("uk_season_name", "season_name", unique=True),)


class BattleResult(Base):
    __tablename__ = "battle_results"
    battle_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("seasons.season_id"), nullable=False)
    user_a_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), nullable=False)
    user_b_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), nullable=False)
    deck_a: Mapped[list] = mapped_column(JSON, nullable=False)
    deck_b: Mapped[list] = mapped_column(JSON, nullable=False)
    winner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.user_id"), nullable=True)
    score_delta: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
