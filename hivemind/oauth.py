"""Optional OAuth resource server for one private brain."""

from urllib.parse import urlsplit

from .config import Settings

SCOPE = "hivemind"
METADATA = "/.well-known/oauth-protected-resource"


class OAuth:
    def __init__(self, settings: Settings):
        import jwt

        resource = settings.oauth_resource
        for url in (resource, settings.oauth_issuer, settings.oauth_jwks):
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                    or parsed.fragment or parsed.query or not url.isascii()
                    or any(c in url for c in '"\\?#') or any(c.isspace() for c in url)):
                raise ValueError("OAuth settings require absolute HTTPS URLs without credentials, queries or fragments.")
        if urlsplit(resource).path != "/mcp" or not settings.oauth_subject or not settings.api_token:
            raise ValueError("Set the public /mcp resource, OAuth subject and a separate dashboard API token.")
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.oauth_jwks, timeout=5)
        self.metadata_url = resource.removesuffix("/mcp") + METADATA + "/mcp"

    async def metadata(self):
        return {
            "resource": self.settings.oauth_resource,
            "authorization_servers": [self.settings.oauth_issuer],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
        }

    def check(self, authorization: str) -> int:
        """Called in a worker thread because key lookup can perform blocking I/O."""
        import jwt

        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return 401
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not header.get("kid"):
                return 401
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], audience=self.settings.oauth_resource,
                issuer=self.settings.oauth_issuer, subject=self.settings.oauth_subject,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.PyJWKClientConnectionError:
            return 503
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return 401
        scope = claims.get("scope")
        return 200 if isinstance(scope, str) and SCOPE in scope.split() else 403
