"""bus_interfaces.py: build ipxact.BusInterface objects from the metadata file's busInterfaces.

Everything here is derived from the metadata file's "busInterfaces" object, not from parsing
the SystemVerilog itself (see sv_parser.py for that); it is deliberately the only source of
truth for a bus interface's VLNV and mode, with no guessing from port/modport names.
"""

from __future__ import annotations

import re
from typing import Optional

import ipxact

from .address_map import _expression, _is_expression

# Accepted values for a metadata busInterfaces[].mode field, compared case-insensitively.
_MODE_MAP = {
    "initiator": ipxact.InterfaceMode.INITIATOR,
    "master": ipxact.InterfaceMode.INITIATOR,
    "target": ipxact.InterfaceMode.TARGET,
    "slave": ipxact.InterfaceMode.TARGET,
    "system": ipxact.InterfaceMode.SYSTEM,
    "mirroredinitiator": ipxact.InterfaceMode.MIRRORED_INITIATOR,
    "mirroredmaster": ipxact.InterfaceMode.MIRRORED_INITIATOR,
    "mirroredtarget": ipxact.InterfaceMode.MIRRORED_TARGET,
    "mirroredslave": ipxact.InterfaceMode.MIRRORED_TARGET,
    "mirroredsystem": ipxact.InterfaceMode.MIRRORED_SYSTEM,
    "monitor": ipxact.InterfaceMode.MONITOR,
}

# Modes whose IP-XACT element requires a "group" (the bus definition's system group).
_GROUP_MODES = (ipxact.InterfaceMode.SYSTEM, ipxact.InterfaceMode.MIRRORED_SYSTEM)

# Accepted keys of a metadata busInterfaces[] entry.
_ENTRY_KEYS = (
    "bus",
    "mode",
    "ports",
    "interfacePort",
    "memoryMap",
    "group",
    "monitoredMode",
    "transparentBridges",
    "addressSpace",
    "baseAddress",
)


# A physical port with a bit selection: a port name, any struct field names after it, then one
# [left:right] or [bit], e.g. "host_addr_i[63:32]" or "bus_req_i.paddr[7:0]".
_SELECTED_PORT = re.compile(r"(?P<path>[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)*)\[(?P<select>[^\[\]]*)\]")
# The colon between the two bounds, not one of the "::" of a package-scoped name.
_RANGE_COLON = re.compile(r"(?<!:):(?!:)")


def _split_physical(physical: str, where: str) -> tuple[str, list[str], Optional[tuple[str, str]]]:
    """Split a "ports" value into its port name, its struct field path and its bit selection,
    (left, right), or None for the whole port or field. A single bit [n] gives (n, n).

    The bounds are kept as written, as IP-XACT expressions: "host_addr_i[2*W-1:W]" gives
    ("2*W-1", "W"). Raises ValueError, starting with `where`, for a selection that is not one
    [left:right] or [bit] at the end.
    """
    if "[" not in physical and "]" not in physical:
        port_name, *sub_path = physical.split(".")
        return port_name, sub_path, None
    match = _SELECTED_PORT.fullmatch(physical)
    if match is None:
        raise ValueError(
            f"{where} '{physical}', which is not a port name, with any '.field' after it, followed "
            "by one [left:right] or [bit] selection"
        )
    port_name, *sub_path = match["path"].split(".")
    return port_name, sub_path, _bounds(match["select"], f"{where} '{physical}'")


# A logical port with a range: a logical port name, then one [left:right] or [bit].
_SELECTED_LOGICAL = re.compile(r"(?P<name>[A-Za-z_][\w$]*)\[(?P<select>[^\[\]]*)\]")


def _split_logical(logical: str, where: str) -> tuple[str, Optional[tuple[str, str]]]:
    """Split a "ports" key into its logical port name and its range, (left, right), or None for
    the whole logical port: "PADDR[10:0]" gives ("PADDR", ("10", "0")), as _split_physical()
    does for a physical port. Raises ValueError, starting with `where`, for a range that is not
    one [left:right] or [bit] at the end."""
    if "[" not in logical and "]" not in logical:
        return logical, None
    match = _SELECTED_LOGICAL.fullmatch(logical)
    if match is None:
        raise ValueError(
            f"{where} '{logical}', which is not a logical port name followed by one [left:right] or [bit] range"
        )
    return match["name"], _bounds(match["select"], f"{where} '{logical}'")


