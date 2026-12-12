"""Pydantic models for Feedly API objects."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    """Shared config: allow extra fields so we never break on new API fields."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class TokenResponse(_Base):
    access_token: str = Field(alias="access_token")
    refresh_token: str | None = Field(default=None, alias="refresh_token")
    expires_in: int | None = Field(default=None, alias="expires_in")
    token_type: str | None = Field(default=None, alias="token_type")
    user_id: str | None = Field(default=None, alias="id")


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------

class Profile(_Base):
    id: str
    email: str | None = None
    given_name: str | None = Field(default=None, alias="givenName")
    family_name: str | None = Field(default=None, alias="familyName")
    picture: str | None = None
    locale: str | None = None
    gender: str | None = None
    wave: str | None = None
    reader: str | None = None
    twitter: str | None = None
    facebook: str | None = None
    login: str | None = None


# ---------------------------------------------------------------------------
# Feeds
# ---------------------------------------------------------------------------

class Feed(_Base):
    id: str
    feed_id: str | None = Field(default=None, alias="feedId")
    title: str | None = None
    website: str | None = None
    subscribers: int | None = None
    velocity: float | None = None
    description: str | None = None
    language: str | None = None
    topics: list[str] | None = None
    icon_url: str | None = Field(default=None, alias="iconUrl")
    visual_url: str | None = Field(default=None, alias="visualUrl")
    logo: str | None = None
    content_type: str | None = Field(default=None, alias="contentType")
    partial: bool | None = None
    state: str | None = None


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

class Category(_Base):
    id: str
    label: str | None = None


# ---------------------------------------------------------------------------
# Tags (Boards)
# ---------------------------------------------------------------------------

class Tag(_Base):
    id: str
    label: str | None = None
    description: str | None = None


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------

class Subscription(_Base):
    id: str
    feed_id: str | None = Field(default=None, alias="feedId")
    title: str | None = None
    website: str | None = None
    categories: list[Category] | None = None
    subscribers: int | None = None
    velocity: float | None = None
    updated: int | None = None
    icon_url: str | None = Field(default=None, alias="iconUrl")
    visual_url: str | None = Field(default=None, alias="visualUrl")


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------

class Collection(_Base):
    id: str
    label: str | None = None
    feeds: list[Feed] | None = None


# ---------------------------------------------------------------------------
# Entries (Articles)
# ---------------------------------------------------------------------------

class Origin(_Base):
    stream_id: str | None = Field(default=None, alias="streamId")
    title: str | None = None
    html_url: str | None = Field(default=None, alias="htmlUrl")


class Content(_Base):
    content: str | None = None
    direction: str | None = None


class Link(_Base):
    href: str | None = None
    type: str | None = None


class Visual(_Base):
    url: str | None = None
    width: int | None = None
    height: int | None = None
    content_type: str | None = Field(default=None, alias="contentType")


class Entry(_Base):
    id: str
    title: str | None = None
    author: str | None = None
    content: Content | None = None
    summary: Content | None = None
    origin: Origin | None = None
    alternate: list[Link] | None = None
    canonical: list[Link] | None = None
    visual: Visual | None = None
    keywords: list[str] | None = None
    tags: list[Tag] | None = None
    categories: list[Category] | None = None
    crawled: int | None = None
    published: int | None = None
    updated: int | None = None
    recrawled: int | None = None
    fingerprint: str | None = None
    origin_id: str | None = Field(default=None, alias="originId")
    engagement: int | None = None
    engagement_rate: float | None = Field(default=None, alias="engagementRate")
    unread: bool | None = None
    action_timestamp: int | None = Field(default=None, alias="actionTimestamp")
    language: str | None = None


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------

class StreamContents(_Base):
    id: str
    updated: int | None = None
    continuation: str | None = None
    title: str | None = None
    direction: str | None = None
    items: list[Entry] = Field(default_factory=list)


class StreamIds(_Base):
    id: str | None = None
    continuation: str | None = None
    ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Markers
# ---------------------------------------------------------------------------

class UnreadCount(_Base):
    id: str
    count: int = 0
    updated: int | None = None


class UnreadCounts(_Base):
    unreadcounts: list[UnreadCount] = Field(default_factory=list)
    updated: int | None = None


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

class FeedSearchResult(_Base):
    feed_id: str | None = Field(default=None, alias="feedId")
    title: str | None = None
    website: str | None = None
    subscribers: int | None = None
    velocity: float | None = None
    description: str | None = None
    language: str | None = None
    score: float | None = None


class FeedSearchResults(_Base):
    results: list[FeedSearchResult] = Field(default_factory=list)
    hint: str | None = None
    related: list[str] | None = None


class ContentSearchResults(_Base):
    items: list[Entry] = Field(default_factory=list)
    continuation: str | None = None
    title: str | None = None


# ---------------------------------------------------------------------------
# Mixes
# ---------------------------------------------------------------------------

class MixContents(_Base):
    id: str | None = None
    items: list[Entry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Webhooks
# ---------------------------------------------------------------------------

class Webhook(_Base):
    id: str | None = None
    event: str | None = None
    url: str | None = None
    active: bool | None = None
    disabled: bool | None = None
    authorization: str | None = None
    resource_id: str | None = Field(default=None, alias="resourceId")
    last_successful_at: int | None = Field(default=None, alias="lastSuccessfulAt")
    last_error_at: int | None = Field(default=None, alias="lastErrorAt")
    last_error: str | None = Field(default=None, alias="lastError")
    error_count: int | None = Field(default=None, alias="errorCount")


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

class Preferences(_Base):
    """User preferences are a flat key→value dict; we keep it flexible."""

    prefs: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Preferences:
        return cls(prefs=data)
