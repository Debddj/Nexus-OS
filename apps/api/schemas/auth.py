"""Pydantic v2 schemas for Nexus OS authentication and sessions."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=512)


class UserProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    display_name: str | None = None
    role: str = "admin"
    is_active: bool = True
    created_at: datetime | None = None


class LoginResponse(BaseModel):
    authenticated: bool = True
    user: UserProfile
    expires_at: datetime


class AuthMeResponse(BaseModel):
    authenticated: bool = True
    user: UserProfile
    session_id: str
    expires_at: datetime


class LogoutResponse(BaseModel):
    logged_out: bool = True
