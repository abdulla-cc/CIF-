"""A scripted provider for tests: returns or raises the given items in order, never calls a network."""

from cif.llm.base import Reply


class FakeProvider:
    def __init__(self, *script, model: str = "fake"):
        self.model = model
        self.script = list(script)  # each item: a reply text (str) or an exception to raise
        self.prompts: list[str] = []

    def generate(self, prompt: str, schema: dict, images: list[tuple[str, bytes]]) -> Reply:
        self.prompts.append(prompt)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return Reply(text=item, input_tokens=10, output_tokens=5)
