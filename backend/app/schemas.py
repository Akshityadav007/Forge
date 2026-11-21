import re
from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=39)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("username")
    @classmethod
    def valid_username(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", value):
            raise ValueError("Use letters, numbers, and internal hyphens")
        return value.lower()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("Enter a valid email address")
        return value


class ProfileUpdate(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("Enter a valid email address")
        return value


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=128)


class Login(BaseModel):
    username: str
    password: str


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(default_factory=lambda: ["repo:read"])
    expires_in_days: int | None = Field(default=90, ge=1, le=365)

    @field_validator("scopes")
    @classmethod
    def valid_scopes(cls, value: list[str]) -> list[str]:
        allowed = {"repo:read", "repo:write"}
        if not value or any(scope not in allowed for scope in value):
            raise ValueError("Scopes must include repo:read and/or repo:write")
        return sorted(set(value))


class PullRequestCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=20_000)
    source_branch: str = Field(min_length=1, max_length=255)
    target_branch: str = Field(min_length=1, max_length=255)


class PullRequestCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)


class PullRequestReviewCreate(BaseModel):
    state: str
    body: str = Field(default="", max_length=20_000)

    @field_validator("state")
    @classmethod
    def valid_review_state(cls, value: str) -> str:
        if value not in {"approved", "changes_requested", "commented"}:
            raise ValueError("Review state must be approved, changes_requested, or commented")
        return value


class RepoCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    description: str = Field(default="", max_length=500)
    visibility: str = "private"
    initialize_readme: bool = True

    @field_validator("visibility")
    @classmethod
    def valid_visibility(cls, value: str) -> str:
        if value not in {"private", "public"}:
            raise ValueError("Visibility must be private or public")
        return value


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    is_admin: bool
    model_config = ConfigDict(from_attributes=True)


class RepoOut(BaseModel):
    id: int
    owner_id: int
    name: str
    description: str
    visibility: str
    default_branch: str
    archived: bool
    created_at: str
    model_config = ConfigDict(from_attributes=True)
