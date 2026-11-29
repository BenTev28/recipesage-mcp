"""Configuration, loaded from environment variables (and an optional `.env` file).

Every setting is documented in `docs/configuration.md` and `.env.example`. Secret values are
`SecretStr` so they never appear in a repr, a log line or a validation error.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Transport(StrEnum):
    STDIO = "stdio"
    HTTP = "http"


class ConfigError(Exception):
    """Configuration is missing or invalid. The message never contains a setting's value."""


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    # RecipeSage instance
    recipesage_api_url: AnyHttpUrl
    recipesage_web_url: AnyHttpUrl | None = None
    recipesage_recipe_url_template: str = "{web_url}/#/recipe/{id}"

    # Server
    mcp_transport: Transport = Transport.STDIO
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8000, ge=1, le=65535)
    mcp_public_url: AnyHttpUrl | None = None

    # HTTP (multi-user) mode
    token_encryption_key: SecretStr | None = None
    data_dir: str = "./data"
    allowed_emails: Annotated[list[str], NoDecode] = Field(default_factory=list)
    allowed_user_ids: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Feature flags
    enable_write_tools: bool = True
    enable_delete_tools: bool = False

    # stdio (single-user) mode
    recipesage_email: str | None = None
    recipesage_password: SecretStr | None = None
    recipesage_session_token: SecretStr | None = None

    # Operational
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    http_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    @field_validator("allowed_emails", "allowed_user_ids", mode="before")
    @classmethod
    def _csv(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("allowed_emails")
    @classmethod
    def _lower_emails(cls, value: list[str]) -> list[str]:
        return [email.lower() for email in value]

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("recipesage_api_url")
    @classmethod
    def _api_url_shape(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if str(value).rstrip("/").endswith("/compat") or "/compat/" in str(value):
            raise ValueError("must be the API base (ending in /api), without /compat")
        return value

    @field_validator("recipesage_recipe_url_template")
    @classmethod
    def _template_has_id(cls, value: str) -> str:
        if "{id}" not in value:
            raise ValueError("must contain {id}")
        return value

    @model_validator(mode="after")
    def _mode_requirements(self) -> Settings:
        if self.mcp_transport is Transport.STDIO:
            has_token = self.recipesage_session_token is not None
            has_login = self.recipesage_email is not None and self.recipesage_password is not None
            if not (has_token or has_login):
                raise ValueError(
                    "stdio mode needs RECIPESAGE_EMAIL and RECIPESAGE_PASSWORD, or RECIPESAGE_SESSION_TOKEN"
                )
        else:
            missing = [
                name
                for name, value in (
                    ("MCP_PUBLIC_URL", self.mcp_public_url),
                    ("TOKEN_ENCRYPTION_KEY", self.token_encryption_key),
                )
                if value is None
            ]
            if missing:
                raise ValueError(f"http mode needs {', '.join(missing)}")
        return self

    # Derived values

    @property
    def api_base(self) -> str:
        """API base URL without a trailing slash, e.g. `https://recipes.example.com/api`."""
        return str(self.recipesage_api_url).rstrip("/")

    @property
    def web_base(self) -> str | None:
        return str(self.recipesage_web_url).rstrip("/") if self.recipesage_web_url else None

    def recipe_link(self, recipe_id: str) -> str | None:
        """Link to a recipe in the RecipeSage web app, or None when no web URL is configured."""
        if self.web_base is None:
            return None
        return self.recipesage_recipe_url_template.format(web_url=self.web_base, id=recipe_id)


def load_settings(**overrides: object) -> Settings:
    """Load settings, turning validation errors into a `ConfigError` that names fields but never values."""
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_input=False, include_url=False):
            field = ".".join(str(part) for part in error["loc"]) or "configuration"
            problems.append(f"  - {field.upper()}: {error['msg']}")
        raise ConfigError("Invalid configuration:\n" + "\n".join(problems)) from None
