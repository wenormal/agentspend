"""One strict YAML reader for the price file and the budgets file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentspend.fmt import one_line


class YamlError(ValueError):
    """A YAML file cannot be read. The message is the reason."""


class RepeatedKey(YamlError):
    """A key stands twice in one mapping.

    where is the way down to that mapping: keys and list positions from 0.
    """

    def __init__(self, key: str, where: tuple) -> None:
        super().__init__(f"key given twice: {one_line(key)}")
        self.where = where


def read_yaml(path: str | Path) -> Any:
    """The data in a YAML file, or None for an empty one.

    A repeated key would silently replace a price, a cap or a whole list, so
    it is an error anywhere in the file.
    """
    import yaml

    def no_repeats(node: Any, where: tuple, done: set) -> None:
        if id(node) in done:
            return
        done.add(id(node))
        if isinstance(node, yaml.MappingNode):
            seen = set()
            for key, value in node.value:
                name = key.value if isinstance(key, yaml.ScalarNode) else None
                if name is not None:
                    if name in seen:
                        raise RepeatedKey(name, where)
                    seen.add(name)
                no_repeats(value, (*where, name), done)
        elif isinstance(node, yaml.SequenceNode):
            for position, item in enumerate(node.value):
                no_repeats(item, (*where, position), done)

    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise YamlError(f"cannot read file ({exc.strerror})") from None
    except UnicodeDecodeError:
        raise YamlError("not valid UTF-8") from None
    try:
        loader = yaml.SafeLoader(text)
        try:
            node = loader.get_single_node()
            if node is None:
                return None
            no_repeats(node, (), set())
            return loader.construct_document(node)
        finally:
            loader.dispose()
    except YamlError:
        raise
    except (yaml.YAMLError, ValueError, TypeError, KeyError, AttributeError,
            OverflowError, RecursionError):
        raise YamlError("not valid YAML") from None
