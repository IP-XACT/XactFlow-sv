import json
from pathlib import Path

import ipxact
import pytest

from xactflow import Library
from xactflow_sv import SVImporter
from xactflow_sv.bus_interfaces import build_bus_interface

FIXTURES = Path(__file__).parent / "fixtures"


def _import(source_path, **options):
    """Run SVImporter into an empty library and return the one component it added."""
    library = Library()
    SVImporter().import_(source_path, library, **options)
    (component,) = library.targets()
    return component


def test_discrete_ports_bus_interface_mapping():
    component = _import(
        FIXTURES / "apb_gpio" / "apb_gpio.sv",
        metadata=str(FIXTURES / "apb_gpio" / "apb_gpio_bus_ipxact.json"),
    )

    assert len(component.bus_interfaces) == 1
    bus_interface = component.bus_interfaces[0]

    assert bus_interface.name == "apb"
    assert bus_interface.bus_type == ipxact.VLNVRef("Vendor", "Library", "apb4", "1.0")
    assert bus_interface.mode == ipxact.InterfaceMode.TARGET
    assert bus_interface.target == ipxact.TargetInterface()
    assert bus_interface.initiator is None

    assert len(bus_interface.abstraction_types) == 1
    abstraction_type = bus_interface.abstraction_types[0]
    assert abstraction_type.abstraction_ref == ipxact.VLNVRef("Vendor", "Library", "apb4_rtl", "1.0")
    assert ipxact.PortMap(logical_port="PSEL", physical_port="psel") in abstraction_type.port_maps
    assert ipxact.PortMap(logical_port="PADDR", physical_port="paddr") in abstraction_type.port_maps

    # The plain physical ports are still built as usual, regardless of the bus mapping.
    assert len(component.model.ports) == 11


def test_struct_field_bus_interface_mapping():
    component = _import(
        FIXTURES / "struct_port" / "struct_port.sv",
        metadata=str(FIXTURES / "struct_port" / "struct_port_bus_ipxact.json"),
    )

    abstraction_type = component.bus_interfaces[0].abstraction_types[0]
    assert abstraction_type.port_maps == [
        ipxact.PortMap(
            logical_port="PSEL",
            physical_port="apb_req_i",
            sub_port_refs=[ipxact.SubPortReference(sub_port_ref="psel")],
        )
    ]


def test_interface_port_bus_interface_mapping():
    component = _import(
        FIXTURES / "apb_target_interface" / "apb_target.sv",
        metadata=str(FIXTURES / "apb_target_interface" / "apb_target_ipxact.json"),
    )

    assert len(component.bus_interfaces) == 1
    bus_interface = component.bus_interfaces[0]
    assert bus_interface.name == "apb"
    assert bus_interface.abstraction_types == []

    ports_by_name = {p.name: p for p in component.model.ports}
    assert ports_by_name["apb"].structured == ipxact.StructuredPort(
        struct_type="interface",
        sub_ports=[],
        packed=False,
        struct_port_type_defs=[ipxact.StructPortTypeDef(type_name="apb_if", role="slave")],
    )
    assert ports_by_name["apb"].wire is None
    assert ports_by_name["apb"].transactional is None


def test_null_bus_interfaces_is_treated_as_absent(tmp_path):
    metadata = {"vendor": "Vendor", "library": "Library", "version": "1.0", "busInterfaces": None}
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    component = _import(FIXTURES / "adder" / "adder.sv", metadata=str(metadata_path))
    assert component.bus_interfaces == []


def test_interface_port_referenced_by_two_bus_interfaces_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb_a": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "interfacePort": "apb"},
            "apb_b": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "interfacePort": "apb"},
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="already referenced by another busInterfaces entry"):
        _import(
            FIXTURES / "apb_target_interface" / "apb_target.sv", metadata=str(metadata_path)
        )


def test_null_ports_mapping_is_treated_as_empty(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {"apb": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "ports": None}},
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    # No crash on the null "ports"; the module's interface port is simply left undescribed,
    # which is still an error, just not an AttributeError.
    with pytest.raises(ValueError, match="has no matching busInterfaces entry"):
        _import(
            FIXTURES / "apb_target_interface" / "apb_target.sv", metadata=str(metadata_path)
        )


def test_discrete_ports_mapping_to_interface_port_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb_real": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "interfacePort": "apb"},
            "apb_bogus": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "ports": {"PSEL": "apb"}},
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="SystemVerilog interface-typed port"):
        _import(
            FIXTURES / "apb_target_interface" / "apb_target.sv", metadata=str(metadata_path)
        )


