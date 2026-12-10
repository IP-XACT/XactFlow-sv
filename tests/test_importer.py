from pathlib import Path

import ipxact
import pytest

from xactflow import SCR, Library, evaluate, parameter_resolver
from xactflow.cli import main
from xactflow_sv import SVImporter
from xactflow_sv.component_builder import _build_port

FIXTURES = Path(__file__).parent / "fixtures"


def _import(source_path, **options):
    """Run SVImporter into an empty library and return the one component it added."""
    library = Library()
    SVImporter().import_(source_path, library, **options)
    (component,) = library.targets()
    return component


def test_import_plain_wire_ports_module():
    component = _import(
        FIXTURES / "adder" / "adder.sv",
        metadata=str(FIXTURES / "adder" / "adder_ipxact.json"),
    )

    expected = ipxact.Component(
        vlnv=ipxact.VLNV("Vendor", "Library", "adder", "1.0"),
        model=ipxact.Model(
            views=[
                ipxact.View(
                    name="rtl",
                    env_identifiers=[ipxact.TextValue("::")],
                    component_instantiation_ref="adder_rtl",
                )
            ],
            component_instantiations=[
                ipxact.ComponentInstantiation(name="adder_rtl", language="systemverilog", module_name="adder"),
            ],
            ports=[
                ipxact.Port(
                    name="a",
                    wire=ipxact.WirePort(
                        direction=ipxact.Direction.IN,
                        vectors=[ipxact.Vector(left=ipxact.Expression("7"), right=ipxact.Expression("0"))],
                    ),
                ),
                ipxact.Port(
                    name="b",
                    wire=ipxact.WirePort(
                        direction=ipxact.Direction.IN,
                        vectors=[ipxact.Vector(left=ipxact.Expression("7"), right=ipxact.Expression("0"))],
                    ),
                ),
                ipxact.Port(
                    name="o",
                    wire=ipxact.WirePort(
                        direction=ipxact.Direction.OUT,
                        vectors=[ipxact.Vector(left=ipxact.Expression("8"), right=ipxact.Expression("0"))],
                    ),
                ),
            ],
        ),
    )

    assert component == expected


def test_import_module_with_parameter():
    component = _import(
        FIXTURES / "apb_gpio" / "apb_gpio.sv",
        metadata=str(FIXTURES / "apb_gpio" / "apb_gpio_ipxact.json"),
    )

    assert component.vlnv == ipxact.VLNV("Vendor", "Library", "apb_gpio", "1.0")
    assert component.parameters == [
        ipxact.Parameter(name="DATA_W", value=ipxact.Expression("8"), resolve="user", parameter_id="DATA_W")
    ]

    module_params = component.model.component_instantiations[0].module_parameters
    assert module_params == [
        ipxact.ModuleParameter(name="DATA_W", value=ipxact.Expression("DATA_W"), data_type="int")
    ]

    ports_by_name = {p.name: p for p in component.model.ports}
    assert ports_by_name["pwdata"].wire.vectors == [
        ipxact.Vector(left=ipxact.Expression("DATA_W-1"), right=ipxact.Expression("0"))
    ]
    assert ports_by_name["paddr"].wire.vectors == [
        ipxact.Vector(left=ipxact.Expression("3"), right=ipxact.Expression("0"))
    ]
    assert ports_by_name["pclk"].wire.vectors == []


def test_imported_parameters_are_cross_referenceable_by_name():
    component = _import(
        FIXTURES / "apb_gpio" / "apb_gpio.sv",
        metadata=str(FIXTURES / "apb_gpio" / "apb_gpio_ipxact.json"),
    )

    resolve = parameter_resolver(component.parameters)
    pwdata = next(p for p in component.model.ports if p.name == "pwdata")
    assert evaluate(pwdata.wire.vectors[0].left, resolve_parameter=resolve) == 7


def test_import_struct_port():
    component = _import(
        FIXTURES / "struct_port" / "struct_port.sv",
        metadata=str(FIXTURES / "struct_port" / "ipxact.json"),
    )

    port = component.model.ports[0]
    assert port.name == "apb_req_i"
    assert port.structured == ipxact.StructuredPort(
        struct_type="struct",
        direction=ipxact.Direction.IN,
        sub_ports=[ipxact.SubPort(name="psel", wire=ipxact.WirePort(direction=ipxact.Direction.IN))],
        struct_port_type_defs=[ipxact.StructPortTypeDef(type_name="apb_req_t")],
    )
    assert port.wire is None


PACKAGE_FILE = str(FIXTURES / "typedef_ports" / "types_pkg.sv")


