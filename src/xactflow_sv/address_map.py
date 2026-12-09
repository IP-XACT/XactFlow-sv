"""address_map.py: what the metadata file adds to a component for its address map, beyond its
bus interfaces' bridges and address space references (see bus_interfaces.py).

- "addressSpaces": the component's address spaces, each an initiator interface's view of
  the addresses it reaches, of a given range and width.
- "parameters": new component parameters, which the module does not have, e.g. the base and
  size of each window of an interconnect, for a design to set per instance. They are not
  module parameters, as the module has no such parameter to pass them to.
- "parameterValues": a new default value for a parameter the module has, e.g. an
  interconnect's address table as an expression of those new parameters.

Values are IP-XACT expressions, written as strings ("32'h1000", "BASE + SIZE") or JSON numbers.
"""

from __future__ import annotations

import re
from typing import Optional

import ipxact

# Accepted keys of a metadata addressSpaces[] entry.
_SPACE_KEYS = ("range", "width", "addressUnitBits")

# A name as an instance or parameter name is written: a letter or "_", then letters, digits,
# "_", "." or "-".
_NAME = re.compile(r"[A-Za-z_][\w.\-]*")


def _is_expression(value: object) -> bool:
    """A non-empty string, or a JSON number other than a boolean."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, int) and not isinstance(value, bool)


def _expression(value: object) -> ipxact.Expression:
    """An IP-XACT expression from a metadata value: a string as written, or a JSON number."""
    return ipxact.Expression(value if isinstance(value, str) else str(value))


def _expression_error(what: str, value: object) -> Optional[str]:
    if _is_expression(value):
        return None
    return f"{what} must be an expression string or a number, got: {value!r}"


def build_address_spaces(entries: object, where: str) -> list[ipxact.AddressSpace]:
    """Build the metadata file's "addressSpaces", {name: {"range": ..., "width": ...,
    "addressUnitBits": ...}}, "addressUnitBits" being optional (8 when absent, per the
    standard). Raises ValueError with every problem found."""
    if entries is None:
        return []
    if not isinstance(entries, dict):
        raise ValueError(f"{where}: 'addressSpaces' must be a {{name: entry}} object, got: {entries!r}")
    errors = []
    for name, entry in entries.items():
        prefix = f"addressSpace '{name}':"
        if not _NAME.fullmatch(name):
            errors.append(f"{prefix} not a valid name, which starts with a letter or '_'")
        if not isinstance(entry, dict):
            errors.append(f"{prefix} entry must be an object, got: {entry!r}")
            continue
        unknown = [key for key in entry if key not in _SPACE_KEYS]
        if unknown:
            errors.append(f"{prefix} unknown key(s) {', '.join(unknown)} (expected: {', '.join(_SPACE_KEYS)})")
        for key in ("range", "width"):
            if key not in entry:
                errors.append(f"{prefix} missing '{key}'")
        for key in _SPACE_KEYS:
            problem = _expression_error(f"'{key}'", entry[key]) if key in entry else None
            if problem:
                errors.append(f"{prefix} {problem}")
    if errors:
        raise ValueError(f"{where}: invalid addressSpaces:\n  " + "\n  ".join(errors))
    return [
        ipxact.AddressSpace(
            name=name,
            range=_expression(entry["range"]),
            width=_expression(entry["width"]),
            address_unit_bits=_expression(entry["addressUnitBits"]) if "addressUnitBits" in entry else None,
        )
        for name, entry in entries.items()
    ]


def apply_parameters(
    new: object, values: object, params: list[dict], local_params: list[dict], where: str
) -> tuple[list[dict], list[dict]]:
    """Apply the metadata file's "parameters" and "parameterValues" to the module's parameters.

    Returns the module's overridable parameters, `params`, with the defaults "parameterValues"
    gives, and the new parameters "parameters" adds, as parameter dicts (see
    sv_parser.extract_parameters()). A new parameter cannot have a name the module already
    uses, and "parameterValues" can only give a parameter of the module, not a localparam,
    another default, so that a misspelled name is reported instead of giving a parameter
    nobody reads. Raises ValueError with every problem found.
    """
    by_name = {param["name"]: param for param in params}
    local_names = {param["name"] for param in local_params}
    errors = []

    for key, entries in (("parameters", new), ("parameterValues", values)):
        if entries is not None and not isinstance(entries, dict):
            errors.append(f"'{key}' must be a {{name: value}} object, got: {entries!r}")
    new_entries = new if isinstance(new, dict) else {}
    value_entries = values if isinstance(values, dict) else {}

    for name, value in new_entries.items():
        prefix = f"parameters '{name}':"
        if name in by_name:
            errors.append(f"{prefix} is a parameter of the module, give it another default with 'parameterValues'")
        elif name in local_names:
            errors.append(f"{prefix} is a localparam of the module")
        elif not _NAME.fullmatch(name):
            errors.append(f"{prefix} not a valid name, which starts with a letter or '_'")
        problem = _expression_error("its value", value)
        if problem:
            errors.append(f"{prefix} {problem}")

    for name, value in value_entries.items():
        prefix = f"parameterValues '{name}':"
        if name in local_names:
            errors.append(f"{prefix} is a localparam of the module, whose value cannot be changed")
        elif name not in by_name:
            found = ", ".join(by_name) if by_name else "none"
            errors.append(f"{prefix} is not a parameter of the module (found: {found})")
        problem = _expression_error("its value", value)
        if problem:
            errors.append(f"{prefix} {problem}")

    if errors:
        raise ValueError(f"{where}: invalid parameters:\n  " + "\n  ".join(errors))

    updated = [
        dict(param, value=_expression(value_entries[param["name"]]).value) if param["name"] in value_entries else param
        for param in params
    ]
    added = [
        {"name": name, "dataType": "", "value": _expression(value).value, "arrays": []}
        for name, value in new_entries.items()
    ]
    return updated, added
