"""Local OIDC provider emulator for development only.

Issues RS256 JWTs with a configurable subject so developers can test
authenticated endpoints without an external Keycloak/Dex/Auth0 instance.

NOT FOR PRODUCTION USE — uses a fixed key pair and short-lived tokens.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

KEYS_DIR = Path(__file__).resolve().parent / "keys"
KEYS_DIR.mkdir(parents=True, exist_ok=True)
PRIVATE_KEY_PATH = KEYS_DIR / "dev_private.pem"
PUBLIC_KEY_PATH = KEYS_DIR / "dev_public.pem"


def _load_or_create_keys() -> tuple[Any, Any]:
    if PRIVATE_KEY_PATH.exists() and PUBLIC_KEY_PATH.exists():
        private_pem = PRIVATE_KEY_PATH.read_bytes()
        public_pem = PUBLIC_KEY_PATH.read_bytes()
        private_key = serialization.load_pem_private_key(private_pem, password=None)
        public_key = serialization.load_pem_public_key(public_pem)
        return private_key, public_key

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()

    PRIVATE_KEY_PATH.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    PUBLIC_KEY_PATH.write_bytes(
        public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return private_key, public_key


PRIVATE_KEY, PUBLIC_KEY = _load_or_create_keys()

JWKS = {
    "keys": [
        {
            "kty": "RSA",
            "kid": "satori-dev-key-1",
            "use": "sig",
            "alg": "RS256",
            "n": _int_to_b64(PUBLIC_KEY.public_numbers().n),
            "e": _int_to_b64(PUBLIC_KEY.public_numbers().e),
        }
    ]
}


def _int_to_b64(value: int) -> str:
    import base64

    b = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


app = FastAPI(title="Satori Dev OIDC Emulator", version="0.1.0")

ISSUER = "http://127.0.0.1:9090"
AUDIENCE = "satori-api"


class TokenRequest(BaseModel):
    sub: str = "satori-dev-local-user-0001"
    aud: str = AUDIENCE
    issuer: str = ISSUER
    ttl_seconds: int = 3600


@app.get("/.well-known/openid-configuration")
def openid_configuration() -> dict[str, str]:
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/.well-known/jwks.json",
        "response_types_supported": ["id_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@app.get("/.well-known/jwks.json")
def jwks() -> dict[str, Any]:
    return JWKS


@app.post("/token")
def issue_token(req: TokenRequest) -> JSONResponse:
    import jwt

    now = int(time.time())
    payload = {
        "iss": req.issuer,
        "sub": req.sub,
        "aud": req.aud,
        "exp": now + req.ttl_seconds,
        "iat": now,
        "jti": str(uuid.uuid4()),
    }
    token = jwt.encode(payload, PRIVATE_KEY, algorithm="RS256", headers={"kid": "satori-dev-key-1"})
    return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": req.ttl_seconds})


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "satori-dev-oidc", "issuer": ISSUER}
