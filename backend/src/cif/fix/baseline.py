"""Rule-based template fixer: deterministic baseline without an LLM.

Applies standard, naive fixes for common accessibility rules.
Used as an evaluation baseline to compare against LLM-generated fixes.
"""

from cif.fix.patch import (
    Patch,
    RemoveAttribute,
    SetAttribute,
    SetStyle,
    SetText,
    SetTitle,
)


def baseline_fix(rule: str, target: list[str], html: str = "") -> Patch | None:
    """Return a naive template Patch for a rule violation, or None if no template exists."""
    if not target or len(target) != 1:
        return None
    sel = target[0]

    match rule:
        case "image-alt":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="alt", value="")])
        case "input-image-alt":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="alt", value="Submit")])
        case "link-name":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="aria-label", value="Link")])
        case "button-name":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="aria-label", value="Button")])
        case "label":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="aria-label", value="Input")])
        case "select-name":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="aria-label", value="Select")])
        case "frame-title":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="title", value="Frame")])
        case "html-has-lang":
            return Patch(operations=[SetAttribute(op="set_attribute", selector="html", name="lang", value="en")])
        case "document-title":
            return Patch(operations=[SetTitle(op="set_title", title="Document")])
        case "aria-hidden-focus":
            return Patch(operations=[RemoveAttribute(op="remove_attribute", selector=sel, name="aria-hidden")])
        case "tabindex":
            return Patch(operations=[RemoveAttribute(op="remove_attribute", selector=sel, name="tabindex")])
        case "autocomplete-valid":
            return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="autocomplete", value="off")])
        case "color-contrast":
            return Patch(operations=[SetStyle(op="set_style", selector=sel, property="color", value="#000000")])
        case "aria-valid-attr-value":
            # For aria-expanded="yes", setting to "false" is a valid boolean state.
            if "aria-expanded" in html:
                return Patch(operations=[SetAttribute(op="set_attribute", selector=sel, name="aria-expanded", value="false")])
            return None
        case "empty-heading":
            return Patch(operations=[SetText(op="set_text", selector=sel, text="Heading")])
        case _:
            return None
