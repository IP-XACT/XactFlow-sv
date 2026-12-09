import copy
import json
from pathlib import Path

import ipxact
import pytest

from xactflow import Library
from xactflow.cli import main
from xactflow_sv import SVImporter

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE = FIXTURES / "bridge" / "bridge.sv"
METADATA = json.loads((FIXTURES / "bridge" / "bus_ipxact.json").read_text())
_E = ipxact.Expression


def _import(metadata_path):
    library = Library()
    SVImporter().import_(SOURCE, library, metadata=str(metadata_path))
    (component,) = library.targets()
    return component


def _import_changed(tmp_path, change):
    """Import the bridge fixture with its metadata changed by `change`, which edits it in place."""
    metadata = copy.deepcopy(METADATA)
    change(metadata)
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))
    return _import(metadata_path)


def _interface(component, name):
    return next(bus_interface for bus_interface in component.bus_interfaces if bus_interface.name == name)


def test_transparent_bridge_to_initiators_with_address_spaces():
    component = _import(FIXTURES / "bridge" / "bus_ipxact.json")

    assert _interface(component, "host").target == ipxact.TargetInterface(
        transparent_bridges=[
            ipxact.TransparentBridge(initiator_ref="device0"),
            ipxact.TransparentBridge(initiator_ref="device1"),
        ]
    )
    assert _interface(component, "device1").initiator == ipxact.InitiatorInterface(
        address_space_ref="device1_space", base_address=_E("DEVICE1_BASE")
    )
    assert component.address_spaces == [
        ipxact.AddressSpace(name="device0_space", range=_E("DEVICE0_SIZE"), width=_E("32")),
        ipxact.AddressSpace(
            name="device1_space", range=_E("DEVICE1_SIZE"), width=_E("32"), address_unit_bits=_E("8")
        ),
    ]


def test_new_parameters_and_new_defaults():
    component = _import(FIXTURES / "bridge" / "bus_ipxact.json")

    def user(name, value):
        return ipxact.Parameter(name=name, value=_E(value), resolve="user", parameter_id=name)

    assert component.parameters == [
        user("NumDevices", "2"),
        user("ADDR_TABLE", "{DEVICE1_BASE, DEVICE0_BASE}"),
        ipxact.Parameter(name="AW", value=_E("32"), resolve="immediate", parameter_id="AW"),
        user("DEVICE0_BASE", "32'h0"),
        user("DEVICE0_SIZE", "32'h1"),
        user("DEVICE1_BASE", "32'h0"),
        user("DEVICE1_SIZE", "1"),
    ]
    # The module has no parameter for the new ones to reach.
    module_parameters = component.model.component_instantiations[0].module_parameters
    assert [parameter.name for parameter in module_parameters] == ["NumDevices", "ADDR_TABLE"]


def test_exported_component_is_valid(tmp_path):
    assert main(["sv", str(SOURCE), "--option", f"metadata={FIXTURES / 'bridge' / 'bus_ipxact.json'}",
                 "--output", str(tmp_path)]) == 0  # fmt: skip
    (written,) = tmp_path.glob("*.xml")
    assert ipxact.validate(written) == []


def test_a_bridging_target_gets_no_default_memory_map(tmp_path):
    def change(metadata):
        metadata["registerFile"] = str(FIXTURES / "basic_regs" / "basic_regs.rdl")

    component = _import_changed(tmp_path, change)

    assert _interface(component, "host").target.memory_map_ref is None


def _set(path, value):
    """A change setting metadata[path[0]][path[1]]... to value, or deleting it for value None."""

    def change(metadata):
        node = metadata
        for key in path[:-1]:
            node = node[key]
        if value is None:
            del node[path[-1]]
        else:
            node[path[-1]] = value

    return change


@pytest.mark.parametrize(
    "path, value, match",
    [
        (("busInterfaces", "device0", "transparentBridges"), ["device1"], "'transparentBridges' is only for a target"),
        (("busInterfaces", "host", "transparentBridges"), "device0", "must be a non-empty list"),
        (("busInterfaces", "host", "transparentBridges"), [], "must be a non-empty list"),
        (("busInterfaces", "host", "transparentBridges"), ["device9"], "'device9', which is not a busInterfaces entry"),
        (("busInterfaces", "host", "transparentBridges"), ["host"], "'host', which is not an initiator interface"),
        (("busInterfaces", "host", "transparentBridges"), ["device0", "device0"], "lists 'device0' more than once"),
        (("busInterfaces", "host", "addressSpace"), "device0_space", "'addressSpace' is only for an initiator"),
        (("busInterfaces", "device0", "addressSpace"), "nowhere", "addressSpace 'nowhere' is not an addressSpaces entry"),
        (("busInterfaces", "device0", "addressSpace"), None, "'baseAddress' needs an 'addressSpace'"),
        (("busInterfaces", "device0", "baseAddress"), True, "'baseAddress' must be an expression string or a number"),
        (("busInterfaces", "device0", "baseAddress"), " ", "'baseAddress' must be an expression string or a number"),
        (("addressSpaces",), ["device0_space"], "'addressSpaces' must be a {name: entry} object"),
        (("addressSpaces", "device0_space", "range"), None, "addressSpace 'device0_space': missing 'range'"),
        (("addressSpaces", "device0_space", "size"), 4, r"unknown key\(s\) size"),
        (("addressSpaces", "device0_space", "width"), "", "'width' must be an expression string or a number"),
        (("addressSpaces", "0_space"), {"range": 1, "width": 8}, "'0_space': not a valid name"),
        (("parameters", "NumDevices"), 3, "give it another default with 'parameterValues'"),
        (("parameters", "AW"), 3, "'AW': is a localparam of the module"),
        (("parameters", "2BASE"), 3, "'2BASE': not a valid name"),
        (("parameters", "DEVICE0_BASE"), "", "its value must be an expression string or a number"),
        (("parameters",), ["DEVICE0_BASE"], "'parameters' must be a {name: value} object"),
        (("parameterValues", "ADDR_TABEL"), "0", r"'ADDR_TABEL': is not a parameter of the module \(found: NumDevices"),
        (("parameterValues", "AW"), "16", "'AW': is a localparam of the module, whose value cannot be changed"),
        (("parameterValues", "ADDR_TABLE"), False, "its value must be an expression string or a number"),
    ],
)
def test_invalid_address_map_raises(tmp_path, path, value, match):
    with pytest.raises(ValueError, match=match):
        _import_changed(tmp_path, _set(path, value))


def test_a_target_cannot_be_a_bridge_and_give_a_memory_map(tmp_path):
    def change(metadata):
        metadata["registerFile"] = str(FIXTURES / "basic_regs" / "basic_regs.rdl")
        metadata["busInterfaces"]["host"]["memoryMap"] = "basic_regs_mmap"

    with pytest.raises(ValueError, match="a memory map or is a transparent bridge, not both"):
        _import_changed(tmp_path, change)
