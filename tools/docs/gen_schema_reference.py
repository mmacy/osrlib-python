"""Generate the command and event schema reference from the registries themselves.

Runs under mkdocs-gen-files at build time. It writes one page per command and event class,
sourced from `ALL_COMMAND_CLASSES` and `ALL_EVENT_CLASSES`, so a class added to a registry
appears here with no further wiring. It also writes the two raw artifacts, `commands.json`
and `events.json`, which contain the discriminated-union JSON Schemas an agent framework or
API consumer loads directly.

Each schema is the one the library returns, from `model_json_schema()` or
`TypeAdapter(...).json_schema()`. osrlib gives every property the docstring of its field, gives
every model and enum the text of its class docstring before the first section followed by its
`Modes:`, `Rejections:`, and `Events:` sections, and reduces each mkdocstrings cross-reference
in a description to its label, so the site publishes the same schemas that a program using
osrlib gets from those calls.
"""

import json

import mkdocs_gen_files
from pydantic import TypeAdapter

from osrlib.crawl.commands import ALL_COMMAND_CLASSES, AnyCommand, Command
from osrlib.crawl.events import ALL_EVENT_CLASSES, KERNEL_EVENT_CLASSES, AnyEvent


def _crossref(cls: type) -> str:
    return f"[`{cls.__name__}`][{cls.__module__}.{cls.__name__}]"


def _schema_block(cls: type) -> str:
    schema = cls.model_json_schema()  # type: ignore[attr-defined]
    return f"```json\n{json.dumps(schema, indent=2)}\n```\n"


def _summary_line(cls: type) -> str:
    doc = cls.__doc__ or ""
    return doc.strip().splitlines()[0] if doc.strip() else ""


def _modes(cls: type[Command]) -> str:
    """The class's `allowed_modes`, with a note when a ruleset option adds modes to them.

    A class that overrides `Command.allowed_modes_under` is legal in more modes under some rulesets, and its description
    says which, so the note points there.
    """
    modes = ", ".join(f"`{mode.value}`" for mode in sorted(cls.allowed_modes))
    if cls.allowed_modes_under.__func__ is Command.allowed_modes_under.__func__:
        return modes
    return f"{modes} (a ruleset option adds modes: see {_crossref(cls)})"


def _sent_by(cls: type[Command]) -> str:
    """The class's `command_kind`, as a code span."""
    return f"`{cls.command_kind.value}`"


def _order(cls: type[Command]) -> str:
    """The class's `command_order` with the fields that decide it, or a dash for a command that orders nobody."""
    if cls.command_order is None:
        return "-"
    order = f"`{cls.command_order.value}`"
    fields = ", ".join(f"`{path}`" for path in cls.command_order_fields)
    return f"{order} ({fields})" if fields else order


# Commands: one page each, alphabetical.

command_lines = ["- [Overview](index.md)"]
for cls in sorted(ALL_COMMAND_CLASSES, key=lambda c: c.__name__):
    name = cls.__name__
    command_lines.append(f"- [{name}]({name}.md)")
    modes = _modes(cls)
    with mkdocs_gen_files.open(f"reference/commands/{name}.md", "w") as page:
        page.write(f"# {name}\n\n")
        page.write(f"{_summary_line(cls)}\n\n")
        page.write(f"Full documentation: {_crossref(cls)}. ")
        page.write(f"Wire type: `{cls.model_fields['command_type'].default}`.\n\n")
        page.write(f"**Legal session modes:** {modes}\n\n")
        page.write(f"**Kind:** {_sent_by(cls)}\n\n")
        if cls.command_order is not None:
            page.write(f"**Whose order:** {_order(cls)}\n\n")
        page.write("## JSON Schema\n\n")
        page.write(_schema_block(cls))

