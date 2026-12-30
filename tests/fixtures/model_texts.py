"""Every text a server gives a client for its model, and where it stands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastmcp import FastMCP


class ModelText(NamedTuple):
    """One text; *where* names its component, and the parameter if it has one."""

    kind: str
    where: str
    text: str


def _described(schema: Any, where: str) -> Iterator[ModelText]:
    """Every ``description`` in a JSON schema, at any depth."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "description" and isinstance(value, str):
                yield ModelText("parameter", where, value)
            else:
                yield from _described(value, f"{where}.{key}")
    elif isinstance(schema, list):
        for index, item in enumerate(schema):
            yield from _described(item, f"{where}[{index}]")


async def model_texts(server: FastMCP) -> list[ModelText]:
    """List the texts as they go to a client, without starting the server.

    A component without a description has an empty text.
    """
    texts = [ModelText("instructions", "server", server.instructions or "")]
    for component in await server.list_tools(run_middleware=False):
        tool = component.to_mcp_tool()
        texts.append(ModelText("tool", tool.name, tool.description or ""))
        texts += _described(tool.input_schema, tool.name)
    for found in await server.list_resources(run_middleware=False):
        resource = found.to_mcp_resource()
        texts.append(
            ModelText("resource", str(resource.uri), resource.description or "")
        )
    for pattern in await server.list_resource_templates(run_middleware=False):
        template = pattern.to_mcp_template()
        texts.append(
            ModelText("template", template.uri_template, template.description or "")
        )
    for asked in await server.list_prompts(run_middleware=False):
        prompt = asked.to_mcp_prompt()
        texts.append(ModelText("prompt", prompt.name, prompt.description or ""))
        texts += [
            ModelText("argument", f"{prompt.name}.{arg.name}", arg.description or "")
            for arg in prompt.arguments or []
        ]
    return texts
