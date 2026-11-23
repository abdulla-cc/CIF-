"""Vision model alt-text judge: evaluates image + alt + context using Gemini multimodal API."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from cif.llm.base import Client, LLMError

PROMPT_FILE = Path(__file__).parent / "prompts" / "judge_v1.txt"
PROMPT_TEMPLATE = PROMPT_FILE.read_text(encoding="utf-8")

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB cap per image


class AltJudgment(BaseModel):
    verdict: Literal["good", "inadequate", "should_be_decorative"]
    reason: str = Field(description="A 1-2 sentence evaluation.")
    suggested_alt: str | None = Field(default=None, description="Suggested replacement alt or empty string.")


def format_judge_prompt(alt: str, context: str = "") -> str:
    return PROMPT_TEMPLATE.format(
        alt=alt or "(empty)",
        context=context or "No surrounding text provided.",
    )


def judge_alt(
    image_bytes: bytes,
    mime_type: str,
    alt: str,
    context: str = "",
    client: Client | None = None,
    run: int = 0,
) -> AltJudgment:
    """Judge an image's alt text with a multimodal LLM.

    Raises:
        ValueError: if image exceeds maximum allowed size.
        LLMError: if client fails or returns invalid response.
    """
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ValueError(
            f"Image size ({len(image_bytes)} bytes) exceeds maximum limit of {MAX_IMAGE_BYTES} bytes"
        )

    if client is None:
        raise ValueError("A configured LLM Client is required to run the vision judge")

    prompt = format_judge_prompt(alt=alt, context=context)
    images = [(mime_type, image_bytes)]
    judgment, _ = client.structured(prompt, AltJudgment, images=images, run=run)
    return judgment