@pytest.mark.parametrize("package", [PACKAGE_FILE, [PACKAGE_FILE]])
def test_import_typedef_ports_with_package_option(package):
    component = _import(
        FIXTURES / "typedef_ports" / "typedef_ports.sv",
        metadata=str(FIXTURES / "typedef_ports" / "ipxact.json"),
        package=package,
    )

    ports = {p.name: p for p in component.model.ports}
    assert ports["packed_req_i"].structured == ipxact.StructuredPort(
        struct_type="struct",
        direction=ipxact.Direction.IN,
        sub_ports=[
            ipxact.SubPort(name="valid", wire=ipxact.WirePort(direction=ipxact.Direction.IN)),
            ipxact.SubPort(
                name="data",
                wire=ipxact.WirePort(
                    direction=ipxact.Direction.IN,
                    vectors=[ipxact.Vector(left=ipxact.Expression("7"), right=ipxact.Expression("0"))],
                ),
            ),
        ],
        packed=True,
        struct_port_type_defs=[ipxact.StructPortTypeDef(type_name="types_pkg::packed_req_t")],
    )
    assert ports["unpacked_req_i"].structured.packed is False
    assert (ports["unpacked_word_o"].structured.struct_type, ports["unpacked_word_o"].structured.packed) == (
        "union",
        False,
    )
    assert ports["state_o"].wire == ipxact.WirePort(
        direction=ipxact.Direction.OUT,
        vectors=[ipxact.Vector(left=ipxact.Expression("1"), right=ipxact.Expression("0"))],
        wire_type_defs=[ipxact.WireTypeDef(type_name="state_t")],
    )


def test_import_typedef_ports_without_package_option_warns():
    with pytest.warns(UserWarning, match="'package' option"):
        component = _import(
            FIXTURES / "typedef_ports" / "typedef_ports.sv",
            metadata=str(FIXTURES / "typedef_ports" / "ipxact.json"),
        )

    assert all(p.structured.packed is False for p in component.model.ports)


def _import_struct_fields(**options):
    return _import(
        FIXTURES / "struct_fields" / "struct_fields.sv",
        package=str(FIXTURES / "struct_fields" / "fields_pkg.sv"),
        **{"metadata": str(FIXTURES / "struct_fields" / "ipxact.json"), **options},
    )


def _vector(left, right):
    return ipxact.Vector(left=ipxact.Expression(left), right=ipxact.Expression(right))


def test_struct_fields_are_sub_ports():
    with pytest.warns(UserWarning, match="'weight'"):
        component = _import_struct_fields()

    fields = {s.name: s for s in {p.name: p for p in component.model.ports}["fields_o"].structured.sub_ports}
    out = ipxact.Direction.OUT
    assert fields["flag"].wire == ipxact.WirePort(direction=out)
    # Every packed dimension is a vector, elaborated: W-1 gives 7.
    assert fields["bytes"].wire.vectors == [_vector("3", "0"), _vector("7", "0")]
    assert fields["beat"].structured == ipxact.StructuredPort(
        struct_type="struct",
        direction=out,
        sub_ports=[
            ipxact.SubPort(name="valid", wire=ipxact.WirePort(direction=out)),
            ipxact.SubPort(name="data", wire=ipxact.WirePort(direction=out, vectors=[_vector("7", "0")])),
        ],
        struct_port_type_defs=[ipxact.StructPortTypeDef(type_name="fields_pkg::beat_t")],
    )
    # typeName is mandatory (port.xsd), so an anonymous struct gets its SV text.
    assert fields["anon"].structured.struct_port_type_defs == [
        ipxact.StructPortTypeDef(type_name="struct packed{logic x;}")
    ]
    assert fields["state"].wire == ipxact.WirePort(
        direction=out,
        vectors=[_vector("1", "0")],
        wire_type_defs=[ipxact.WireTypeDef(type_name="fields_pkg::state_t")],
    )
    assert fields["count"].wire.vectors == [_vector("31", "0")]
    assert fields["beats"].arrays == [ipxact.ArrayBound(left=ipxact.Expression("0"), right=ipxact.Expression("1"))]
    assert fields["beats"].structured.struct_port_type_defs[0].type_name == "fields_pkg::beat_t"
    assert fields["pair"].structured.vectors == [_vector("1", "0")]
    assert (fields["word"].structured.struct_type, fields["word"].structured.packed) == ("union", True)


def test_struct_with_a_field_without_bit_width_has_no_sub_ports():
    with pytest.warns(UserWarning, match="port 'with_real_i' is written without its subPorts: field 'weight'"):
        component = _import_struct_fields()

    port = {p.name: p for p in component.model.ports}["with_real_i"]
    assert port.structured.sub_ports == []
    assert port.structured.packed is False


