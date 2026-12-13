"""Environment configuration. Production settings fail closed at startup."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HIVESCALE_", env_file=ROOT / ".env", extra="ignore")

    env: str = "production"  # development must be chosen explicitly
    database_url: str = ""
    public_url: str = "http://localhost:8000"

    auth_mode: str = "oidc"  # oidc | password. local is the old name of password
    session_hours: int = 12
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""

    mqtt_host: str = "localhost"
    mqtt_port: int = 8883
    mqtt_tls: bool = True
    mqtt_ca_file: str = ""  # empty uses the system trust store
    mqtt_username: str = "svc-worker"
    mqtt_password: str = ""

    default_timezone: str = "Africa/Addis_Ababa"
    telemetry_missing_minutes: int = 5
    alert_max_age_minutes: int = 60
    raw_retention_days: int = 7
    tare_preview_timeout_s: int = 150
    command_timeout_s: int = 60
    command_retry_s: int = 10
    claim_timeout_s: int = 120

    contracts_dir: Path = ROOT / "contracts" / "schemas"
    web_dist: Path = ROOT / "apps" / "web" / "dist"

    @property
    def passwords(self) -> bool:
        """Email and password sign-in, chosen by the owner for the prototype. Production still needs https."""
        return self.auth_mode in ("password", "local")

    @property
    def production(self) -> bool:
        return self.env != "development"

    @property
    def sqlalchemy_url(self) -> str:
        # Render and most hosts hand out postgres:// URLs.
        url = self.database_url
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    def problems(self, component: str) -> list[str]:
        out = []
        if not self.database_url:
            out.append("HIVESCALE_DATABASE_URL is required")
        if component == "api":
            if self.auth_mode not in ("oidc", "password", "local"):
                out.append("HIVESCALE_AUTH_MODE must be oidc or password")
            if self.auth_mode == "oidc" and not (self.oidc_issuer and self.oidc_client_id and self.oidc_client_secret):
                out.append("OIDC issuer, client id and client secret are required when auth mode is oidc")
            if self.production:
                if not self.public_url.startswith("https://"):
                    out.append("HIVESCALE_PUBLIC_URL must use https outside development")
        if component == "worker":
            if not self.mqtt_password:
                out.append("HIVESCALE_MQTT_PASSWORD is required")
            if self.production and not self.mqtt_tls:
                out.append("MQTT without TLS is refused outside development")
        return out

    def require(self, component: str) -> "Settings":
        if found := self.problems(component):
            raise SystemExit(f"HiveScale {component} refused to start:\n - " + "\n - ".join(found))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
