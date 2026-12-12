"""feedly-client: A fully functional Python client for the Feedly REST API (v3)."""

from .auth import OAuth2Auth
from .client import FeedlyClient
from .exceptions import (
    FeedlyAPIError,
    FeedlyAuthError,
    FeedlyError,
    FeedlyForbiddenError,
    FeedlyNotFoundError,
    FeedlyRateLimitError,
    FeedlyServerError,
)
from .models import (
    Category,
    Collection,
    Content,
    ContentSearchResults,
    Entry,
    Feed,
    FeedSearchResult,
    FeedSearchResults,
    Link,
    MixContents,
    Origin,
    Preferences,
    Profile,
    StreamContents,
    StreamIds,
    Subscription,
    Tag,
    TokenResponse,
    UnreadCount,
    UnreadCounts,
    Visual,
    Webhook,
)
from .session import FeedlySession

__all__ = [
    # Client
    "FeedlyClient",
    "FeedlySession",
    "OAuth2Auth",
    # Exceptions
    "FeedlyAPIError",
    "FeedlyAuthError",
    "FeedlyError",
    "FeedlyForbiddenError",
    "FeedlyNotFoundError",
    "FeedlyRateLimitError",
    "FeedlyServerError",
    # Models
    "Category",
    "Collection",
    "Content",
    "ContentSearchResults",
    "Entry",
    "Feed",
    "FeedSearchResult",
    "FeedSearchResults",
    "Link",
    "MixContents",
    "Origin",
    "Preferences",
    "Profile",
    "StreamContents",
    "StreamIds",
    "Subscription",
    "Tag",
    "TokenResponse",
    "UnreadCount",
    "UnreadCounts",
    "Visual",
    "Webhook",
]

__version__ = "0.1.0"