def _bounds(select: str, where: str) -> tuple[str, str]:
    """The (left, right) bounds of the text between the brackets of a selection, a single bit
    [n] giving (n, n). Raises ValueError, starting with `where`, if it is not one."""
    if re.search(r"[+-]:", select):
        raise ValueError(f"{where}, an indexed part-select, which is not supported: write the bounds as [left:right]")
    bounds = [bound.strip() for bound in _RANGE_COLON.split(select)]
    if len(bounds) > 2 or not all(bounds):
        raise ValueError(f"{where}, whose selection is not [left:right] or [bit]")
    return bounds[0], bounds[-1]


def _range(select: tuple[str, str]) -> ipxact.Range:
    return ipxact.Range(left=ipxact.Expression(select[0]), right=ipxact.Expression(select[1]))


def _part_select(select: tuple[str, str]) -> ipxact.PartSelect:
    return ipxact.PartSelect(range=_range(select))


def _select_problem(target: dict, is_port: bool, select: tuple[str, str]) -> Optional[str]:
    """Why bits `select` cannot be selected from `target`, a port dict (`is_port`) or a struct
    field dict, or None if they can. Bounds are checked only when they and the target's
    dimension are plain numbers."""
    if (is_port and target["is_struct"]) or (not is_port and target["kind"] != "wire"):
        return "is a struct or union: map one of its fields instead"
    if target["unpacked_dims"]:
        return "is an unpacked array, from which a selection is not supported"
    if not target["packed_dims"]:
        return "is a single bit: map it whole"
    if len(target["packed_dims"]) > 1:
        return "has more than one packed dimension, from which a selection is not supported"
    numbers = [_integer(bound) for bound in (*target["packed_dims"][0], *select)]
    known = [number for number in numbers if number is not None]
    if len(known) < len(numbers):
        return None
    declared_left, declared_right, left, right = known
    low, high = min(declared_left, declared_right), max(declared_left, declared_right)
    if not (low <= left <= high and low <= right <= high):
        return f"is [{declared_left}:{declared_right}], which does not hold [{left}:{right}]"
    if left != right and (left > right) != (declared_left > declared_right):
        return f"is [{declared_left}:{declared_right}], so its bounds go the other way: [{right}:{left}]"
    return None


def _integer(text: object) -> Optional[int]:
    """The value of a plain decimal number, or None for anything else (an expression)."""
    return int(text) if isinstance(text, str) and text.strip().isdigit() else None


def _mode(value: object) -> Optional[ipxact.InterfaceMode]:
    return _MODE_MAP.get(value.lower()) if isinstance(value, str) else None


def _parse_vlnv(vlnv: object, what: str) -> ipxact.VLNVRef:
    """Parse a 'vendor:library:name:version' string into a VLNVRef."""
    if isinstance(vlnv, str):
        try:
            parsed = ipxact.VLNV.parse(vlnv)
        except ValueError:
            parsed = None
    else:
        parsed = None
    if parsed is None:
        raise ValueError(f"{what} must be a 'vendor:library:name:version' VLNV string, got: {vlnv!r}")
    return ipxact.VLNVRef(vendor=parsed.vendor, library=parsed.library, name=parsed.name, version=parsed.version)


def build_bus_interfaces(bus_interfaces: dict[str, dict], memory_map_names: list[str]) -> list[ipxact.BusInterface]:
    """Build every ipxact.BusInterface from the metadata file's busInterfaces.

    A target interface references the memory map named by its "memoryMap". When the
    component has exactly one target interface and one memory map, a target interface
    without "memoryMap" references that memory map by default, unless it is a transparent
    bridge (the IEEE 1685-2022 schema allows a target either a memory map or bridges).
    """
    targets = [
        name
        for name, iface in bus_interfaces.items()
        if _mode(iface.get("mode")) == ipxact.InterfaceMode.TARGET and not iface.get("transparentBridges")
    ]
    default_memory_map = memory_map_names[0] if len(targets) == 1 and len(memory_map_names) == 1 else None
    return [
        build_bus_interface(name, iface, iface.get("memoryMap") or (default_memory_map if name in targets else None))
        for name, iface in bus_interfaces.items()
    ]


