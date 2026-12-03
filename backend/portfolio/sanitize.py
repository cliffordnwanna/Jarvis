"""Portfolio text is untrusted data, and contact details never leave this module.

strip_pii removes email, phone and WhatsApp BEFORE anything is stored, embedded, logged or shown to a model:
  - keys named email / phone / whatsapp (and close variants) are dropped wherever they appear;
  - mailto:, tel: and wa.me links are dropped;
  - any email address or long digit run left inside free text is masked.
"""
import re

PII_KEYS = {"email", "e_mail", "mail", "contact_email", "phone", "phone_number", "mobile", "tel", "telephone", "whatsapp", "whats_app", "wa"}
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s().\-]{7,}\d(?![\w])")
_LINK = re.compile(r"^(mailto:|tel:|https?://(wa\.me|api\.whatsapp\.com|wa\.link)/)", re.I)


def _mask(text: str) -> str:
    text = _EMAIL.sub("[email removed]", text)

    def phone(match):
        return "[phone removed]" if sum(ch.isdigit() for ch in match.group()) >= 9 else match.group()
    return _PHONE.sub(phone, text)


def strip_pii(node):
    if isinstance(node, dict):
        return {k: strip_pii(v) for k, v in node.items() if str(k).strip().lower().replace("-", "_").replace(" ", "_") not in PII_KEYS}
    if isinstance(node, list):
        return [strip_pii(v) for v in node if not (isinstance(v, str) and _LINK.match(v.strip()))]
    if isinstance(node, str):
        return "" if _LINK.match(node.strip()) else _mask(node)
    return node


def contains_pii(node) -> bool:
    """For tests and the pre-prompt assertion: True if anything PII-shaped survives."""
    if isinstance(node, dict):
        return any(str(k).strip().lower() in PII_KEYS or contains_pii(v) for k, v in node.items())
    if isinstance(node, list):
        return any(contains_pii(v) for v in node)
    if isinstance(node, str):
        return bool(_EMAIL.search(node) or _LINK.match(node.strip()) or any(sum(c.isdigit() for c in m.group()) >= 9 for m in _PHONE.finditer(node)))
    return False
