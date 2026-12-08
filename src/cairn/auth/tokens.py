"""Check RS256 JSON Web Tokens with the standard library only (ADR 0011).

RS256 is RSASSA-PKCS1-v1_5 with SHA-256 (RFC 7518, section 3.3; RFC 8017, section 8.2.2). The check rebuilds the
whole expected encoded block (EMSA-PKCS1-v1_5) from the message and compares it in constant time with the block
recovered from the signature, so no parser of the recovered block exists that an attacker could confuse.

Error messages are short fixed texts: they never contain the token or a claim value, so they are safe to log and
to return to the client.
"""

import base64
import binascii
import hashlib
import hmac
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

ALGORITHMS = frozenset({"RS256"})
MIN_MODULUS_BITS = 2048
MAX_MODULUS_BITS = 8192
MAX_TOKEN_LENGTH = 16 * 1024  # characters; Keycloak tokens are 1-3 KiB
# DER of DigestInfo { AlgorithmIdentifier { id-sha256, NULL }, OCTET STRING (32 bytes) }, RFC 8017 section 9.2.
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_B64URL = re.compile(r"^[A-Za-z0-9_-]*$")


class TokenError(Exception):
    """The token is refused. The message is a fixed text, without any part of the token."""


@dataclass(frozen=True)
class RsaKey:
    """An RSA public key: modulus `n` and public exponent `e`."""

    n: int
    e: int

    @classmethod
    def from_jwk(cls, jwk: Mapping[str, object]) -> RsaKey:
        """The key of a JWK with `kty` RSA. Raises `ValueError` for a key that must not be used."""
        n_text, e_text = jwk.get("n"), jwk.get("e")
        if jwk.get("kty") != "RSA" or not isinstance(n_text, str) or not isinstance(e_text, str):
            raise ValueError("not an RSA public key")
        try:
            n = int.from_bytes(b64url_decode(n_text), "big")
            e = int.from_bytes(b64url_decode(e_text), "big")
        except TokenError as exc:
            raise ValueError("bad base64url in the key") from exc
        if not MIN_MODULUS_BITS <= n.bit_length() <= MAX_MODULUS_BITS:
            raise ValueError(f"RSA modulus must have {MIN_MODULUS_BITS} to {MAX_MODULUS_BITS} bits")
        if e < 3 or e % 2 == 0 or e.bit_length() > 32:
            raise ValueError("bad RSA public exponent")
        return cls(n, e)

    @property
    def size(self) -> int:
        """Length of the modulus in bytes, which is also the length of a signature."""
        return (self.n.bit_length() + 7) // 8


def b64url_decode(text: str) -> bytes:
    """Base64url without padding (RFC 7515, section 2), strictly: no other character is accepted."""
    if not _B64URL.match(text) or len(text) % 4 == 1:
        raise TokenError("malformed token")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error, ValueError:
        raise TokenError("malformed token") from None


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def rs256_verify(key: RsaKey, message: bytes, signature: bytes) -> bool:
    """True when `signature` is a valid RSASSA-PKCS1-v1_5 SHA-256 signature of `message` by `key`."""
    k = key.size
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= key.n:
        return False
    recovered = pow(s, key.e, key.n).to_bytes(k, "big")
    t = SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    if k < len(t) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(recovered, expected)


def _json_object(raw: bytes) -> dict[str, object]:
    def no_duplicates(pairs: Sequence[tuple[str, object]]) -> dict[str, object]:
        doc = dict(pairs)
        if len(doc) != len(pairs):
            raise TokenError("malformed token")
        return doc

    def no_constants(name: str) -> object:
        raise TokenError("malformed token")  # NaN, Infinity, -Infinity: not JSON (RFC 8259)

    try:
        doc = json.loads(raw, object_pairs_hook=no_duplicates, parse_constant=no_constants)
    except ValueError, RecursionError:
        raise TokenError("malformed token") from None
    if not isinstance(doc, dict):
        raise TokenError("malformed token")
    return doc


@dataclass(frozen=True)
class SignedToken:
    """A token split and decoded, its signature not checked yet."""

    kid: str
    claims: dict[str, object]
    signing_input: bytes
    signature: bytes

    def verify(self, key: RsaKey) -> None:
        if not rs256_verify(key, self.signing_input, self.signature):
            raise TokenError("bad signature")


def parse(token: str) -> SignedToken:
    """Split a compact JWS and check its header: `alg` RS256 only, a key id, no critical extensions."""
    if len(token) > MAX_TOKEN_LENGTH:
        raise TokenError("token too long")
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenError("malformed token")
    header = _json_object(b64url_decode(parts[0]))
    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALGORITHMS:
        raise TokenError("algorithm not allowed")
    if "crit" in header:
        raise TokenError("critical header not supported")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise TokenError("token has no key id")
    claims = _json_object(b64url_decode(parts[1]))
    signature = b64url_decode(parts[2])
    return SignedToken(kid, claims, f"{parts[0]}.{parts[1]}".encode("ascii"), signature)


def _number(claims: Mapping[str, object], name: str) -> float | None:
    value = claims.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TokenError(f"bad {name} claim")
    return float(value)


def check_claims(claims: Mapping[str, object], *, issuer: str, audience: str, now: float, leeway: float) -> None:
    """Check issuer, audience (`aud`, or `azp` when it names the audience), times and token type."""
    if claims.get("iss") != issuer:
        raise TokenError("wrong issuer")
    aud = claims.get("aud")
    audiences = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
    if audience not in audiences and claims.get("azp") != audience:
        raise TokenError("wrong audience")
    exp = _number(claims, "exp")
    if exp is None:
        raise TokenError("token has no expiry")
    if now > exp + leeway:
        raise TokenError("token expired")
    nbf = _number(claims, "nbf")
    if nbf is not None and now + leeway < nbf:
        raise TokenError("token not valid yet")
    iat = _number(claims, "iat")
    if iat is not None and now + leeway < iat:
        raise TokenError("token issued in the future")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise TokenError("token has no subject")
    # Keycloak marks its tokens: `Bearer` for access tokens, `ID` and `Refresh` for the others, which must not
    # open the API. A token without `typ` is refused too: it is not a Keycloak access token.
    typ = claims.get("typ")
    if not isinstance(typ, str) or typ.lower() != "bearer":
        raise TokenError("not an access token")
