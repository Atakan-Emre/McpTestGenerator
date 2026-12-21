"""
Runtime configuration.

Everything an organisation needs to change in order to run QA-MCP against its
own Jira/Xray tenant, SonarQube and QA standard is settable from the environment.
Nothing here is read at import time by the tools themselves: they take a
``Settings`` instance, so tests and multi-tenant callers can build their own.

Precedence is the usual pydantic-settings order: explicit constructor argument,
then environment variable, then ``.env``, then the default below.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
AuthMode = Literal["none", "token", "basic"]
Deployment = Literal["cloud", "server"]

# Xray Cloud serves its own API from a dedicated host, separate from Jira.
DEFAULT_XRAY_CLOUD_URL = "https://xray.cloud.getxray.app"


class XraySettings(BaseSettings):
    """Connection details for a Jira/Xray tenant.

    Credentials are ``SecretStr`` so they do not leak into logs, tracebacks or
    ``model_dump()`` output. Nothing connects anywhere unless ``enabled`` is
    true and the connection actually validates.
    """

    model_config = SettingsConfigDict(
        env_prefix="QA_MCP_XRAY_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    enabled: bool = Field(
        False,
        description="Allow QA-MCP to contact Jira/Xray. Off by default.",
    )
    deployment: Deployment = Field(
        "cloud",
        description=(
            "'cloud' for Jira Cloud + Xray Cloud, 'server' for Jira Server/Data Center. "
            "The two host Xray behind completely different APIs."
        ),
    )
    base_url: str | None = Field(
        None,
        description="Jira base URL, e.g. https://acme.atlassian.net",
    )
    auth_mode: AuthMode = Field(
        "token",
        description="'token' for a bearer/PAT, 'basic' for email + API token",
    )
    email: str | None = Field(
        None,
        description="Account email; required for Jira Cloud basic auth",
    )
    api_token: SecretStr | None = Field(
        None,
        description="API token or personal access token",
    )
    project_key: str | None = Field(
        None,
        description="Default Jira project key, e.g. QA",
    )
    test_issue_type: str = Field("Test", description="Issue type used for Xray tests")
    api_version: Literal["2", "3"] = Field(
        "3",
        description="Jira REST API version: '3' for Cloud, '2' for Server/Data Center",
    )
    timeout_seconds: float = Field(30.0, gt=0, le=300)
    verify_tls: bool = Field(True, description="Disable only for an internal CA in testing")
    max_retries: int = Field(2, ge=0, le=10)

    # Xray Cloud authenticates with an Xray API Key - a client id and secret
    # created in Xray's own Global Settings. It is NOT the Jira API token, and
    # one cannot be used in place of the other.
    cloud_base_url: str = Field(
        DEFAULT_XRAY_CLOUD_URL,
        description="Xray Cloud API host",
    )
    client_id: str | None = Field(
        None,
        description="Xray Cloud API Key client id (Xray Global Settings -> API Keys)",
    )
    client_secret: SecretStr | None = Field(
        None,
        description="Xray Cloud API Key client secret",
    )

    # Xray custom field ids differ per tenant, so they cannot be hardcoded.
    # Supplied as QA_MCP_XRAY_CUSTOM_FIELDS='{"risk_level": "customfield_10001"}'
    custom_fields: dict[str, str] = Field(
        default_factory=dict,
        description="QA-MCP field name -> Jira custom field id",
    )

    @field_validator("base_url", "cloud_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @model_validator(mode="after")
    def _check_credentials(self) -> XraySettings:
        """A tenant that is switched on must be fully specified.

        Failing here, at startup, is far kinder than failing on the first tool
        call with a 401 the user has to decode.
        """
        if not self.enabled:
            return self

        missing: list[str] = []
        if not self.base_url:
            missing.append("QA_MCP_XRAY_BASE_URL")
        if not self.api_token:
            missing.append("QA_MCP_XRAY_API_TOKEN")
        if self.auth_mode == "basic" and not self.email:
            missing.append("QA_MCP_XRAY_EMAIL")

        if missing:
            raise ValueError(
                "QA_MCP_XRAY_ENABLED is true but "
                f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set. "
                "Set them, or leave QA_MCP_XRAY_ENABLED unset to run QA-MCP offline."
            )
        return self

    @property
    def is_cloud(self) -> bool:
        return self.deployment == "cloud"

    @property
    def has_xray_api(self) -> bool:
        """Whether Xray-specific operations (test steps) are reachable.

        On Server/Data Center the Jira credentials also reach Xray's endpoints.
        On Cloud, Xray is a separate service behind its own API key, so Jira
        credentials alone are not enough.
        """
        if not self.is_configured:
            return False
        if self.is_cloud:
            return bool(self.client_id and self.client_secret)
        return True

    @property
    def missing_xray_api_settings(self) -> list[str]:
        """Which variables would enable Xray-specific operations."""
        if not self.is_cloud or self.has_xray_api:
            return []
        missing = []
        if not self.client_id:
            missing.append("QA_MCP_XRAY_CLIENT_ID")
        if not self.client_secret:
            missing.append("QA_MCP_XRAY_CLIENT_SECRET")
        return missing

    @property
    def is_configured(self) -> bool:
        """True when the tenant is switched on and usable."""
        return bool(self.enabled and self.base_url and self.api_token)


class SonarSettings(BaseSettings):
    """Connection details for a SonarQube instance. Read-only.

    Same contract as ``XraySettings``: off by default, secrets held as
    ``SecretStr``, and an incomplete configuration fails at startup.
    """

    model_config = SettingsConfigDict(
        env_prefix="QA_MCP_SONAR_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    enabled: bool = Field(
        False,
        description="Allow QA-MCP to read from SonarQube. Off by default.",
    )
    deployment: Deployment = Field(
        "server",
        description="'server' for SonarQube Server/Community Build, 'cloud' for SonarQube Cloud",
    )
    base_url: str | None = Field(
        None,
        description="e.g. https://sonar.acme.com or https://sonarcloud.io",
    )
    token: SecretStr | None = Field(
        None,
        description="User token; an analysis token cannot read results",
    )
    project_key: str | None = Field(None, description="Default SonarQube project key")
    timeout_seconds: float = Field(30.0, gt=0, le=300)
    verify_tls: bool = Field(True, description="Disable only for an internal CA in testing")
    max_retries: int = Field(2, ge=0, le=10)

    @field_validator("base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @model_validator(mode="after")
    def _check_credentials(self) -> SonarSettings:
        if not self.enabled:
            return self

        missing: list[str] = []
        if not self.base_url:
            missing.append("QA_MCP_SONAR_BASE_URL")
        if not self.token:
            missing.append("QA_MCP_SONAR_TOKEN")

        if missing:
            raise ValueError(
                "QA_MCP_SONAR_ENABLED is true but "
                f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set. "
                "Set them, or leave QA_MCP_SONAR_ENABLED unset."
            )
        return self

    @property
    def is_cloud(self) -> bool:
        return self.deployment == "cloud"

    @property
    def is_configured(self) -> bool:
        """True when the instance is switched on and usable."""
        return bool(self.enabled and self.base_url and self.token)


class BrowserStackSettings(BaseSettings):
    """Credentials for reading BrowserStack results. Read-only, off by default."""

    model_config = SettingsConfigDict(
        env_prefix="QA_MCP_BROWSERSTACK_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    enabled: bool = Field(
        False,
        description="Allow QA-MCP to read from BrowserStack. Off by default.",
    )
    username: str | None = Field(None, description="Automation username from account settings")
    access_key: SecretStr | None = Field(None, description="Access key from account settings")
    region: Literal["us", "eu", "uk", "in", "au"] = Field(
        "us", description="Where the account keeps its data; 'us' is the default grid"
    )
    timeout_seconds: float = Field(30.0, gt=0, le=300)
    verify_tls: bool = Field(True, description="Disable only for an internal CA in testing")
    max_retries: int = Field(2, ge=0, le=10)

    @model_validator(mode="after")
    def _check_credentials(self) -> BrowserStackSettings:
        if not self.enabled:
            return self
        missing = [
            name
            for name, value in (
                ("QA_MCP_BROWSERSTACK_USERNAME", self.username),
                ("QA_MCP_BROWSERSTACK_ACCESS_KEY", self.access_key),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "QA_MCP_BROWSERSTACK_ENABLED is true but "
                f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set. "
                "Set them, or leave QA_MCP_BROWSERSTACK_ENABLED unset."
            )
        return self

    @property
    def is_configured(self) -> bool:
        """True when the account is switched on and usable."""
        return bool(self.enabled and self.username and self.access_key)


class LintSettings(BaseSettings):
    """Thresholds an organisation may want to hold itself to.

    The defaults reproduce the shipped QA-MCP standard; raising
    ``minimum_score`` is how a team tightens its own quality gate.
    """

    model_config = SettingsConfigDict(
        env_prefix="QA_MCP_LINT_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    minimum_score: int = Field(60, ge=0, le=100, description="Score required to pass")
    strict_minimum_score: int = Field(
        75, ge=0, le=100, description="Score required to pass in strict mode"
    )
    max_steps: int = Field(15, ge=1, le=100, description="Steps beyond which a case is flagged")
    disabled_rules: set[str] = Field(
        default_factory=set,
        description="Rule ids to skip, e.g. QA_MCP_LINT_DISABLED_RULES='[\"tags.recommended\"]'",
    )

    @model_validator(mode="after")
    def _strict_is_not_looser(self) -> LintSettings:
        """Strict mode must be at least as strict as the normal gate.

        Raising only the base threshold is the common case and should just
        work, so an unset strict threshold follows it up. Two thresholds that
        were both set and still contradict each other is a real mistake.
        """
        if self.strict_minimum_score >= self.minimum_score:
            return self

        if "strict_minimum_score" not in self.model_fields_set:
            self.strict_minimum_score = self.minimum_score
            return self

        raise ValueError(
            f"QA_MCP_LINT_STRICT_MINIMUM_SCORE ({self.strict_minimum_score}) is below "
            f"QA_MCP_LINT_MINIMUM_SCORE ({self.minimum_score}); strict mode cannot be looser"
        )


class Settings(BaseSettings):
    """Top-level runtime configuration."""

    model_config = SettingsConfigDict(
        env_prefix="QA_MCP_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )

    # The unprefixed spellings are what QA-MCP 1.x read. Accepting them keeps an
    # existing docker-compose or client config working instead of
    # silently ignoring it; the prefixed names are the documented ones.
    log_level: LogLevel = Field(
        "INFO",
        validation_alias=AliasChoices("QA_MCP_LOG_LEVEL", "LOG_LEVEL"),
    )
    audit_log_enabled: bool = Field(
        True,
        description="Log every tool invocation",
        validation_alias=AliasChoices("QA_MCP_AUDIT_LOG_ENABLED", "AUDIT_LOG_ENABLED"),
    )

    enable_write_tools: bool = Field(
        False,
        description=(
            "Expose tools that create or modify issues in Jira/Xray. "
            "Requires a configured Xray tenant."
        ),
        validation_alias=AliasChoices("QA_MCP_ENABLE_WRITE_TOOLS", "ENABLE_WRITE_TOOLS"),
    )

    legacy_tool_aliases: bool = Field(
        False,
        description=(
            "Also publish the pre-1.0.3 dotted tool names (testcase.lint, ...). "
            "Off by default; they double the tool list."
        ),
    )

    workspace_dir: Path | None = Field(
        None,
        description=(
            "Directory tools may read reports and OpenAPI documents from. "
            "Unset means no file access."
        ),
    )

    lint: LintSettings = Field(default_factory=LintSettings)
    xray: XraySettings = Field(default_factory=XraySettings)
    sonar: SonarSettings = Field(default_factory=SonarSettings)
    browserstack: BrowserStackSettings = Field(default_factory=BrowserStackSettings)

    @field_validator("workspace_dir", mode="before")
    @classmethod
    def _blank_workspace_is_unset(cls, value: Any) -> Any:
        """Path("") is the current directory, which nobody chose to expose."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("workspace_dir")
    @classmethod
    def _workspace_exists(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_dir():
            raise ValueError(f"QA_MCP_WORKSPACE_DIR is not a directory: {value}")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _write_tools_need_a_tenant(self) -> Settings:
        """Refuse a configuration that promises writes it cannot perform."""
        if self.enable_write_tools and not self.xray.is_configured:
            raise ValueError(
                "QA_MCP_ENABLE_WRITE_TOOLS is true but no Xray tenant is configured. "
                "Set QA_MCP_XRAY_ENABLED=true along with QA_MCP_XRAY_BASE_URL and "
                "QA_MCP_XRAY_API_TOKEN, or turn write tools off."
            )
        return self

    def describe(self) -> dict[str, Any]:
        """A redacted summary, safe to log at startup."""
        return {
            "log_level": self.log_level,
            "audit_log_enabled": self.audit_log_enabled,
            "write_tools_enabled": self.enable_write_tools,
            "legacy_tool_aliases": self.legacy_tool_aliases,
            "workspace_dir": str(self.workspace_dir) if self.workspace_dir else None,
            "lint": {
                "minimum_score": self.lint.minimum_score,
                "strict_minimum_score": self.lint.strict_minimum_score,
                "max_steps": self.lint.max_steps,
                "disabled_rules": sorted(self.lint.disabled_rules),
            },
            "xray": {
                "enabled": self.xray.enabled,
                "configured": self.xray.is_configured,
                "base_url": self.xray.base_url,
                "auth_mode": self.xray.auth_mode,
                "deployment": self.xray.deployment,
                "xray_api_available": self.xray.has_xray_api,
                "project_key": self.xray.project_key,
                "api_version": self.xray.api_version,
                "custom_fields": sorted(self.xray.custom_fields),
                # Deliberately never the token itself.
                "credentials": "set" if self.xray.api_token else "unset",
                "xray_api_key": "set" if self.xray.client_secret else "unset",
            },
            "sonar": {
                "enabled": self.sonar.enabled,
                "configured": self.sonar.is_configured,
                "base_url": self.sonar.base_url,
                "deployment": self.sonar.deployment,
                "project_key": self.sonar.project_key,
                "credentials": "set" if self.sonar.token else "unset",
            },
            "browserstack": {
                "enabled": self.browserstack.enabled,
                "configured": self.browserstack.is_configured,
                "region": self.browserstack.region,
                "credentials": "set" if self.browserstack.access_key else "unset",
            },
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()


def reload_settings() -> Settings:
    """Re-read the environment. Intended for tests and for `.env` reloads."""
    get_settings.cache_clear()
    return get_settings()
