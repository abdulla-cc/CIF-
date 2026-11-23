"""Keyword baseline rule for judging alt text without a vision model.

Used as a deterministic benchmark comparison against the multimodal LLM judge.
"""

import re
from typing import Literal

Verdict = Literal["good", "inadequate", "should_be_decorative"]

GENERIC_WORDS = {
    "image", "photo", "picture", "graphic", "icon", "logo", "pic", "photograph",
    "placeholder", "thumbnail", "banner", "art", "untitled", "temp", "drawing",
    "illustration", "figure", "clipart", "avatar", "preview",
}

DECORATIVE_HINTS = {
    "border", "spacer", "decoration", "divider", "separator", "rule", "line",
    "ornament", "corner", "background", "bg", "flourish", "pattern",
}

FILE_EXT_RE = re.compile(r"\.(png|jpe?g|gif|svg|webp|bmp|tiff|ico)$", re.IGNORECASE)
FILE_NAME_RE = re.compile(
    r"^(img|dsc|dcim|photo|pic|screenshot|scan|canvas|untitled)[-_0-9]+(\.[a-z0-9]+)?$",
    re.IGNORECASE,
)


def baseline_judge_alt(
    alt: str,
    src: str = "",
    surrounding_text: str = "",
) -> tuple[Verdict, str]:
    """Judge alt text using simple deterministic keyword rules.

    Returns:
        (verdict, reason)
    """
    clean_alt = alt.strip()
    lowered_alt = clean_alt.lower()

    # 1. Check if src or surrounding indicates decorative element
    src_lower = src.lower()
    combined_hints = f"{src_lower} {surrounding_text.lower()}"
    is_likely_decorative = any(hint in combined_hints for hint in DECORATIVE_HINTS)

    if is_likely_decorative and clean_alt:
        return (
            "should_be_decorative",
            f"Image appears to be decorative based on '{src or 'context'}', but has non-empty alt text.",
        )

    # If it's explicitly marked empty and hints indicate decorative
    if not clean_alt:
        if is_likely_decorative:
            return ("good", "Decorative image correctly marked with empty alt text.")
        return ("inadequate", "Alt text is empty or missing on a non-decorative image.")

    # 2. Check for filename patterns
    if FILE_EXT_RE.search(clean_alt) or FILE_NAME_RE.match(clean_alt):
        return ("inadequate", f"Alt text appears to be a raw file name ('{clean_alt}').")

    # 3. Check for generic placeholder words
    # Remove punctuation for single-word checks
    stripped_words = re.findall(r"\w+", lowered_alt)
    if not stripped_words:
        return ("inadequate", "Alt text contains only punctuation.")

    if len(stripped_words) == 1 and stripped_words[0] in GENERIC_WORDS:
        return ("inadequate", f"Alt text uses a generic placeholder word ('{clean_alt}').")

    # 4. Check for very short strings
    if len(clean_alt) <= 2:
        return ("inadequate", f"Alt text is too short to be descriptive ('{clean_alt}').")

    # 5. Redundant prefix checks like "image of..." or "photo of..."
    if lowered_alt.startswith(("image of ", "photo of ", "picture of ", "graphic of ")):
        # Still considered inadequate because assistive tech already announces "image"
        # but let's see if the rest has substance. In strict accessibility, "image of" is a warning,
        # but if it continues with good description, could be suboptimal or inadequate.
        # As a keyword baseline, flag it as inadequate.
        return ("inadequate", f"Alt text contains redundant 'image of' prefix: '{clean_alt}'.")

    # Default assumption for baseline
    return ("good", "Alt text appears descriptive.")
