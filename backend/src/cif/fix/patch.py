"""Fixes as typed patch operations, a sanitiser, and the only code that applies them to a page.

A fix never runs code of its own: it is data validated by Pydantic and executed by APPLY_JS.
"""

import re
from html.parser import HTMLParser
from typing import Annotated, Literal

from playwright.sync_api import Page
from pydantic import BaseModel, Field

FORBIDDEN_TAGS = {"script", "iframe", "frame", "frameset", "object", "embed", "style", "link",
                  "meta", "base", "template"}
URL_SCHEME = re.compile(r"^\s*(javascript|vbscript|data:text/html)", re.IGNORECASE)
ATTR_NAME = re.compile(r"^[a-zA-Z_:][-a-zA-Z0-9_:.]*$")


class UnsafePatch(ValueError):
    pass


def check_attribute(name: str, value: str) -> None:
    lowered = name.lower()
    if not ATTR_NAME.match(name) or lowered.startswith(("on", "data-cif-")):
        raise UnsafePatch(f"attribute not allowed: {name}")
    if lowered == "srcdoc" or URL_SCHEME.match(re.sub(r"[\x00-\x20]", "", value or "")):
        raise UnsafePatch(f"unsafe value for {name}")


class _Sanitiser(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag in FORBIDDEN_TAGS:
            raise UnsafePatch(f"element not allowed: <{tag}>")
        for name, value in attrs:
            check_attribute(name, value or "")

    handle_startendtag = handle_starttag


def check_html(fragment: str) -> None:
    """Raise UnsafePatch if the fragment could run code or load another document."""
    parser = _Sanitiser()
    parser.feed(fragment)
    parser.close()


class _Op(BaseModel):
    model_config = {"extra": "forbid"}


class SetAttribute(_Op):
    op: Literal["set_attribute"]
    selector: str
    name: str
    value: str


class RemoveAttribute(_Op):
    op: Literal["remove_attribute"]
    selector: str
    name: str


class SetText(_Op):
    op: Literal["set_text"]
    selector: str
    text: str


class SetStyle(_Op):
    op: Literal["set_style"]
    selector: str
    property: str = Field(pattern=r"^-?[a-z][a-z-]*$")
    value: str


class InsertHtml(_Op):
    op: Literal["insert_html"]
    selector: str
    position: Literal["beforebegin", "afterbegin", "beforeend", "afterend"]
    html: str


class ReplaceHtml(_Op):
    op: Literal["replace_html"]
    selector: str
    html: str


class SetTitle(_Op):
    op: Literal["set_title"]
    title: str


Operation = Annotated[SetAttribute | RemoveAttribute | SetText | SetStyle | InsertHtml
                      | ReplaceHtml | SetTitle, Field(discriminator="op")]


class Patch(BaseModel):
    operations: list[Operation] = Field(min_length=1)


def check_safety(patch: Patch) -> None:
    """Raise UnsafePatch for anything that could run code, load a document, or touch our stamps."""
    for op in patch.operations:
        if isinstance(op, SetAttribute):
            check_attribute(op.name, op.value)
        elif isinstance(op, RemoveAttribute):
            check_attribute(op.name, "")
        elif isinstance(op, InsertHtml | ReplaceHtml):
            check_html(op.html)


# Applies a patch in the page. Every stamped element ([data-cif-id]) that was visible and exposed
# to assistive technology before the patch must still be so afterwards.
APPLY_JS = r"""(ops) => {
  const exposed = el => el === document.documentElement || (el.isConnected &&
    el.checkVisibility({visibilityProperty: true}) &&
    !el.closest('[aria-hidden="true"], [inert]'));
  const stamped = () => new Map([...document.querySelectorAll('[data-cif-id]')]
    .map(el => [el.dataset.cifId, el]));
  const before = new Map([...stamped()].map(([id, el]) => [id, exposed(el)]));
  const one = sel => {
    const found = document.querySelectorAll(sel);
    if (found.length !== 1) throw {kind: "not_applied", message: `${sel} matched ${found.length} elements`};
    return found[0];
  };
  try {
    for (const op of ops) {
      if (op.op === "set_title") { document.title = op.title; continue; }
      const el = one(op.selector);
      if (op.op === "set_attribute") el.setAttribute(op.name, op.value);
      else if (op.op === "remove_attribute") el.removeAttribute(op.name);
      else if (op.op === "set_text") el.textContent = op.text;
      else if (op.op === "set_style") el.style.setProperty(op.property, op.value);
      else if (op.op === "insert_html") el.insertAdjacentHTML(op.position, op.html);
      else if (op.op === "replace_html") {
        const t = document.createElement("template");
        t.innerHTML = op.html;
        if (t.content.children.length !== 1)
          throw {kind: "not_applied", message: "replace_html needs exactly one root element"};
        const root = t.content.firstElementChild;
        if (el.dataset.cifId) root.dataset.cifId = el.dataset.cifId;  // keep the identity stamp
        el.replaceWith(root);
      }
    }
  } catch (e) {
    return e.kind ? e : {kind: "not_applied", message: String(e)};
  }
  const now = stamped();
  const hidden = [...before].filter(([id, was]) => was && !(now.has(id) && exposed(now.get(id))))
    .map(([id]) => id);
  return hidden.length ? {kind: "unsafe", message: `patch hid or removed ${hidden.join(", ")}`}
                       : {kind: "applied"};
}"""


def apply_patch(page: Page, patch: Patch) -> dict:
    """Returns {"kind": "applied" | "not_applied" | "unsafe", "message"?: str}."""
    return page.evaluate(APPLY_JS, [op.model_dump() for op in patch.operations])
