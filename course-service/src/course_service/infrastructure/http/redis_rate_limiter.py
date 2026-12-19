from redis.asyncio import Redis


class RedisRateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def increment(self, key: str, ttl: int) -> int:
        async with self._redis.pipeline(transaction=True) as pipe:
            await pipe.incr(key)
            await pipe.expire(key, ttl)
            results = await pipe.execute()

        return int(results[0])