def test_struct_field_sub_ports_pass_the_structured_port_rules():
    with pytest.warns(UserWarning):
        component = _import_struct_fields()

    rules = {"SCR 6.57", "SCR 6.58", "SCR 6.59"}
    assert [d.message for d in SCR.run_single_doc_checks(component) if d.rule_id in rules] == []


def test_bus_mapping_to_a_missing_struct_field_raises():
    with pytest.warns(UserWarning), pytest.raises(ValueError, match="'payload' is not a field of its struct"):
        _import_struct_fields(metadata=str(FIXTURES / "struct_fields" / "bus_ipxact.json"))


def test_interface_port_without_modport_has_no_role():
    port = _build_port(
        {
            "name": "apb",
            "direction": "inout",
            "is_interface": True,
            "is_struct": False,
            "iface_type": "interface",
            "modport": "",
            "packed_dims": [],
            "unpacked_dims": [],
        }
    )

    assert port.structured.struct_port_type_defs == [ipxact.StructPortTypeDef(type_name="interface")]


def test_interface_port_is_unpacked():
    """An interface port is never packed (IEEE 1685-2022 SCR 6.59), and `packed` defaults to true."""
    component = _import(
        FIXTURES / "apb_target_interface" / "apb_target.sv",
        metadata=str(FIXTURES / "apb_target_interface" / "apb_target_ipxact.json"),
    )

    port = {p.name: p for p in component.model.ports}["apb"]
    assert port.structured.packed is False
    assert [d for d in SCR.run_single_doc_checks(component) if d.rule_id == "SCR 6.59"] == []


def test_import_interface_array_port():
    component = _import(
        FIXTURES / "unsupported" / "interface_array_port.sv",
        metadata=str(FIXTURES / "unsupported" / "interface_array_port_ipxact.json"),
    )

    port = component.model.ports[0]
    assert port.name == "apb"
    assert port.arrays == [ipxact.ArrayBound(left=ipxact.Expression("3"), right=ipxact.Expression("0"))]


def test_import_unpacked_array_port():
    component = _import(
        FIXTURES / "unsupported" / "unpacked_port.sv",
        metadata=str(FIXTURES / "unsupported" / "ipxact.json"),
    )

    ports_by_name = {p.name: p for p in component.model.ports}
    assert ports_by_name["mem"].arrays == [
        ipxact.ArrayBound(left=ipxact.Expression("0"), right=ipxact.Expression("15"))
    ]
    assert ports_by_name["mem_sized"].arrays == [
        ipxact.ArrayBound(left=ipxact.Expression("(16)-1"), right=ipxact.Expression("0"))
    ]
    assert ports_by_name["ways"].arrays == [
        ipxact.ArrayBound(left=ipxact.Expression("(NumWays)-1"), right=ipxact.Expression("0"))
    ]


def test_import_missing_metadata_field_raises(tmp_path):
    bad_metadata = tmp_path / "missing_library.json"
    bad_metadata.write_text('{"vendor": "Vendor"}')

    with pytest.raises(ValueError, match="library"):
        _import(FIXTURES / "adder" / "adder.sv", metadata=str(bad_metadata))