def test_bus_interface_with_neither_ports_nor_interface_port_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {"apb": {"bus": "Vendor:Library:apb4:1.0", "mode": "target"}},
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="has neither 'interfacePort' nor 'ports'"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_bus_interface_mapped_to_non_string_physical_port_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "ports": {"PSEL": None}}
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="not a physical port name string"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_bus_interface_with_null_bus_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {"apb": {"bus": None, "mode": "target", "ports": {"PSEL": "psel"}}},
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="must be a 'vendor:library:name:version' VLNV string"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_bus_interface_with_ports_as_list_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb": {"bus": "Vendor:Library:apb4:1.0", "mode": "target", "ports": ["psel"]}
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="'ports' must be a"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_null_bus_interface_entry_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {"apb": None},
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="entry must be an object"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_bus_interfaces_as_list_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": ["apb"],
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="'busInterfaces' must be a"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_interface_port_without_matching_bus_interface_raises():
    with pytest.raises(ValueError, match="has no matching busInterfaces entry"):
        _import(
            FIXTURES / "apb_target_interface" / "apb_target.sv",
            metadata=str(FIXTURES / "apb_target_interface" / "apb_target_no_bus_ipxact.json"),
        )


def test_bus_interface_mapped_to_unknown_physical_port_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb": {
                "bus": "Vendor:Library:apb4:1.0",
                "mode": "target",
                "ports": {"PSEL": "does_not_exist"},
            }
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="does_not_exist"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def test_bus_interface_unknown_mode_raises(tmp_path):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "version": "1.0",
        "busInterfaces": {
            "apb": {"bus": "Vendor:Library:apb4:1.0", "mode": "bogus", "ports": {"PSEL": "psel"}}
        },
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="unknown mode"):
        _import(FIXTURES / "apb_gpio" / "apb_gpio.sv", metadata=str(metadata_path))


def _import_with_bus_interfaces(tmp_path, bus_interfaces, register_file=True):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m (input logic psel, input logic penable, output logic pready);\nendmodule\n")
    metadata = {"vendor": "Vendor", "library": "Library", "busInterfaces": bus_interfaces}
    if register_file:
        metadata["registerFile"] = str(FIXTURES / "basic_regs" / "basic_regs.rdl")
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))
    return _import(sv_file, metadata=str(metadata_path))


def _entry(mode, **extra):
    return {"bus": "Vendor:Library:apb4:1.0", "mode": mode, "ports": {"PSEL": "psel"}, **extra}


def test_target_references_the_memory_map_named_by_memory_map(tmp_path):
    component = _import_with_bus_interfaces(
        tmp_path, {"s0": _entry("target", memoryMap="basic_regs_mmap"), "s1": _entry("target")}
    )

    targets = {b.name: b.target for b in component.bus_interfaces}
    assert targets == {
        "s0": ipxact.TargetInterface(memory_map_ref="basic_regs_mmap"),
        "s1": ipxact.TargetInterface(),
    }


def test_single_target_references_the_single_memory_map_by_default(tmp_path):
    component = _import_with_bus_interfaces(tmp_path, {"s": _entry("target"), "m": _entry("initiator")})

    targets = {b.name: b.target for b in component.bus_interfaces}
    assert targets == {"s": ipxact.TargetInterface(memory_map_ref="basic_regs_mmap"), "m": None}


def test_target_has_no_memory_map_without_register_file(tmp_path):
    component = _import_with_bus_interfaces(tmp_path, {"s": _entry("target")}, register_file=False)

    assert component.bus_interfaces[0].target == ipxact.TargetInterface()


@pytest.mark.parametrize(
    "entry, error",
    [
        (
            _entry("target", memoryMap="nope"),
            "memoryMap 'nope' is not a memory map of the component \\(found: basic_regs_mmap\\)",
        ),
        (_entry("initiator", memoryMap="basic_regs_mmap"), "'memoryMap' is only for a target interface"),
        (_entry("target", prots={}), "unknown key\\(s\\) prots"),
        (_entry("system"), "a system interface needs a 'group'"),
        (_entry("mirroredSystem"), "a system interface needs a 'group'"),
        (_entry("monitor"), "a monitor needs a 'monitoredMode'"),
        (_entry("monitor", monitoredMode="monitor"), "a monitor needs a 'monitoredMode'"),
        (_entry("monitor", monitoredMode="system"), "a system interface needs a 'group'"),
        (_entry("target", monitoredMode="target"), "'monitoredMode' is only for a monitor"),
        (_entry("target", group="g"), "'group' is only for a system, mirroredSystem or monitor interface"),
        (_entry("system", group=""), "'group' must be a non-empty string"),
    ],
)
def test_invalid_bus_interface_keys_raise(tmp_path, entry, error):
    with pytest.raises(ValueError, match=error):
        _import_with_bus_interfaces(tmp_path, {"apb": entry})


