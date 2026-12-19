import functools
from typing import Self, final

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"
    debug: bool = False
    docs_url: str | None = "/docs"
    openapi_url: str | None = "/openapi.json"


class MaterialsStorageSettings(BaseModel):
    base_url: str = "http://materials-storage:8000"
    bearer_token: SecretStr = SecretStr("")
    webhook_secret: SecretStr = SecretStr("")
    connect_timeout: float = Field(default=2.0, gt=0)
    sock_read_timeout: float = Field(default=5.0, gt=0)
    total_timeout: float = Field(default=8.0, gt=0)
    connection_limit: int = Field(default=100, ge=1)
    connection_limit_per_host: int = Field(default=20, ge=0)


class IntegrationRequestsSettings(BaseModel):
    poll_interval_seconds: float = Field(default=1.0, gt=0)
    max_concurrency: int = Field(default=10, ge=1)
    max_attempts: int = Field(default=5, ge=1)
    retry_base_delay_seconds: float = Field(default=1.0, gt=0)
    retry_max_delay_seconds: float = Field(default=60.0, gt=0)
    retry_jitter_ratio: float = Field(default=0.2, ge=0, le=1)
    processing_lease_seconds: float = Field(default=30.0, gt=0)
    circuit_breaker_window_size: int = Field(default=50, ge=1)
    circuit_breaker_minimum_requests: int = Field(default=10, ge=1)
    circuit_breaker_error_threshold: float = Field(default=0.5, gt=0, le=1)
    circuit_breaker_open_seconds: float = Field(default=15.0, gt=0)
    circuit_breaker_half_open_max_probes: int = Field(default=2, ge=1)
    bulkhead_default_limit: int = Field(default=10, ge=1)
    bulkhead_limits: dict[str, int] = Field(
        default_factory=lambda: {"materials_storage": 10}
    )


@final
class Settings(BaseSettings):
    app: AppSettings
    database_url: str
    redis_url: str
    max_page_size: int = 100
    jwt_secret: SecretStr = Field(min_length=32)

    materials_storage: MaterialsStorageSettings = Field(
        default_factory=MaterialsStorageSettings
    )
    integration_requests: IntegrationRequestsSettings = Field(
        default_factory=IntegrationRequestsSettings
    )
    artifacts_storage_webhook_secret: SecretStr = SecretStr("")
    webhook_timestamp_tolerance_seconds: int = Field(default=300, ge=0)

    rate_limit_requests: int = Field(default=100, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )

    @model_validator(mode="after")
    def validate_integration_request_settings(self) -> Self:
        if (
            self.integration_requests.retry_max_delay_seconds
            < self.integration_requests.retry_base_delay_seconds
        ):
            raise ValueError("retry max delay must be at least the base delay")
        if (
            self.integration_requests.processing_lease_seconds
            <= self.materials_storage.total_timeout
        ):
            raise ValueError(
                "integration request lease must exceed Materials Storage total timeout"
            )
        if (
            self.integration_requests.circuit_breaker_minimum_requests
            > self.integration_requests.circuit_breaker_window_size
        ):
            raise ValueError(
                "circuit breaker minimum requests must fit within its window"
            )
        if any(
            limit < 1 for limit in self.integration_requests.bulkhead_limits.values()
        ):
            raise ValueError("bulkhead limits must be at least one")
        return self


@functools.lru_cache
def get_settings() -> Settings:
    return Settings(app=AppSettings())
