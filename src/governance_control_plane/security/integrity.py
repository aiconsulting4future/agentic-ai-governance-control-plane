"""Native local HMAC profile. Shared-key integrity, not independent attestation."""
import hashlib
import hmac
import os
import re
from dataclasses import dataclass, field

from governance_control_plane.models.authorization import AuthorizationPayload, ExecutionAuthorization, Integrity
from governance_control_plane.security.canonicalization import canonical_json

ISSUER = "Governance-Binding-Service-Prod"
ALGORITHM = "HMAC-SHA256"
DOMAIN = b"GCP/native-treasury/execution-authorization/v0.1\x00"


class IntegrityConfigurationError(Exception):
    pass


@dataclass(frozen=True)
class BindingConfig:
    secret: bytes = field(repr=False)
    ttl_seconds: int = 120

    def __post_init__(self):
        if not isinstance(self.secret, bytes) or len(self.secret) != 32:
            raise IntegrityConfigurationError("GCP_INTEGRITY_SECRET must be a 32-byte hex key")
        if type(self.ttl_seconds) is not int or not 1 <= self.ttl_seconds <= 300:
            raise IntegrityConfigurationError("GCP_AUTHORIZATION_TTL_SECONDS must be in 1..300")

    @property
    def key_id(self):
        # Fingerprint identifies the configured key; neither the key nor its value is returned.
        return "HMAC-" + hashlib.sha256(self.secret).hexdigest()[:32]

    @classmethod
    def from_environment(cls):
        raw = os.environ.get("GCP_INTEGRITY_SECRET", "")
        ttl = os.environ.get("GCP_AUTHORIZATION_TTL_SECONDS", "120")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", raw):
            raise IntegrityConfigurationError("GCP_INTEGRITY_SECRET must be a 32-byte hex key")
        if not re.fullmatch(r"[0-9]{1,3}", ttl):
            raise IntegrityConfigurationError("GCP_AUTHORIZATION_TTL_SECONDS must be in 1..300")
        return cls(bytes.fromhex(raw), int(ttl))


def object_hash(value):
    return "sha256:" + hashlib.sha256(canonical_json(value.model_dump(mode="json")).encode("utf-8")).hexdigest()


def _signature(payload: AuthorizationPayload, config: BindingConfig) -> str:
    # All material fields, algorithm and key identity are authenticated; only
    # the signature itself is excluded. Domain separation avoids cross-use.
    data = {"payload": payload.model_dump(mode="json"), "algorithm": ALGORITHM, "key_id": config.key_id}
    return hmac.new(config.secret, DOMAIN + canonical_json(data).encode("utf-8"), hashlib.sha256).hexdigest()


def sign_authorization(payload: AuthorizationPayload, config: BindingConfig) -> ExecutionAuthorization:
    payload = AuthorizationPayload.model_validate_json(payload.model_dump_json())
    if payload.authorization_issuer_id != ISSUER:
        raise ValueError("unsupported issuer")
    return ExecutionAuthorization(**payload.model_dump(),
                                  integrity=Integrity(algorithm=ALGORITHM, key_id=config.key_id, signature=_signature(payload, config)))


def verify_integrity(authorization: ExecutionAuthorization, config: BindingConfig) -> bool:
    try:
        auth = ExecutionAuthorization.model_validate_json(authorization.model_dump_json())
        if auth.authorization_issuer_id != ISSUER or auth.integrity.key_id != config.key_id:
            return False
        payload = AuthorizationPayload.model_validate(auth.model_dump(exclude={"integrity"}))
        return hmac.compare_digest(auth.integrity.signature, _signature(payload, config))
    except (ValueError, TypeError, AttributeError):
        return False
