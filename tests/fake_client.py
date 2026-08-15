"""Stand-ins for the model providers, so the pipeline is testable without a key.

Both fakes dispatch on the system instruction, which is how the real passes are
told apart, and return fixture JSON matching each pass's schema. The dispatch
lives in `fixture_payload` because it is shared: `FakeGemini` replays it over
the Interactions API shape, and `tests/test_providers.py` replays the same
fixtures over `/chat/completions` to prove the other backend reaches the same
report.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from floorplan_analysis.extract import prompts

from .fixtures.synthetic_plan import plan

DEFAULT_NARRATIVE = "Three bedrooms open off the hall."


def fixture_payload(
    system: str,
    instruction: str,
    *,
    is_floor_plan: bool = True,
    text_regions: str = "many",
    narrative_text: str = DEFAULT_NARRATIVE,
    refine_confidence: float = 0.1,
) -> Any:
    """The fixture one pass expects, given its system prompt.

    Matched with `startswith` rather than equality because a provider without
    server-side schemas gets the schema appended to the system instruction.
    """
    pass_a, pass_b, pass_c = plan()

    if system.startswith(prompts.PREFLIGHT):
        return {
            "is_labelled_floor_plan": is_floor_plan,
            "visible_text_regions": text_regions,
            "level_guess": "main",
            "notes": None,
        }
    if system.startswith(prompts.PASS_A_REFINE):
        # Refinements come back less confident than the full-page read, so the
        # pipeline should keep the original values.
        space_id = instruction.split("space ")[1].split(".")[0].strip()
        return {
            "id": space_id,
            "label_verbatim": "REFINED",
            "dimension_text": None,
            "ceiling_note": None,
            "confidence": refine_confidence,
        }
    if system.startswith(prompts.PASS_A):
        return pass_a.model_dump(by_alias=True)
    if system.startswith(prompts.PASS_B):
        return pass_b.model_dump(by_alias=True)
    if system.startswith(prompts.PASS_C):
        return pass_c.model_dump(by_alias=True)
    if system.startswith(prompts.NARRATIVE):
        return narrative_text
    # An unknown prompt is a bug, not a fixture gap.
    raise AssertionError(f"unexpected system prompt: {system[:60]!r}")


@dataclass
class FakeUsage:
    total_input_tokens: int = 1200
    total_output_tokens: int = 300
    total_cached_tokens: int = 800
    total_thought_tokens: int = 450


@dataclass
class FakeError:
    code: str | None = None
    message: str | None = None


@dataclass
class FakeInteraction:
    output_text: str = ""
    status: str = "completed"
    errors: list[FakeError] = field(default_factory=list)
    usage: FakeUsage = field(default_factory=FakeUsage)


class FakeInteractions:
    def __init__(self, owner: "FakeGemini") -> None:
        self._owner = owner

    def create(self, **kwargs: Any) -> FakeInteraction:
        self._owner.calls.append(kwargs)
        owner = self._owner
        content = kwargs["input"]
        payload = fixture_payload(
            kwargs["system_instruction"],
            content[0]["text"] if content else "",
            is_floor_plan=owner.is_floor_plan,
            text_regions=owner.text_regions,
            narrative_text=owner.narrative_text,
            refine_confidence=owner.refine_confidence,
        )
        if isinstance(payload, str):
            return FakeInteraction(output_text=payload)
        return FakeInteraction(output_text=json.dumps(payload))


class FakeGemini:
    def __init__(
        self,
        *,
        is_floor_plan: bool = True,
        text_regions: str = "many",
        narrative_text: str = DEFAULT_NARRATIVE,
        refine_confidence: float = 0.1,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.is_floor_plan = is_floor_plan
        self.text_regions = text_regions
        self.narrative_text = narrative_text
        self.refine_confidence = refine_confidence
        self.interactions = FakeInteractions(self)

    def prompts_used(self) -> list[str]:
        return [c["system_instruction"] for c in self.calls]
