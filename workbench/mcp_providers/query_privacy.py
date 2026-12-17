"""One privacy check for public web and paper searches. No query logging."""
import re
import unicodedata
from urllib.parse import unquote_plus

from workbench.memory_dreamer import sanitize_external_search_query
from workbench.services.turn_orchestrator import mask_outbound_secrets


_SECRET_FIELD = re.compile(
    r"""(?ix)
    (?<![a-z0-9])
    (?: (?:api|access|client|auth|refresh|secret|private|session)[\s_-]*
    )?(?:password|passwd|passphrase|pwd|token|secret|key|auth|authorization|cookie|credentials?|signature|sig)
    ["']?\s*[:=]\s*\S
    |(?:密码|口令|令牌|密钥|秘钥|凭证|访问码)["']?\s*(?:[:=]|为|是|\s)\s*\S
    |\bbearer\s+\S
    |://[^\s/?\#]+@
    |\{\{SCIAUTO_SECRET_
    |-----BEGIN\s+(?:[A-Z]+\s+)?PRIVATE\s+KEY-----
    """
)
_PAPER_ID = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.[0-9]{4,9}/[-._;()/:a-z0-9]+"
    r"|(?:arxiv:)?[0-9]{2}(?:0[1-9]|1[012])\.[0-9]{4,5}(?:v[1-9][0-9]*)?", re.I
)


def reject_credentials(text):
    """Inspect URLs as well as terms without normalizing their routing or identity."""
    decoded = unicodedata.normalize("NFKC", unquote_plus(unquote_plus(str(text or ""))))
    if _SECRET_FIELD.search(decoded) or mask_outbound_secrets(decoded)[1]:
        raise ValueError("检索词含疑似凭据，请移除后再试")


def public_query(raw_query, *, private_terms=()):
    """Reject credentials outright, then generalize local paths and private metrics."""
    original = str(raw_query or "").strip()
    reject_credentials(original)
    if _PAPER_ID.fullmatch(original) and not private_terms:
        return dict(ok=True, sanitizedQuery=original, originalLength=len(original), redacted=False,
                    removedPrivateTerms=[])
    # A quoted path may contain spaces. Remove it before splitting unquoted terms.
    cleaned = re.sub(r"""(["'])(?:[a-zA-Z]:[\\/]|/|\\\\|~/).*?\1""", " ", original, flags=re.S)
    cleaned = re.sub(r"(?:https?://|\\\\|[a-z]:/)\S+", "", cleaned, flags=re.I)
    result = sanitize_external_search_query(cleaned, private_terms=private_terms)
    return {**result, "originalLength": len(original), "redacted": result["sanitizedQuery"] != original}