def build_bus_interface(name: str, iface: dict, memory_map_ref: Optional[str] = None) -> ipxact.BusInterface:
    """Build one ipxact.BusInterface from a metadata-file busInterfaces[name] entry.

    Either a discrete-signal mapping:

        <interface-name>: {
            "bus":   "<vendor>:<library>:<bus-def-name>:<version>",
            "mode":  "<mode>",
            "ports": {"<LOGICAL_NAME>": "<physical_port_name>", ...}
        }

    where a physical port can be followed by struct field names ("bus_req_i.paddr", written as
    subPortReferences) and then by one bit selection, [left:right] or [bit] (written as a
    partSelect): "host_addr_i[63:32]" maps the logical port onto those bits only. A logical
    port can be followed by a range the same way (written as its range): "PADDR[10:0]" maps
    only those bits of the logical port,

    or a reference to a genuine SV `interface`-typed port, which already groups its own
    signals so no port-level mapping is needed:

        <interface-name>: {
            "bus":           "<vendor>:<library>:<bus-def-name>:<version>",
            "mode":          "<mode>",
            "interfacePort": "<physical_port_name>"
        }

    "mode" is one of the _MODE_MAP keys. A "system" or "mirroredSystem" entry also gives its
    "group", and a "monitor" entry its "monitoredMode" (the mode of the monitored
    interface) and, when that is a system mode, its "group". `memory_map_ref` is the memory
    map a target interface references.

    The address map, both optional: a target entry's "transparentBridges" lists the initiator
    interfaces of this component it reaches through a transparent bridge (IEEE 1685-2022
    6.7.6.2), one transparentBridge each; an initiator entry's "addressSpace" names the address
    space it maps to (an "addressSpaces" entry of the metadata file), at offset "baseAddress",
    an IP-XACT expression, if given.

    The abstraction definition is derived by convention as "<bus-def-name>_rtl" at the same
    vendor/library/version as "bus". The entry's keys and the syntax of a bit selection are
    checked here, raising ValueError, as in validate_bus_interfaces; physical port existence,
    selection bounds and mapping completeness are not.
    """
    mode = _mode(iface.get("mode"))
    if mode is None:
        raise ValueError(f"busInterface '{name}': unknown mode '{iface.get('mode')}' (expected {_modes_text()})")
    errors = _entry_key_errors(name, iface, [memory_map_ref] if memory_map_ref else [])
    if errors:
        raise ValueError("; ".join(errors))

    bus_type = _parse_vlnv(iface.get("bus"), f"busInterface '{name}' bus")

    abstraction_types = []
    if not iface.get("interfacePort"):
        abstraction_ref = ipxact.VLNVRef(
            vendor=bus_type.vendor,
            library=bus_type.library,
            name=f"{bus_type.name}_rtl",
            version=bus_type.version,
        )
        port_maps = []
        for logical, physical in (iface.get("ports") or {}).items():
            where = f"busInterface '{name}': logical port '{logical}' maps to"
            logical_name, logical_range = _split_logical(logical, f"busInterface '{name}': logical port")
            port_name, sub_path, select = _split_physical(physical, where)
            sub_port_refs = [ipxact.SubPortReference(sub_port_ref=field) for field in sub_path]
            part_select = _part_select(select) if select else None
            if part_select and sub_port_refs:
                # The selection is of the field, so it goes in the field's subPortReference.
                sub_port_refs[-1].part_select = part_select
                part_select = None
            port_maps.append(
                ipxact.PortMap(
                    logical_port=logical_name,
                    logical_range=_range(logical_range) if logical_range else None,
                    physical_port=port_name,
                    part_select=part_select,
                    sub_port_refs=sub_port_refs,
                )
            )
        abstraction_types = [ipxact.AbstractionType(abstraction_ref=abstraction_ref, port_maps=port_maps)]

    Mode = ipxact.InterfaceMode
    # "group" and "monitoredMode" are there when their mode needs them, see _entry_key_errors.
    return ipxact.BusInterface(
        name=name,
        bus_type=bus_type,
        mode=mode,
        abstraction_types=abstraction_types,
        initiator=(
            ipxact.InitiatorInterface(
                address_space_ref=iface.get("addressSpace"),
                base_address=_expression(iface["baseAddress"]) if "baseAddress" in iface else None,
            )
            if mode == Mode.INITIATOR
            else None
        ),
        target=(
            ipxact.TargetInterface(
                memory_map_ref=memory_map_ref,
                transparent_bridges=[
                    ipxact.TransparentBridge(initiator_ref=initiator)
                    for initiator in iface.get("transparentBridges") or []
                ],
            )
            if mode == Mode.TARGET
            else None
        ),
        system=ipxact.SystemInterface(group=iface["group"]) if mode == Mode.SYSTEM else None,
        mirrored_initiator=ipxact.MirroredInitiatorInterface() if mode == Mode.MIRRORED_INITIATOR else None,
        mirrored_target=ipxact.MirroredTargetInterface() if mode == Mode.MIRRORED_TARGET else None,
        mirrored_system=ipxact.SystemInterface(group=iface["group"]) if mode == Mode.MIRRORED_SYSTEM else None,
        monitor=(
            ipxact.MonitorInterface(
                interface_mode=_MODE_MAP[iface["monitoredMode"].lower()], group=iface.get("group")
            )
            if mode == Mode.MONITOR
            else None
        ),
    )


