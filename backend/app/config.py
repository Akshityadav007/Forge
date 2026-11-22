from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./forge.db"
    forge_data_dir: str = "./forge-data"
    forge_setup_secret: SecretStr = Field(min_length=32)
    forge_token_secret: SecretStr = Field(min_length=32)
    forge_registration_enabled: bool = False
    forge_cors_origins: str = "http://localhost:5173"
    token_ttl_hours: int = Field(default=24, ge=1, le=168)
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    @field_validator("forge_setup_secret", "forge_token_secret")
    @classmethod
    def reject_example_secrets(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value().lower()
        if secret.startswith(("replace-with-", "development-only", "change-me")):
            raise ValueError("replace the example value with a generated secret")
        return value

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.forge_cors_origins.split(",") if origin.strip()]


settings = Settings()