with mkdocs_gen_files.open("reference/commands/index.md", "w") as index:
    index.write("# Command schemas\n\n")
    index.write(
        "One page per command in the engine's registry, each carrying the model's JSON Schema, "
        "the session modes that accept it, whether players or the referee send it "
        "([`Command.command_kind`][osrlib.crawl.commands.Command.command_kind]), and whose order it is "
        "([`Command.command_order`][osrlib.crawl.commands.Command.command_order]) with the fields that decide "
        "([`Command.command_order_fields`][osrlib.crawl.commands.Command.command_order_fields]). "
        "The complete command surface as a single "
        "discriminated union (keyed on `command_type`) is downloadable as "
        "[commands.json](commands.json). Load it as a tool definition or validate requests "
        "against it without scraping these pages.\n\n"
    )
    index.write("| Command | Wire type | Legal modes | Kind | Whose order |\n|---|---|---|---|---|\n")
    for cls in sorted(ALL_COMMAND_CLASSES, key=lambda c: c.__name__):
        wire = cls.model_fields["command_type"].default
        modes = _modes(cls)
        index.write(f"| [{cls.__name__}]({cls.__name__}.md) | `{wire}` | {modes} | {_sent_by(cls)} | {_order(cls)} |\n")

with mkdocs_gen_files.open("reference/commands/SUMMARY.md", "w") as summary:
    summary.write("\n".join(command_lines) + "\n")

with mkdocs_gen_files.open("reference/commands/commands.json", "w") as artifact:
    commands_schema = TypeAdapter(AnyCommand).json_schema()
    artifact.write(json.dumps(commands_schema, indent=2) + "\n")


# Events: one page each, grouped kernel/crawl in the nav.

_KERNEL = set(KERNEL_EVENT_CLASSES)

event_lines = ["- [Overview](index.md)"]
for group_title, members in (
    ("Kernel events", [c for c in ALL_EVENT_CLASSES if c in _KERNEL]),
    ("Crawl events", [c for c in ALL_EVENT_CLASSES if c not in _KERNEL]),
):
    event_lines.append(f"- {group_title}")
    for cls in sorted(members, key=lambda c: c.__name__):
        name = cls.__name__
        event_lines.append(f"    - [{name}]({name}.md)")
        with mkdocs_gen_files.open(f"reference/events/{name}.md", "w") as page:
            page.write(f"# {name}\n\n")
            page.write(f"{_summary_line(cls)}\n\n")
            page.write(f"Full documentation: {_crossref(cls)}. ")
            page.write(f"Wire type: `{cls.model_fields['event_type'].default}`.\n\n")
            page.write(f"**Default visibility:** `{cls.model_fields['visibility'].default.value}`\n\n")
            if cls.allowed_codes:
                codes = ", ".join(f"[`{code}`](../message-codes.md)" for code in sorted(cls.allowed_codes))
                page.write(f"**Message codes:** {codes}\n\n")
            page.write("## JSON Schema\n\n")
            page.write(_schema_block(cls))

with mkdocs_gen_files.open("reference/events/index.md", "w") as index:
    index.write("# Event schemas\n\n")
    index.write(
        "One page per event in the engine's registry (the kernel events the rules resolutions "
        "emit, and the crawl events the session framework adds), each carrying the model's JSON "
        "Schema, its default visibility, and its message codes. The complete event surface as a "
        "single discriminated union (keyed on `event_type`) is downloadable as "
        "[events.json](events.json).\n\n"
    )
    for group_title, members in (
        ("Kernel events", [c for c in ALL_EVENT_CLASSES if c in _KERNEL]),
        ("Crawl events", [c for c in ALL_EVENT_CLASSES if c not in _KERNEL]),
    ):
        index.write(f"## {group_title}\n\n")
        index.write("| Event | Wire type | Default visibility |\n|---|---|---|\n")
        for cls in sorted(members, key=lambda c: c.__name__):
            wire = cls.model_fields["event_type"].default
            visibility = cls.model_fields["visibility"].default.value
            index.write(f"| [{cls.__name__}]({cls.__name__}.md) | `{wire}` | `{visibility}` |\n")
        index.write("\n")

with mkdocs_gen_files.open("reference/events/SUMMARY.md", "w") as summary:
    summary.write("\n".join(event_lines) + "\n")

with mkdocs_gen_files.open("reference/events/events.json", "w") as artifact:
    events_schema = TypeAdapter(AnyEvent).json_schema()
    artifact.write(json.dumps(events_schema, indent=2) + "\n")