def _write_ifdef_module(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m (\n`ifdef WIDE\n  input logic [31:0] d\n`else\n  input logic [7:0] d\n`endif\n);\nendmodule\n"
    )
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')
    return sv_file, str(metadata)


@pytest.mark.parametrize("define", ["OTHER,WIDE", ["OTHER", "WIDE"]])
def test_define_option_as_string_or_list(tmp_path, define):
    sv_file, metadata = _write_ifdef_module(tmp_path)

    component = _import(sv_file, metadata=metadata, define=define)
    assert component.model.ports[0].wire.vectors[0].left == ipxact.Expression("31")


@pytest.mark.parametrize("name, value", [("define", 1), ("define", ["WIDE", 1]), ("include", {"a": "b"})])
def test_list_option_of_wrong_type_raises(tmp_path, name, value):
    sv_file, metadata = _write_ifdef_module(tmp_path)

    with pytest.raises(ValueError, match=f"option '{name}' must be a comma-separated string or a list"):
        _import(sv_file, metadata=metadata, **{name: value})


def test_module_option_selects_the_module(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module helper (input logic x);\nendmodule\nmodule top (input logic clk);\nendmodule\n")
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    component = _import(sv_file, metadata=str(metadata), module="top")
    assert component.vlnv.name == "top"

    with pytest.raises(ValueError, match="option 'module' must be a module name string"):
        _import(sv_file, metadata=str(metadata), module=["top"])


def test_array_parameter_has_arrays_on_both_parameters(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m #(parameter int ARR [2] = '{1, 2}) (input logic clk);\nendmodule\n")
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    component = _import(sv_file, metadata=str(metadata))
    arrays = [ipxact.ArrayBound(left=ipxact.Expression("(2)-1"), right=ipxact.Expression("0"))]
    assert component.parameters[0].arrays == arrays
    assert component.model.component_instantiations[0].module_parameters[0].arrays == arrays


_LOCALPARAM_PORT_MODULE = """\
module core #(
    parameter int N_SOURCE = 16,
    parameter int N_TARGET = 1,
    localparam int SRCW = $clog2(N_SOURCE)
) (
    output logic [N_TARGET*(SRCW-1):0] irq_id_o
);
endmodule
"""


def test_localparam_used_by_a_port_range_is_an_immediate_parameter(tmp_path):
    sv_file = tmp_path / "core.sv"
    sv_file.write_text(_LOCALPARAM_PORT_MODULE)
    metadata = tmp_path / "core_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    component = _import(sv_file, metadata=str(metadata))

    srcw = ipxact.Parameter(
        name="SRCW", value=ipxact.Expression("$clog2(N_SOURCE)"), resolve="immediate", parameter_id="SRCW"
    )
    assert component.parameters[2:] == [srcw]
    # A localparam cannot be overridden at instantiation.
    module_params = component.model.component_instantiations[0].module_parameters
    assert [p.name for p in module_params] == ["N_SOURCE", "N_TARGET"]

    resolve = parameter_resolver(component.parameters)
    (vector,) = component.model.ports[0].wire.vectors
    width = evaluate(vector.left, resolve_parameter=resolve) - evaluate(vector.right, resolve_parameter=resolve) + 1
    assert width == 4


def test_only_used_localparams_are_parameters_through_other_localparams(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m #(\n"
        "  parameter int N = 16,\n"
        "  localparam int A = $clog2(N),\n"
        "  localparam int B = A + 1,\n"
        "  localparam int UNUSED = 3,\n"
        "  localparam int C = 2\n"
        ") (output logic [B-1:0] o, input logic [7:0] i [C]);\nendmodule\n"
    )
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    component = _import(sv_file, metadata=str(metadata))

    assert [(p.name, p.resolve) for p in component.parameters] == [
        ("N", "user"),
        ("A", "immediate"),
        ("B", "immediate"),
        ("C", "immediate"),
    ]


def test_body_localparam_used_by_a_body_parameter_is_a_parameter(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m (input logic clk);\n  localparam int L = 4;\n  parameter int P = L * 2;\nendmodule\n"
    )
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    component = _import(sv_file, metadata=str(metadata))

    assert [(p.name, p.resolve) for p in component.parameters] == [("P", "user"), ("L", "immediate")]
    assert evaluate(component.parameters[0].value, resolve_parameter=parameter_resolver(component.parameters)) == 8


def test_integer_type_port_is_exported_with_its_width(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m (input int a, output byte b);\nendmodule\n")
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    ports_by_name = {p.name: p for p in _import(sv_file, metadata=str(metadata)).model.ports}
    assert ports_by_name["a"].wire.vectors == [
        ipxact.Vector(left=ipxact.Expression("31"), right=ipxact.Expression("0"))
    ]
    assert ports_by_name["b"].wire.vectors == [
        ipxact.Vector(left=ipxact.Expression("7"), right=ipxact.Expression("0"))
    ]


def test_unknown_metadata_key_raises(tmp_path):
    bad_metadata = tmp_path / "typo.json"
    bad_metadata.write_text('{"vendor": "Vendor", "library": "Library", "registerfile": "regs.rdl"}')

    with pytest.raises(ValueError, match="unknown key\\(s\\) registerfile"):
        _import(FIXTURES / "adder" / "adder.sv", metadata=str(bad_metadata))


def test_metadata_that_is_not_an_object_raises(tmp_path):
    bad_metadata = tmp_path / "list.json"
    bad_metadata.write_text('[{"vendor": "Vendor", "library": "Library"}]')

    with pytest.raises(ValueError, match="must contain a JSON object, got: list"):
        _import(FIXTURES / "adder" / "adder.sv", metadata=str(bad_metadata))


def test_list_option_values_are_stripped(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "defs.svh").write_text("`define DW 16\n")
    sv_file = tmp_path / "m.sv"
    sv_file.write_text('`include "defs.svh"\nmodule m (input logic [`DW-1:0] data);\nendmodule\n')
    metadata = tmp_path / "m_ipxact.json"
    metadata.write_text('{"vendor": "Vendor", "library": "Library"}')

    # " inc" with its leading space would not be found as an include directory.
    component = _import(sv_file, metadata=str(metadata), include=f"other, {tmp_path / 'inc'}")
    assert component.model.ports[0].wire.vectors[0].left == ipxact.Expression("16-1")


def test_import_adds_component_as_target_and_keeps_existing_documents():
    other = ipxact.Component(vlnv=ipxact.VLNV("Vendor", "Library", "other", "1.0"))
    library = Library()
    library.add(other)

    SVImporter().import_(
        FIXTURES / "adder" / "adder.sv", library, metadata=str(FIXTURES / "adder" / "adder_ipxact.json")
    )

    assert [component.vlnv.name for component in library.targets()] == ["adder"]
    assert library.get(other.vlnv) is other
    assert library.diagnostics == []


def test_import_replaces_previous_output_of_same_vlnv():
    # e.g. the component exported by a previous run, scanned from a --lib folder.
    library = Library()
    library.add(ipxact.Component(vlnv=ipxact.VLNV("Vendor", "Library", "adder", "1.0")))

    SVImporter().import_(
        FIXTURES / "adder" / "adder.sv", library, metadata=str(FIXTURES / "adder" / "adder_ipxact.json")
    )

    (component,) = library.documents()
    assert component in library.targets()
    assert [port.name for port in component.model.ports] == ["a", "b", "o"]
    assert library.diagnostics == []


def test_vlnv_and_register_file_as_options_instead_of_metadata():
    component = _import(
        FIXTURES / "basic_regs" / "basic_regs.sv",
        vlnv_vendor="Vendor",
        vlnv_library="Library",
        vlnv_version="2.0",
        registerFile=str(FIXTURES / "basic_regs" / "basic_regs.rdl"),
    )

    assert component.vlnv == ipxact.VLNV("Vendor", "Library", "basic_regs", "2.0")
    assert [memory_map.name for memory_map in component.memory_maps] == ["basic_regs_mmap"]


def test_version_option_defaults_to_1_0():
    component = _import(FIXTURES / "adder" / "adder.sv", vlnv_vendor="Vendor", vlnv_library="Library")

    assert component.vlnv == ipxact.VLNV("Vendor", "Library", "adder", "1.0")


def test_metadata_with_vlnv_options_raises():
    with pytest.raises(ValueError, match="option\\(s\\) vlnv_vendor, vlnv_version cannot be used with option 'metadata'"):
        _import(
            FIXTURES / "adder" / "adder.sv",
            metadata=str(FIXTURES / "adder" / "adder_ipxact.json"),
            vlnv_vendor="Other",
            vlnv_version="2.0",
        )


def test_missing_metadata_and_vlnv_options_raises():
    with pytest.raises(ValueError, match="missing required option\\(s\\) vlnv_library, or option 'metadata'"):
        _import(FIXTURES / "adder" / "adder.sv", vlnv_vendor="Vendor")


def test_vlnv_option_of_wrong_type_raises():
    with pytest.raises(ValueError, match="option 'vlnv_version' must be a string, got: 2"):
        _import(FIXTURES / "adder" / "adder.sv", vlnv_vendor="Vendor", vlnv_library="Library", vlnv_version=2)


def test_cli_writes_component_xml_by_default(tmp_path):
    exit_code = main(
        [
            "sv",
            str(FIXTURES / "adder" / "adder.sv"),
            "--option",
            f"metadata={FIXTURES / 'adder' / 'adder_ipxact.json'}",
            "--output",
            str(tmp_path),
        ]
    )

    assert exit_code == 0
    assert [path.name for path in tmp_path.iterdir()] == ["Vendor_Library_adder_1.0.xml"]
    assert ipxact.parse_file(tmp_path / "Vendor_Library_adder_1.0.xml") == _import(
        FIXTURES / "adder" / "adder.sv", metadata=str(FIXTURES / "adder" / "adder_ipxact.json")
    )


def test_cli_no_xml_writes_nothing(tmp_path):
    exit_code = main(
        [
            "sv",
            str(FIXTURES / "adder" / "adder.sv"),
            "--option",
            f"metadata={FIXTURES / 'adder' / 'adder_ipxact.json'}",
            "--output",
            str(tmp_path),
            "--no-xml",
        ]
    )

    assert exit_code == 0
    assert list(tmp_path.iterdir()) == []
