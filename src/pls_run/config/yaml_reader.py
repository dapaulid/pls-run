"""Parsing a YAML file, stricter than yaml itself: duplicate keys are errors.

Loaded only when a file must really be parsed (see parse_cache.py), because
importing yaml is slow.
"""

from __future__ import annotations

import yaml

from .model import ConfigError

_loader: type[yaml.SafeLoader] | None = None


# --- Public API ---------------------------------------------------------------


def read_yaml(path: str, shown: str) -> object:
    loader = _yaml_loader()
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.load(f, Loader=loader)  # a safe loader, see _yaml_loader
    except OSError as e:
        raise ConfigError(f"{shown}: cannot read: {e.strerror}") from None
    except ConfigError as e:
        raise ConfigError(f"{shown}: {e}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{shown}: invalid YAML: {e}") from None


# --- Internals ----------------------------------------------------------------


def _yaml_loader() -> type[yaml.SafeLoader]:
    global _loader
    if _loader is None:
        base = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # the C loader is faster

        class Loader(base):  # type: ignore[misc, valid-type]  # base is known only at run time
            pass

        Loader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_without_duplicates
        )
        _loader = Loader
    return _loader


def _mapping_without_duplicates(
    loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False
) -> dict:
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ConfigError(f"line {key_node.start_mark.line + 1}: duplicate key '{key}'")
        seen.add(key)
    return loader.construct_mapping(node, deep)