def _modes_text() -> str:
    return "/".join(_MODE_MAP)


def _missing_field(sub_ports: list[dict], path: list[str]) -> Optional[str]:
    """The first name of `path` (a field path into a struct port) that is not a field, or None."""
    for name in path:
        sub_port = next((s for s in sub_ports if s["name"] == name), None)
        if sub_port is None:
            return name
        sub_ports = sub_port.get("sub_ports", [])
    return None


def _field(port: dict, path: list[str]) -> Optional[dict]:
    """The port itself for an empty `path`, else the struct field `path` names, or None when the
    port's fields are not known (its typedef is not resolved)."""
    target: Optional[dict] = port
    for name in path:
        fields = target.get("sub_ports", []) if target is not None else []
        target = next((field for field in fields if field["name"] == name), None)
    return target


def validate_bus_interfaces(
    bus_interfaces: dict[str, dict],
    ports: list[dict],
    memory_map_names: Optional[list[str]] = None,
    address_space_names: Optional[list[str]] = None,
) -> None:
    """Verify the metadata file's busInterfaces against the parsed module.

    - Every entry only uses known keys, and the keys its mode needs: "group" for a system
      mode, "monitoredMode" for a monitor, and "memoryMap" only on a target, naming one of
      `memory_map_names`.
    - Every physical port mapped in a "ports" entry actually exists, and a dotted sub-field
      reference (e.g. 'apb_req_i.psel') only targets a struct/typedef-typed port (the field
      name itself can't be checked without elaboration).
    - A bit selection ('host_addr_i[63:32]', 'bus_req_i.paddr[7:0]') is of a vector port or
      field with one packed dimension, and, when its bounds and that dimension are plain
      numbers, lies within the dimension and goes the same way.
    - Every "interfacePort" reference exists and is a genuine SV `interface`-typed port, and
      an entry doesn't set both "ports" and "interfacePort" (ambiguous, pick one).
    - A target's "transparentBridges" each name an initiator interface of `bus_interfaces`,
      once (SCR 3.6), and an initiator's "addressSpace" names one of `address_space_names`.
    - Every genuine SV `interface`-typed port in the module is referenced by exactly one
      busInterfaces[...].interfacePort. There is no fallback guess for its bus VLNV/mode, so
      an undescribed one is an error, not a silently-placeholder'd component.

    Raises ValueError with every mismatch found, rather than stopping at the first one.
    """
    if not isinstance(bus_interfaces, dict):
        raise ValueError(f"'busInterfaces' must be a {{name: entry}} object, got: {bus_interfaces!r}")

    by_name = {p["name"]: p for p in ports}
    errors = []
    referenced_iface_ports = set()

    for iface_name, iface in bus_interfaces.items():
        if not isinstance(iface, dict):
            errors.append(f"busInterface '{iface_name}': entry must be an object, got: {iface!r}")
            continue

        errors.extend(_entry_key_errors(iface_name, iface, memory_map_names or []))
        errors.extend(_address_map_errors(iface_name, iface, bus_interfaces, address_space_names or []))

        interface_port = iface.get("interfacePort")
        port_maps = iface.get("ports") or {}

        if interface_port:
            if port_maps:
                errors.append(
                    f"busInterface '{iface_name}': has both 'interfacePort' and 'ports'. An "
                    "interfacePort already groups its own signals, use only one"
                )
            port = by_name.get(interface_port)
            if port is None:
                errors.append(
                    f"busInterface '{iface_name}': interfacePort '{interface_port}' is not a "
                    "port of this module"
                )
            elif not port["is_interface"]:
                errors.append(
                    f"busInterface '{iface_name}': interfacePort '{interface_port}' is not a "
                    "SystemVerilog interface-typed port"
                )
            elif interface_port in referenced_iface_ports:
                errors.append(
                    f"busInterface '{iface_name}': interfacePort '{interface_port}' is already "
                    "referenced by another busInterfaces entry, each interface-typed port must "
                    "map to exactly one busInterface"
                )
            else:
                referenced_iface_ports.add(interface_port)
            continue

        if not port_maps:
            errors.append(
                f"busInterface '{iface_name}': has neither 'interfacePort' nor 'ports', "
                "nothing is mapped to it"
            )
            continue

        if not isinstance(port_maps, dict):
            errors.append(
                f"busInterface '{iface_name}': 'ports' must be a {{logical name: physical "
                f"name}} object, got: {port_maps!r}"
            )
            continue

        for logical, physical in port_maps.items():
            if not isinstance(physical, str):
                errors.append(
                    f"busInterface '{iface_name}': logical port '{logical}' maps to "
                    f"{physical!r}, which is not a physical port name string"
                )
                continue
            where = f"busInterface '{iface_name}': logical port '{logical}' maps to"
            try:
                _split_logical(logical, f"busInterface '{iface_name}': logical port")
                port_name, sub_path, select = _split_physical(physical, where)
            except ValueError as error:
                errors.append(str(error))
                continue
            port = by_name.get(port_name)
            if port is None:
                errors.append(
                    f"busInterface '{iface_name}': logical port '{logical}' maps to "
                    f"'{physical}', which is not a port of this module"
                )
            elif port["is_interface"]:
                errors.append(
                    f"busInterface '{iface_name}': logical port '{logical}' maps to "
                    f"'{physical}', which is a SystemVerilog interface-typed port; describe it "
                    "with \"interfacePort\", not a \"ports\" mapping"
                )
            elif sub_path and not port["is_struct"]:
                errors.append(
                    f"busInterface '{iface_name}': logical port '{logical}' maps to "
                    f"'{physical}', but '{port_name}' is not a struct/typedef-typed port, it "
                    "has no sub-fields to map into"
                )
            elif "sub_ports" in port and _missing_field(port["sub_ports"], sub_path):
                # The fields are only known when the port's typedef is resolved.
                missing = _missing_field(port["sub_ports"], sub_path)
                errors.append(
                    f"busInterface '{iface_name}': logical port '{logical}' maps to "
                    f"'{physical}', but '{missing}' is not a field of its struct"
                )
            elif select is not None:
                target = _field(port, sub_path)
                problem = target and _select_problem(target, not sub_path, select)
                if problem:
                    selected = ".".join([port_name, *sub_path])
                    errors.append(f"{where} '{physical}', but '{selected}' {problem}")

    for port in ports:
        if port["is_interface"] and port["name"] not in referenced_iface_ports:
            errors.append(
                f"interface port '{port['name']}' (modport '{port['modport']}') has no "
                "matching busInterfaces entry, add one with "
                f"\"interfacePort\": \"{port['name']}\" in the metadata file"
            )

    if errors:
        raise ValueError("invalid busInterfaces in metadata file:\n  " + "\n  ".join(errors))


