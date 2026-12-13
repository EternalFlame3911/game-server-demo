import os

import redis
from dotenv import load_dotenv
from redis.backoff import ExponentialBackoff
from redis.retry import Retry

load_dotenv()

redis_client = redis.Redis(
    host=os.environ["REDIS_HOST"],
    port=int(os.environ["REDIS_PORT"]),
    password=os.environ["REDIS_PASSWORD"],
    db=int(os.environ.get("REDIS_DB", "0")),
    decode_responses=True,
    socket_connect_timeout=3,
    socket_timeout=3,
    socket_keepalive=True,
    # 等价于 SQLAlchemy 的 pool_pre_ping：WSL VM 空闲重启后，池里的死连接不会直接抛给调用方
    health_check_interval=30,
    retry=Retry(ExponentialBackoff(cap=0.5, base=0.05), retries=3),
    retry_on_error=[redis.exceptions.ConnectionError, redis.exceptions.TimeoutError],
)
