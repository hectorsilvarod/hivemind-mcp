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
        if settings.oauth_max_lifetime is not None and settings.oauth_max_lifetime <= 0:
            raise ValueError("OAuth max lifetime must be positive seconds.")
        self.issuer = settings.oauth_issuer.rstrip("/")
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.oauth_jwks, timeout=5)
        self.metadata_url = resource.removesuffix("/mcp") + METADATA + "/mcp"

    async def metadata(self):
        return {
            "resource": self.settings.oauth_resource,
            "authorization_servers": [self.issuer],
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
            algorithms = ["RS256", "ES256"] if self.settings.oauth_allow_es256 else ["RS256"]
            alg = header.get("alg")
            if alg not in algorithms:
                return 401
            if "kid" in header:
                if not isinstance(header["kid"], str) or not header["kid"]:
                    return 401
                key = self.keys.get_signing_key_from_jwt(token)
            else:
                keys = self.keys.get_jwk_set().keys
                if len(keys) != 1 or keys[0].public_key_use not in (None, "sig"):
                    return 401
                key = keys[0]
            if getattr(key, "algorithm_name", alg) != alg:
                return 401
            claims = jwt.decode(
                token, key.key, algorithms=[alg], audience=self.settings.oauth_resource,
                issuer=[self.issuer, self.issuer + "/"], subject=self.settings.oauth_subject,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
            cap = self.settings.oauth_max_lifetime
            if cap is not None:
                issued, expires = claims.get("iat"), claims["exp"]
                if type(issued) is not int or type(expires) is not int or not 0 < expires - issued <= cap:
                    return 401
        except jwt.PyJWKClientConnectionError:
            return 503
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return 401
        scope = claims.get("scope")
        if scope is None:
            scope = claims.get("scp")
        if isinstance(scope, str):
            scope = scope.split()
        if not isinstance(scope, list) or not all(isinstance(item, str) for item in scope):
            return 403
        return 200 if SCOPE in scope else 403
