from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://store:store@localhost:5432/store"
    redis_url: str = "redis://localhost:6379/0"
    cache_enabled: bool = True
    cache_ttl_seconds: int = 60
    db_pool_size: int = 10
    slow_query_ms: float = 200


@lru_cache
def get_settings() -> Settings:
    return Settings()
