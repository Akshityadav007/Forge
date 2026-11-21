from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./forge.db"
    redis_url: str = "redis://localhost:6379/0"
    forge_data_dir: str = "./forge-data"
    forge_setup_secret: str = "development-only-change-me"
    forge_token_secret: str = "development-only-change-this-secret-32-bytes"
    forge_registration_enabled: bool = False
    forge_cors_origins: str = "http://localhost:5173"
    token_ttl_hours: int = 24
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.forge_cors_origins.split(",") if origin.strip()]


settings = Settings()
