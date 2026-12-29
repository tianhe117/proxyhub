import ipaddress
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Problem(Exception):
    """Only pass public, credential-free messages and details here."""

    def __init__(self, message, status=422, code="invalid_field", **details):
        self.status = status
        self.body = dict(status="failed", code=code, message=message, saved=False, **details)
        super().__init__(message)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Web(Model):
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def valid_host(cls, host):
        ipaddress.ip_address(host)
        return host


class Supervisor(Model):
    interval: int = Field(default=15, gt=0)


class Config(Model):
    web: Web = Web()
    supervisor: Supervisor = Supervisor()


class Health(Model):
    url: str = "https://www.gstatic.com/generate_204"
    timeout: int = Field(default=5, ge=1, le=30)
    expected_status: int = Field(default=204, ge=100, le=599)
    current_interval: int = Field(default=15, ge=10, le=3600)
    standby_interval: int = Field(default=60, ge=10, le=3600)
    ungrouped_interval: int = Field(default=300, ge=10, le=3600)
    failure_threshold: int = Field(default=3, ge=1, le=10)
    max_concurrency: int = Field(default=10, gt=0)

    @field_validator("url")
    @classmethod
    def valid_url(cls, url):
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username is not None
            or u.port == 0
            or any(c.isspace() or ord(c) < 32 for c in url)
            or "\\" in url
        ):
            raise ValueError
        u.hostname.encode("idna")
        return url

    def basis(self):
        return self.url, self.timeout, self.expected_status


class Login(Model):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class Account(Model):
    username: str = Field(min_length=1, pattern=r"\S")
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=1)
    confirm_password: str = Field(min_length=1)
