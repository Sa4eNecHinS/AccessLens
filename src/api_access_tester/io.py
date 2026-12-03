"""Local, bounded YAML/JSON input and non-overwriting output."""

from pathlib import Path

import yaml

MAX_BYTES = 2 * 1024 * 1024


class InputError(ValueError):
    """An input or output problem safe to show in the CLI."""


class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise InputError("YAML aliases are unsupported")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, (str, int)) or isinstance(key, bool):
                raise InputError("mapping keys must be strings or integers")
            if key in result:
                raise InputError("duplicate mapping key")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def load_mapping(path: Path, label: str) -> dict:
    try:
        if not path.is_file():
            raise InputError(f"{label}: expected a regular local file")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except InputError:
        raise
    except (OSError, ValueError):
        raise InputError(f"{label}: cannot read input") from None
    return decode_mapping(data, label)


def decode_mapping(data: bytes, label: str) -> dict:
    if len(data) > MAX_BYTES:
        raise InputError(f"{label}: exceeds the 2 MiB limit")
    try:
        result = yaml.load(data.decode("utf-8-sig"), Loader=StrictLoader)
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        if isinstance(exc, InputError):
            detail = str(exc)
        else:
            mark = getattr(exc, "problem_mark", None)
            detail = f"invalid YAML/JSON near line {mark.line + 1}" if mark else "cannot read input"
        raise InputError(f"{label}: {detail}") from None
    if not isinstance(result, dict):
        raise InputError(f"{label}: expected a mapping")
    return result


def write_new(path: Path, content: str | bytes) -> None:
    data = content.encode("utf-8") if isinstance(content, str) else content
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        raise InputError("output already exists; choose a different --output") from None
    except OSError:
        raise InputError("cannot write output; check parent directory and permissions") from None
