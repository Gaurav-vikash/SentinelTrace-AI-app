"""Parse data/policies.md into citable policy sections.

Format contract (see data/policies.md):
    ## <POLICY-ID> | <Title>
    - authority: GOVERNMENT|COMPANY
    - category: <slug>
    - ...free-form bullets...
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import config


@dataclass
class PolicySection:
    policy_id: str
    title: str
    authority: str
    category: str
    body: str
    citation: str

    def to_dict(self) -> dict:
        return {
            "policy_id": self.policy_id,
            "title": self.title,
            "authority": self.authority,
            "category": self.category,
            "citation": self.citation,
            "rationale": self.body.strip(),
        }


_HEADER = re.compile(r"^##\s+([A-Z0-9\-]+)\s*\|\s*(.+)$", re.M)
_FIELD = re.compile(r"^-\s*(\w+):\s*(.+)$", re.M)


def _parse(path: str | Path) -> list[PolicySection]:
    text = Path(path).read_text(encoding="utf-8")
    matches = list(_HEADER.finditer(text))
    sections: list[PolicySection] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        fields = {k.lower(): v.strip() for k, v in _FIELD.findall(body)}
        pid = m.group(1)
        sections.append(PolicySection(
            policy_id=pid,
            title=m.group(2).strip(),
            authority=fields.get("authority", "COMPANY").upper(),
            category=fields.get("category", "general"),
            body=body,
            citation=f"data/policies.md#{pid}",
        ))
    return sections


@lru_cache(maxsize=4)
def load_sections(path: str = config.POLICY_PATH) -> tuple[PolicySection, ...]:
    return tuple(_parse(path))


def search(query: str, category: str | None = None,
           authority: str | None = None) -> list[PolicySection]:
    """Deterministic keyword/category retrieval over the policy KB."""
    q_terms = {t for t in re.split(r"[^a-z0-9]+", query.lower()) if t}
    out = []
    for s in load_sections():
        if category and s.category != category:
            continue
        if authority and s.authority != authority.upper():
            continue
        hay = f"{s.policy_id} {s.title} {s.category} {s.body}".lower()
        hay_terms = set(re.split(r"[^a-z0-9]+", hay))
        if not q_terms or q_terms & hay_terms:
            out.append(s)
    # Government rules first (precedence is enforced downstream anyway).
    out.sort(key=lambda s: (s.authority != "GOVERNMENT", s.policy_id))
    return out


def by_id(policy_id: str) -> PolicySection | None:
    for s in load_sections():
        if s.policy_id == policy_id:
            return s
    return None
