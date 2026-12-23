"""Checks the Cognito ID token sent as "Authorization: Bearer <token>".

API Gateway already checks the token, but the service checks it again
because it needs the user id and groups for role and ownership rules.
"""
from dataclasses import dataclass, field

import jwt
from fastapi import Header

from . import config
from .errors import ApiError

ISSUER = f"https://cognito-idp.{config.AWS_REGION}.amazonaws.com/{config.COGNITO_USER_POOL_ID}"
jwks_client = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", cache_keys=True)


@dataclass
class User:
    id: str
    email: str
    groups: list = field(default_factory=list)

    @property
    def is_organizer(self):
        return "organizers" in self.groups


def decode_token(token):
    try:
        key = jwks_client.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=config.COGNITO_CLIENT_ID, issuer=ISSUER)
    except jwt.PyJWTError as e:
        raise ApiError(401, "UNAUTHORIZED", f"invalid token: {e}")
    if claims.get("token_use") != "id":
        raise ApiError(401, "UNAUTHORIZED", "an ID token is required")
    return User(id=claims["sub"], email=claims.get("email", ""), groups=claims.get("cognito:groups", []))


def _token_from_header(authorization):
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return authorization[len("Bearer "):]


def optional_user(authorization: str = Header(default=None)):
    token = _token_from_header(authorization)
    return decode_token(token) if token else None


def require_user(authorization: str = Header(default=None)):
    token = _token_from_header(authorization)
    if not token:
        raise ApiError(401, "UNAUTHORIZED", "login required")
    return decode_token(token)


def require_organizer(authorization: str = Header(default=None)):
    user = require_user(authorization)
    if not user.is_organizer:
        raise ApiError(403, "FORBIDDEN", "only event organizers can do this")
    return user
