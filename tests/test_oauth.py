import time
from dataclasses import replace
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from hivemind.config import load_settings
from hivemind.server import create_app


@pytest.fixture
def config(tmp_path, monkeypatch):
    for name, value in {
        "DATA_DIR": str(tmp_path), "API_TOKEN": "dashboard",
        "OAUTH_ISSUER": "https://issuer.example", "OAUTH_JWKS": "https://issuer.example/keys",
        "OAUTH_RESOURCE": "https://brain.example/mcp", "OAUTH_SUBJECT": "owner",
    }.items():
        monkeypatch.setenv("HIVEMIND_" + name, value)
    return load_settings()


def test_fail_closed(config):
    for bad in ({"oauth_resource": "http://brain.example/mcp"}, {"oauth_jwks": ""},
                {"oauth_subject": ""}, {"api_token": None}, {"oauth_resource": "https://brain.example/api"}):
        with pytest.raises(ValueError):
            create_app(replace(config, **bad))


def test_protected_resource(config, monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt",
                        lambda self, token: SimpleNamespace(key=private.public_key()))
    with TestClient(create_app(config)) as client:
        def request(**claims):
            data = dict(iss=config.oauth_issuer, aud=config.oauth_resource, sub="owner",
                        scope="hivemind", exp=int(time.time()) + 120)
            data.update(claims)
            token = jwt.encode(data, private, algorithm="RS256", headers={"kid": "test"})
            return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                               headers={"Authorization": "Bearer " + token})

        path = "/.well-known/oauth-protected-resource"
        for endpoint in (path, path + "/mcp"):
            data = client.get(endpoint).json()
            assert data["resource"] == config.oauth_resource
            assert data["authorization_servers"] == [config.oauth_issuer]
            assert data["scopes_supported"] == ["hivemind"]
        denied = client.get("/mcp")
        assert denied.status_code == 401
        assert "https://brain.example" + path + "/mcp" in denied.headers["WWW-Authenticate"]
        assert client.get("/mcp/dashboard").status_code == 401
        headers = {"Authorization": "Bearer dashboard"}
        assert client.get("/mcp", headers=headers).status_code == 401
        assert client.get("/api/status", headers=headers).json()["oauth_resource"] == config.oauth_resource
        assert client.get("/api/status").status_code == 401
        for bad in ({"iss": "bad"}, {"aud": "bad"}, {"sub": "other"}, {"exp": 1}):
            assert request(**bad).status_code == 401
        assert request(scope="other").status_code == 403
        tools = request().json()["result"]["tools"]
        assert all(t["securitySchemes"][0]["scopes"] == ["hivemind"] for t in tools)

        def unavailable(*args):
            raise jwt.PyJWKClientConnectionError("failed")
        monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", unavailable)
        assert request().status_code == 503


@pytest.mark.parametrize("claims, status", [
    ({"scope": ["other", "hivemind"]}, 200),
    ({"scp": "other hivemind"}, 200),
    ({"scp": ["hivemind"]}, 200),
    ({"scope": ["hivemind", 7]}, 403),
    ({"scp": "hivemind.extra"}, 403),
    ({"scope": "other", "scp": "hivemind"}, 403),
    ({"scope": None, "scp": ["hivemind"]}, 200),
    ({"scope": None, "scp": "other hivemind"}, 200),
    ({"scope": None, "scp": ["other"]}, 403),
    ({"scope": None}, 403),
    ({"scope": "", "scp": "hivemind"}, 403),
])
def test_scope_forms(config, claims, status, monkeypatch):
    from hivemind.oauth import OAuth
    oauth = OAuth(config)
    monkeypatch.setattr(jwt, "get_unverified_header", lambda t: {"kid": "one", "alg": "RS256"})
    monkeypatch.setattr(oauth.keys, "get_signing_key_from_jwt", lambda t: SimpleNamespace(key=None))
    monkeypatch.setattr(jwt, "decode", lambda *args, **kwargs: claims)
    assert oauth.check("Bearer test") == status


def test_signed_key_selection_and_cap(config, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import ec
    from hivemind.oauth import OAuth
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    elliptic = ec.generate_private_key(ec.SECP256R1())
    now = int(time.time())
    config = replace(config, oauth_issuer=config.oauth_issuer + "/")
    oauth = OAuth(config)
    import asyncio
    assert asyncio.run(oauth.metadata())["authorization_servers"] == [config.oauth_issuer.rstrip("/")]

    def check(server, count=1, alg="RS256", **updates):
        key = private if alg == "RS256" else elliptic
        jwk = SimpleNamespace(key=key.public_key(), public_key_use="sig", algorithm_name=alg)
        monkeypatch.setattr(server.keys, "get_jwk_set", lambda: SimpleNamespace(keys=[jwk] * count))
        claims = dict(iss=config.oauth_issuer, aud=config.oauth_resource, sub="owner", scope="hivemind",
                      exp=now + 180, iat=now)
        claims.update(updates)
        token = jwt.encode(claims, key, algorithm=alg)
        return server.check("Bearer " + token)

    assert check(oauth) == 200
    assert check(oauth, iss=config.oauth_issuer.rstrip("/")) == 200
    assert check(oauth, iss=config.oauth_issuer + "other") == 401
    assert check(oauth, count=0) == check(oauth, count=2) == 401
    assert check(oauth, alg="ES256") == 401
    assert check(OAuth(replace(config, oauth_allow_es256=True)), alg="ES256") == 200
    capped = OAuth(replace(config, oauth_max_lifetime=180))
    assert check(capped) == 200
    assert check(capped, iat=now - 1) == 401
    assert check(capped, iat=None) == 401
    with pytest.raises(ValueError):
        OAuth(replace(config, oauth_max_lifetime=-1))
