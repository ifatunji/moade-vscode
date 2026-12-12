"""Endpoint mixin modules for the Feedly client."""

from .categories import CategoriesMixin
from .collections import CollectionsMixin
from .entries import EntriesMixin
from .feeds import FeedsMixin
from .markers import MarkersMixin
from .mixes import MixesMixin
from .opml import OpmlMixin
from .preferences import PreferencesMixin
from .profile import ProfileMixin
from .search import SearchMixin
from .streams import StreamsMixin
from .subscriptions import SubscriptionsMixin
from .tags import TagsMixin
from .webhooks import WebhooksMixin

__all__ = [
    "CategoriesMixin",
    "CollectionsMixin",
    "EntriesMixin",
    "FeedsMixin",
    "MarkersMixin",
    "MixesMixin",
    "OpmlMixin",
    "PreferencesMixin",
    "ProfileMixin",
    "SearchMixin",
    "StreamsMixin",
    "SubscriptionsMixin",
    "TagsMixin",
    "WebhooksMixin",
]