def test_memory_map_without_register_file_raises(tmp_path):
    with pytest.raises(ValueError, match="memoryMap 'basic_regs_mmap' .* \\(found: none, no registerFile is set\\)"):
        _import_with_bus_interfaces(tmp_path, {"s": _entry("target", memoryMap="basic_regs_mmap")}, register_file=False)


@pytest.mark.parametrize(
    "entry, field, value",
    [
        (_entry("system", group="g"), "system", ipxact.SystemInterface(group="g")),
        (_entry("mirroredInitiator"), "mirrored_initiator", ipxact.MirroredInitiatorInterface()),
        (_entry("mirroredMaster"), "mirrored_initiator", ipxact.MirroredInitiatorInterface()),
        (_entry("mirroredTarget"), "mirrored_target", ipxact.MirroredTargetInterface()),
        (_entry("mirroredSlave"), "mirrored_target", ipxact.MirroredTargetInterface()),
        (_entry("mirroredSystem", group="g"), "mirrored_system", ipxact.SystemInterface(group="g")),
        (
            _entry("monitor", monitoredMode="target"),
            "monitor",
            ipxact.MonitorInterface(interface_mode=ipxact.InterfaceMode.TARGET),
        ),
        (
            _entry("monitor", monitoredMode="mirroredSystem", group="g"),
            "monitor",
            ipxact.MonitorInterface(interface_mode=ipxact.InterfaceMode.MIRRORED_SYSTEM, group="g"),
        ),
    ],
)
def test_other_bus_interface_modes(tmp_path, entry, field, value):
    bus_interface = _import_with_bus_interfaces(tmp_path, {"apb": entry}).bus_interfaces[0]

    assert getattr(bus_interface, field) == value
    assert bus_interface.initiator is None and bus_interface.target is None


@pytest.mark.parametrize(
    "iface, match",
    [
        ({"mode": "monitor"}, "a monitor needs a 'monitoredMode'"),
        ({"mode": "monitor", "monitoredMode": "monitor"}, "a monitor needs a 'monitoredMode'"),
        ({"mode": "monitor", "monitoredMode": "system"}, "a system interface needs a 'group'"),
        ({"mode": "system"}, "a system interface needs a 'group'"),
        ({"mode": "initiator", "group": "g"}, "'group' is only for a system"),
        ({"mode": "target", "memoryMap": "regs_mmap"}, "memoryMap 'regs_mmap' is not a memory map"),
    ],
)
def test_build_bus_interface_checks_the_entry_keys(iface, match):
    # Called on its own, without validate_bus_interfaces first.
    with pytest.raises(ValueError, match=match):
        build_bus_interface("bus", {"bus": "V:L:apb4:1.0", "ports": {"PSEL": "psel"}, **iface})


def _selected(left, right):
    return ipxact.PartSelect(range=ipxact.Range(left=ipxact.Expression(left), right=ipxact.Expression(right)))


def test_selected_bits_bus_interface_mapping():
    component = _import(
        FIXTURES / "sliced_ports" / "sliced_ports.sv",
        metadata=str(FIXTURES / "sliced_ports" / "bus_ipxact.json"),
    )

    assert [bus_interface.name for bus_interface in component.bus_interfaces] == ["host0", "host1"]
    assert component.bus_interfaces[1].abstraction_types[0].port_maps == [
        ipxact.PortMap(logical_port="REQ", physical_port="host_req_i", part_select=_selected("1", "1")),
        ipxact.PortMap(logical_port="ADDR", physical_port="host_addr_i", part_select=_selected("63", "32")),
        ipxact.PortMap(logical_port="GNT", physical_port="host_gnt_o", part_select=_selected("1", "1")),
    ]
    assert component.bus_interfaces[0].abstraction_types[0].port_maps[1] == ipxact.PortMap(
        logical_port="ADDR", physical_port="host_addr_i", part_select=_selected("31", "0")
    )


def _import_sliced(tmp_path, ports):
    metadata = {
        "vendor": "Vendor",
        "library": "Library",
        "busInterfaces": {"host": {"bus": "Vendor:Library:obi:1.0", "mode": "target", "ports": ports}},
    }
    metadata_path = tmp_path / "meta.json"
    metadata_path.write_text(json.dumps(metadata))
    return _import(FIXTURES / "sliced_ports" / "sliced_ports.sv", metadata=str(metadata_path))


def test_selection_of_a_struct_field_goes_in_its_sub_port_reference(tmp_path):
    component = _import_sliced(tmp_path, {"ADDR": "req_i.addr[3:0]"})

    assert component.bus_interfaces[0].abstraction_types[0].port_maps == [
        ipxact.PortMap(
            logical_port="ADDR",
            physical_port="req_i",
            sub_port_refs=[ipxact.SubPortReference(sub_port_ref="addr", part_select=_selected("3", "0"))],
        )
    ]


