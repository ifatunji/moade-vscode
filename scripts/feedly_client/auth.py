"""Authentication helpers: developer tokens and OAuth2 flow."""

from __future__ import annotations

from urllib.parse import urlencode

import httpx

from .models import TokenResponse
from .session import BASE_URL


class OAuth2Auth:
    """Handles the OAuth2 authorization-code flow for Feedly."""

    AUTH_PATH = "/v3/auth/auth"
    TOKEN_PATH = "/v3/auth/token"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str = "http://localhost:8080",
        base_url: str = BASE_URL,
        scope: str = "https://cloud.feedly.com/subscriptions",
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.base_url = base_url.rstrip("/")
        self.scope = scope

    def get_auth_url(self) -> str:
        """Return the URL to redirect the user to for authorization."""
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": self.scope,
            "response_type": "code",
        }
        return f"{self.base_url}{self.AUTH_PATH}?{urlencode(params)}"

    def exchange_code(self, code: str) -> TokenResponse:
        """Exchange an authorization code for access + refresh tokens."""
        payload = {
            "code": code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri,
        }
        resp = httpx.post(
            f"{self.base_url}{self.TOKEN_PATH}",
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return TokenResponse.model_validate(resp.json())

    def refresh_token(self, refresh_token: str) -> TokenResponse:
        """Use a refresh token to obtain a new access token."""
        payload = {
            "refresh_token": refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "grant_type": "refresh_token",
        }
        resp = httpx.post(
            f"{self.base_url}{self.TOKEN_PATH}",
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return TokenResponse.model_validate(resp.json())
