"""Application configuration loaded from environment variables and .env files."""

from pathlib import Path
from typing import Any, Optional

from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILES: tuple[Path, Path] = (
    PROJECT_ROOT / ".env",
    BACKEND_DIR / ".env",
)


class _NonEmptyMergedDotEnvSource(PydanticBaseSettingsSource):
    """Loads multiple .env files in order without letting blank values overwrite valid ones."""

    def __init__(self, settings_cls: type[BaseSettings], env_files: Any) -> None:
        super().__init__(settings_cls)
        self._data: dict[str, str] = {}
        if not env_files:
            return
        paths = env_files if isinstance(env_files, (list, tuple)) else [env_files]
        for raw_path in paths:
            path = Path(raw_path)
            if not path.is_file():
                continue
            parsed = dotenv_values(path, encoding="utf-8")
            for key, value in parsed.items():
                if key is None or value is None:
                    continue
                if value.strip() == "":
                    # Never overwrite an already populated value with an empty placeholder.
                    continue
                self._data[key] = value

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        lookup_name = field.alias or field_name
        if lookup_name in self._data:
            return self._data[lookup_name], lookup_name, False
        if field_name in self._data:
            return self._data[field_name], field_name, False
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for field_name, field in self.settings_cls.model_fields.items():
            val, key, value_is_complex = self.get_field_value(field, field_name)
            if val is not None:
                result[key] = self.prepare_field_value(field_name, field, val, value_is_complex)
        return result


class Settings(BaseSettings):
    """Runtime settings for the backend service."""

    model_config = SettingsConfigDict(
        env_file=DEFAULT_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    neo4j_uri: str = Field(default="", alias="NEO4J_URI")
    neo4j_username: str = Field(default="", alias="NEO4J_USERNAME")
    neo4j_password: SecretStr = Field(default=SecretStr(""), alias="NEO4J_PASSWORD")
    neo4j_database: Optional[str] = Field(default=None, alias="NEO4J_DATABASE")

    # Dedicated read-only credentials are preferred when configured.
    neo4j_readonly_username: str = Field(default="", alias="NEO4J_READONLY_USERNAME")
    neo4j_readonly_password: SecretStr = Field(
        default=SecretStr(""), alias="NEO4J_READONLY_PASSWORD"
    )

    query_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0, alias="QUERY_TIMEOUT_SECONDS")
    max_query_limit: int = Field(default=100, ge=1, le=500, alias="MAX_QUERY_LIMIT")
    gemini_api_key: SecretStr = Field(default=SecretStr(""), alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", min_length=1, alias="GEMINI_MODEL")
    gemini_timeout_seconds: float = Field(
        default=12.0, ge=1.0, le=60.0, alias="GEMINI_TIMEOUT_SECONDS"
    )
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="CORS_ORIGINS",
    )

    @field_validator("neo4j_database", mode="before")
    @classmethod
    def normalize_optional_database(cls, value: Any) -> Optional[str]:
        """Convert blank database names to None so Neo4j/AuraDB uses its default database."""
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("gemini_model")
    @classmethod
    def normalize_gemini_model(cls, value: str) -> str:
        """Trim a configured Gemini model name and reject blank values."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("GEMINI_MODEL cannot be blank.")
        return cleaned

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        env_file = getattr(dotenv_settings, "env_file", None)
        merged_dotenv = _NonEmptyMergedDotEnvSource(settings_cls, env_file)
        return init_settings, env_settings, merged_dotenv, file_secret_settings

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def has_readonly_credentials(self) -> bool:
        """Return True when dedicated read-only Neo4j credentials are configured."""
        return bool(
            self.neo4j_readonly_username.strip()
            and self.neo4j_readonly_password.get_secret_value()
        )

    def has_primary_credentials(self) -> bool:
        """Return True when primary Neo4j credentials are configured."""
        return bool(
            self.neo4j_uri.strip()
            and self.neo4j_username.strip()
            and self.neo4j_password.get_secret_value()
        )

    def resolve_effective_auth(self) -> Optional[tuple[str, str, bool]]:
        """Return (username, password, is_dedicated_readonly) or None if unconfigured."""
        if not self.neo4j_uri.strip():
            return None
        if self.has_readonly_credentials():
            return (
                self.neo4j_readonly_username.strip(),
                self.neo4j_readonly_password.get_secret_value(),
                True,
            )
        if self.has_primary_credentials():
            return (
                self.neo4j_username.strip(),
                self.neo4j_password.get_secret_value(),
                False,
            )
        return None
