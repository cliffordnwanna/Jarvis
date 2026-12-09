"""Turns a (PII-stripped) portfolio into retrieval chunks with stable ids.

Rendering is generic (key: value lines) on purpose: the exact field names of the portfolio_get result are not guaranteed, and a chunk that
carries every field is better than one that silently drops a field the code did not know about. Sections follow the owner's spec:
profile, one chunk per experience role, one per project, skills (grouped), education / awards / certifications / testimonials.
"""
import hashlib
import re

SKIP_KEYS = {"id", "image", "image_url", "avatar", "photo", "slug", "order", "position", "index"}
TITLE_KEYS = ("title", "name", "company", "employer", "role", "degree", "school", "institution", "organisation", "organization")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "item"


def render(node, depth: int = 0) -> str:
    """Readable text for any JSON value. Empty values are dropped, so a missing field never appears as 'None'."""
    pad = "  " * depth
    if isinstance(node, dict):
        lines = []
        for key, value in node.items():
            if str(key).lower() in SKIP_KEYS or value in (None, "", [], {}):
                continue
            body = render(value, depth + 1)
            if not body:
                continue
            label = str(key).replace("_", " ")
            lines.append(f"{pad}{label}: {body.strip()}" if "\n" not in body else f"{pad}{label}:\n{body}")
        return "\n".join(lines)
    if isinstance(node, list):
        items = [render(v, depth + 1).strip() for v in node if v not in (None, "", [], {})]
        if all("\n" not in i for i in items):
            return ", ".join(items)
        return "\n".join(f"{pad}- {i}" for i in items)
    return str(node).strip()


SECTION_TITLE_KEYS = {
    "experience": ("company", "employer", "organisation", "organization", "title", "role", "name"),
    "education": ("school", "institution", "university", "degree", "title", "name"),
}


def _title(item, section: str = "") -> str:
    if isinstance(item, dict):
        for key in SECTION_TITLE_KEYS.get(section, TITLE_KEYS):
            if isinstance(item.get(key), str) and item[key].strip():
                return item[key].strip()
    return ""


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


PROFILE_KEYS = ("name", "role", "headline", "tagline", "about", "bio", "summary", "location", "links", "availability")
LIST_SECTIONS = (("experience", "experience"), ("projects", "project"), ("education", "education"), ("certifications", "certification"),
                 ("awards", "award"), ("testimonials", "testimonial"))


KNOWN_FIELDS = set(PROFILE_KEYS) | {f for f, _ in LIST_SECTIONS} | {"skills"}


def locate(raw: dict) -> dict:
    """The dict that actually holds the portfolio fields. The real `portfolio_get` result (read from the live MCP, 2026-12-09) is
    {version, template, published, live_url, display_limits, display_report, text_usage, contact_details_included, content: {about, experience,
    projects, skills, education, ...}}: the text is under "content", and the other top-level fields are metadata that must never become chunks.
    Otherwise: the result itself if flat, or the one object nested one level down. Falls back to the result itself."""
    content = raw.get("content")
    if isinstance(content, dict) and content:
        return content
    if KNOWN_FIELDS & raw.keys():
        return raw
    for value in raw.values():
        if isinstance(value, dict) and KNOWN_FIELDS & value.keys():
            return value
    return raw


def shape_hint(raw: dict) -> str:
    """Field NAMES only (never values) of the result and of any object nested one level down, to say why nothing could be read."""
    parts = []
    for key, value in list(raw.items())[:12]:
        inner = f"{{{','.join(str(k)[:20] for k in list(value)[:8])}}}" if isinstance(value, dict) else type(value).__name__
        parts.append(f"{str(key)[:20]}:{inner}")
    return "; ".join(parts)[:180]


def build_chunks(content: dict, version: int) -> list[dict]:
    """[{chunk_id, section, text}] with a header naming the section and version. Order is stable; ids are stable across versions."""
    chunks: list[dict] = []
    seen: set[str] = set()

    def add(section: str, key: str, body: str):
        body = body.strip()
        if not body:
            return
        chunk_id = f"portfolio:{section}:{key}"
        n = 2
        while chunk_id in seen:                     # two projects with the same title keep distinct ids
            chunk_id = f"portfolio:{section}:{key}-{n}"
            n += 1
        seen.add(chunk_id)
        chunks.append({"chunk_id": chunk_id, "section": section, "text": f"[LivePortfolio v{version} · {section}]\n{body}"})

    profile = {k: content[k] for k in PROFILE_KEYS if content.get(k)}
    add("profile", "profile", render(profile))
    for field, section in LIST_SECTIONS:
        items = content.get(field)
        if isinstance(items, dict):
            items = [items]
        for item in items or []:
            title = _title(item, section) if isinstance(item, dict) else str(item)[:40]
            add(section, slug(title), (f"{title}\n" if title else "") + render(item) if isinstance(item, dict) else render(item))
    skills = content.get("skills")
    if skills:
        add("skills", "skills", render(skills))
    return chunks
