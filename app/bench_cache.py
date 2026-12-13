import json
import statistics
import time

import httpx
from sqlalchemy import select

from .db import SessionLocal
from .models import Card
from .redis_client import redis_client

CARDS_CACHE_KEY = "cards:pool:v1"
BASE = "http://127.0.0.1:8000"
DATA_ROUNDS = 200
HTTP_ROUNDS = 20


def report(label, samples):
    ordered = sorted(samples)
    p95 = ordered[int(len(ordered) * 0.95) - 1]
    print(
        f"{label:28} avg={statistics.mean(samples):7.3f}ms "
        f"p50={statistics.median(samples):7.3f}ms p95={p95:7.3f}ms"
    )


def get_json(client, path):
    r = client.get(path)
    if r.status_code != 200:
        raise SystemExit(f"GET {path} -> {r.status_code} {r.text[:300]}")
    try:
        return r.json()
    except json.JSONDecodeError:
        raise SystemExit(f"GET {path} -> {r.status_code} 非 JSON 响应：{r.text[:300]!r}")


def timed(fn, rounds):
    samples = []
    for _ in range(rounds):
        t = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t) * 1000)
    return samples


def db_read():
    with SessionLocal() as db:
        return db.scalars(select(Card)).all()


def redis_read():
    return json.loads(redis_client.get(CARDS_CACHE_KEY))


def main():
    with httpx.Client(base_url=BASE, timeout=5, trust_env=False) as client:
        get_json(client, "/health")
        get_json(client, "/cards")  # 确保 cards:pool:v1 已回填，否则数据层对比无 key 可读

        print(f"== 数据访问层，各 {DATA_ROUNDS} 次 ==")
        s_db = timed(db_read, DATA_ROUNDS)
        s_redis = timed(redis_read, DATA_ROUNDS)
        report("MySQL SELECT cards", s_db)
        report("Redis GET + json.loads", s_redis)
        print(f"speedup(avg) = {statistics.mean(s_db) / statistics.mean(s_redis):.1f}x\n")

        print(f"== HTTP /cards，各 {HTTP_ROUNDS} 次 ==")
        miss, miss_sources = [], set()
        for _ in range(HTTP_ROUNDS):
            redis_client.delete(CARDS_CACHE_KEY)  # DEL 在计时区外
            t = time.perf_counter()
            body = get_json(client, "/cards")
            miss.append((time.perf_counter() - t) * 1000)
            miss_sources.add(body["source"])

        get_json(client, "/cards")
        hit, hit_sources = [], set()
        for _ in range(HTTP_ROUNDS):
            t = time.perf_counter()
            body = get_json(client, "/cards")
            hit.append((time.perf_counter() - t) * 1000)
            hit_sources.add(body["source"])

        report(f"未命中 source={miss_sources}", miss)
        report(f"命中   source={hit_sources}", hit)
        print(f"speedup(avg) = {statistics.mean(miss) / statistics.mean(hit):.2f}x")


if __name__ == "__main__":
    main()