@pytest.mark.parametrize(
    "physical, left, right",
    [
        ("host_data_i[2*W-1:W]", "2*W-1", "W"),  # expressions, kept as written and not checked
        ("host_addr_i[ 15 : 8 ]", "15", "8"),
        ("ascending_i[2:5]", "2", "5"),  # a port declared [0:7] is selected the same way round
        ("ascending_i[3]", "3", "3"),
    ],
)
def test_selection_bounds_are_kept_as_written(tmp_path, physical, left, right):
    component = _import_sliced(tmp_path, {"DATA": physical})

    assert component.bus_interfaces[0].abstraction_types[0].port_maps[0].part_select == _selected(left, right)


@pytest.mark.parametrize(
    "physical, match",
    [
        ("host_addr_i[64:32]", r"'host_addr_i' is \[63:0\], which does not hold \[64:32\]"),
        ("host_addr_i[32:63]", r"its bounds go the other way: \[63:32\]"),
        ("ascending_i[5:2]", r"its bounds go the other way: \[2:5\]"),
        ("host_addr_i[0+:8]", "an indexed part-select, which is not supported"),
        ("host_addr_i[1:2:3]", r"whose selection is not \[left:right\] or \[bit\]"),
        ("host_addr_i[]", r"whose selection is not \[left:right\] or \[bit\]"),
        ("host_addr_i[3:0", "followed by one"),
        ("host_addr_i[3:0][1]", "followed by one"),
        ("single_i[0]", "is a single bit: map it whole"),
        ("array_i[3:0]", "is an unpacked array"),
        ("packed2_i[3:0]", "has more than one packed dimension"),
        ("req_i[3:0]", "is a struct or union: map one of its fields instead"),
        ("req_i.addr[8:0]", r"'req_i.addr' is \[7:0\], which does not hold \[8:0\]"),
        ("req_i.missing[3:0]", "'missing' is not a field of its struct"),
        ("does_not_exist[3:0]", "which is not a port of this module"),
    ],
)
def test_invalid_selection_raises(tmp_path, physical, match):
    with pytest.raises(ValueError, match=match):
        _import_sliced(tmp_path, {"ADDR": physical})


def test_build_bus_interface_checks_the_selection_syntax():
    # Called on its own, without validate_bus_interfaces first.
    with pytest.raises(ValueError, match=r"whose selection is not \[left:right\] or \[bit\]"):
        build_bus_interface("bus", {"bus": "V:L:obi:1.0", "mode": "target", "ports": {"ADDR": "addr_i[1:2:3]"}})


def _logical(left, right):
    return ipxact.Range(left=ipxact.Expression(left), right=ipxact.Expression(right))


def test_logical_range_maps_only_those_bits_of_the_logical_port(tmp_path):
    component = _import_sliced(
        tmp_path,
        {"ADDR[10:0]": "host_data_i", "REQ[0]": "single_i", "DATA[7:0]": "host_addr_i[7:0]", "DATA[15:8]": "host_addr_i[47:40]"},
    )

    assert component.bus_interfaces[0].abstraction_types[0].port_maps == [
        ipxact.PortMap(logical_port="ADDR", logical_range=_logical("10", "0"), physical_port="host_data_i"),
        ipxact.PortMap(logical_port="REQ", logical_range=_logical("0", "0"), physical_port="single_i"),
        ipxact.PortMap(
            logical_port="DATA", logical_range=_logical("7", "0"), physical_port="host_addr_i", part_select=_selected("7", "0")
        ),
        ipxact.PortMap(
            logical_port="DATA",
            logical_range=_logical("15", "8"),
            physical_port="host_addr_i",
            part_select=_selected("47", "40"),
        ),
    ]


@pytest.mark.parametrize(
    "logical, match",
    [
        ("ADDR[1:2:3]", r"logical port 'ADDR\[1:2:3\]', whose selection is not \[left:right\] or \[bit\]"),
        ("ADDR[0+:8]", r"logical port 'ADDR\[0\+:8\]', an indexed part-select, which is not supported"),
        ("ADDR[3:0", r"which is not a logical port name followed by one \[left:right\] or \[bit\] range"),
        ("AD DR[3:0]", r"which is not a logical port name followed by one \[left:right\] or \[bit\] range"),
    ],
)
def test_invalid_logical_range_raises(tmp_path, logical, match):
    with pytest.raises(ValueError, match=match):
        _import_sliced(tmp_path, {logical: "host_data_i"})
    with pytest.raises(ValueError, match=match):
        # Called on its own, without validate_bus_interfaces first.
        build_bus_interface("bus", {"bus": "V:L:obi:1.0", "mode": "target", "ports": {logical: "addr_i"}})