def _address_map_errors(
    iface_name: str, iface: dict, bus_interfaces: dict[str, dict], address_space_names: list[str]
) -> list[str]:
    """Check what a target's "transparentBridges" and an initiator's "addressSpace" refer to.
    Their types and modes are checked by _entry_key_errors."""
    prefix = f"busInterface '{iface_name}':"
    errors = []
    bridges = iface.get("transparentBridges")
    if isinstance(bridges, list) and all(isinstance(name, str) for name in bridges):
        for name in sorted({name for name in bridges if bridges.count(name) > 1}):
            errors.append(f"{prefix} transparentBridges lists '{name}' more than once")
        for name in dict.fromkeys(bridges):
            other = bus_interfaces.get(name)
            if not isinstance(other, dict):
                errors.append(f"{prefix} transparentBridges names '{name}', which is not a busInterfaces entry")
            elif _mode(other.get("mode")) != ipxact.InterfaceMode.INITIATOR:
                errors.append(
                    f"{prefix} transparentBridges names '{name}', which is not an initiator interface "
                    "(IEEE 1685-2022 SCR 3.6)"
                )
    space = iface.get("addressSpace")
    if isinstance(space, str) and space and space not in address_space_names:
        found = ", ".join(address_space_names) if address_space_names else "none, no addressSpaces are given"
        errors.append(f"{prefix} addressSpace '{space}' is not an addressSpaces entry (found: {found})")
    return errors


