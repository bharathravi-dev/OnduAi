"""Check bearer tokens. Fixture tokens are signed locally; OIDC tokens are checked against the provider's keys."""

from datetime import UTC, datetime, timedelta

import jwt
from jwt.types import Options

from app.config import Settings

FIXTURE_ISSUER = "onduai-fixture"
FIXTURE_AUDIENCE = "onduai"
REQUIRED: Options = {"require": ["exp", "iss", "aud", "sub"]}


class InvalidToken(Exception):
    pass


class TokenVerifier:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._keys = (
            jwt.PyJWKClient(settings.oidc_jwks_url, cache_keys=True, timeout=5)
            if settings.auth_mode == "oidc" and settings.oidc_jwks_url
            else None
        )

    def subject(self, token: str) -> str:
        """Return the verified subject. The token's own role or tenant claims are ignored on purpose."""
        try:
            if self._keys is None:
                claims = jwt.decode(
                    token,
                    self._fixture_secret(),
                    algorithms=["HS256"],
                    issuer=FIXTURE_ISSUER,
                    audience=FIXTURE_AUDIENCE,
                    options=REQUIRED,
                )
            else:
                claims = jwt.decode(
                    token,
                    self._keys.get_signing_key_from_jwt(token).key,
                    algorithms=["RS256", "ES256"],
                    issuer=self._settings.oidc_issuer,
                    audience=self._settings.oidc_audience,
                    options=REQUIRED,
                )
        except jwt.PyJWTError as exc:
            raise InvalidToken(type(exc).__name__) from exc
        return claims["sub"]

    def issue_fixture_token(self, subject: str, lifetime: timedelta = timedelta(hours=8)) -> str:
        if self._settings.auth_mode != "fixture":
            raise RuntimeError("fixture sign-in is off")
        now = datetime.now(UTC)
        claims = {
            "sub": subject,
            "iss": FIXTURE_ISSUER,
            "aud": FIXTURE_AUDIENCE,
            "iat": now,
            "exp": now + lifetime,
        }
        return jwt.encode(claims, self._fixture_secret(), algorithm="HS256")

    def _fixture_secret(self) -> str:
        secret = self._settings.fixture_auth_secret
        if secret is None:
            raise InvalidToken("fixture sign-in is off")
        return secret.get_secret_value()
