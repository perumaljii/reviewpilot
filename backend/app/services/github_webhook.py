
import hashlib
import hmac

from app.core.config import settings


def verify_webhook_signature(
    payload: bytes,
    signature: str | None,
) -> bool:
    if not signature:
        return False

    expected_signature: str = "sha256=" + hmac.new(
        settings.GITHUB_WEBHOOK_SECRET.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected_signature, signature)
