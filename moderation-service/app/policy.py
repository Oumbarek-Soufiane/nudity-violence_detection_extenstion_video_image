"""Turn model scores into a verdict: decide locally when sure, escalate when not."""
from __future__ import annotations

from typing import Optional

from .config import Settings

SAFE, BLOCK, UNCERTAIN = "safe", "block", "uncertain"


def decide(nudity: float, violence: Optional[float], s: Settings) -> dict:
    """violence=None means no violence model is loaded, so safety cannot be confirmed locally."""
    if nudity >= s.nudity_block:
        return {"decision": BLOCK, "category": "nudity", "reason": "Explicit nudity detected"}
    if violence is not None and violence >= s.violence_block:
        return {"decision": BLOCK, "category": "violence", "reason": "Violent content detected"}
    if nudity < s.nudity_safe and violence is not None and violence < s.violence_safe:
        return {"decision": SAFE, "category": "safe", "reason": "No nudity or violence detected"}
    return {"decision": UNCERTAIN, "category": "uncertain",
            "reason": "Local models are not confident enough"}