def _entry_key_errors(iface_name: str, iface: dict, memory_map_names: list[str]) -> list[str]:
    """Check an entry's keys, and the mode-specific ones ("group", "monitoredMode", "memoryMap")."""
    prefix = f"busInterface '{iface_name}':"
    errors = []

    unknown = [key for key in iface if key not in _ENTRY_KEYS]
    if unknown:
        errors.append(f"{prefix} unknown key(s) {', '.join(unknown)} (expected: {', '.join(_ENTRY_KEYS)})")

    mode = _mode(iface.get("mode"))
    if mode is None:
        return errors  # reported by build_bus_interface, with the accepted modes

    Mode = ipxact.InterfaceMode
    monitored_mode = _mode(iface.get("monitoredMode"))
    if mode == Mode.MONITOR:
        if monitored_mode is None or monitored_mode == Mode.MONITOR:
            errors.append(
                f"{prefix} a monitor needs a 'monitoredMode', the mode of the monitored interface "
                f"(one of {'/'.join(k for k, m in _MODE_MAP.items() if m != Mode.MONITOR)}), got: "
                f"{iface.get('monitoredMode')!r}"
            )
    elif "monitoredMode" in iface:
        errors.append(f"{prefix} 'monitoredMode' is only for a monitor")

    group = iface.get("group")
    needs_group = mode in _GROUP_MODES or (mode == Mode.MONITOR and monitored_mode in _GROUP_MODES)
    if group is not None and not (isinstance(group, str) and group):
        errors.append(f"{prefix} 'group' must be a non-empty string, got: {group!r}")
    elif needs_group and group is None:
        errors.append(f"{prefix} a system interface needs a 'group', the bus definition's system group name")
    elif group is not None and not (needs_group or mode == Mode.MONITOR):
        errors.append(f"{prefix} 'group' is only for a system, mirroredSystem or monitor interface")

    bridges = iface.get("transparentBridges")
    if bridges is not None:
        if mode != Mode.TARGET:
            errors.append(f"{prefix} 'transparentBridges' is only for a target interface")
        elif not (isinstance(bridges, list) and bridges and all(isinstance(name, str) and name for name in bridges)):
            errors.append(
                f"{prefix} 'transparentBridges' must be a non-empty list of initiator interface names, got: {bridges!r}"
            )
        elif iface.get("memoryMap") is not None:
            errors.append(
                f"{prefix} a target gives access to a memory map or is a transparent bridge, not both "
                "(the IEEE 1685-2022 schema allows one or the other)"
            )

    space = iface.get("addressSpace")
    if space is not None:
        if mode != Mode.INITIATOR:
            errors.append(f"{prefix} 'addressSpace' is only for an initiator interface")
        elif not (isinstance(space, str) and space):
            errors.append(f"{prefix} 'addressSpace' must be an address space name, got: {space!r}")
    if "baseAddress" in iface:
        if space is None:
            errors.append(f"{prefix} 'baseAddress' needs an 'addressSpace', the space it is an offset in")
        elif not _is_expression(iface["baseAddress"]):
            errors.append(
                f"{prefix} 'baseAddress' must be an expression string or a number, got: {iface['baseAddress']!r}"
            )

    memory_map = iface.get("memoryMap")
    if memory_map is not None:
        if mode != Mode.TARGET:
            errors.append(f"{prefix} 'memoryMap' is only for a target interface")
        elif memory_map not in memory_map_names:
            found = ", ".join(memory_map_names) if memory_map_names else "none, no registerFile is set"
            errors.append(f"{prefix} memoryMap '{memory_map}' is not a memory map of the component (found: {found})")

    return errors
