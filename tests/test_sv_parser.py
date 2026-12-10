from pathlib import Path

import pytest

from xactflow_sv.sv_parser import (
    extract_local_parameters,
    extract_module_name,
    extract_parameters,
    extract_ports,
    find_module,
    parse_sv,
    resolve_port_types,
    used_local_parameters,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _header(sv_file: Path) -> dict:
    tree_json = parse_sv(sv_file, [])
    module_node = find_module(tree_json)
    return module_node.get("header", {})


def test_extract_module_name_and_plain_wire_ports():
    header = _header(FIXTURES / "adder" / "adder.sv")

    assert extract_module_name(header) == "adder"
    assert extract_parameters(header) == []
    assert extract_ports(header) == [
        {
            "name": "a",
            "direction": "in",
            "is_interface": False,
            "is_struct": False,
            "type_name": "",
            "packed_dims": [("7", "0")],
            "unpacked_dims": [],
        },
        {
            "name": "b",
            "direction": "in",
            "is_interface": False,
            "is_struct": False,
            "type_name": "",
            "packed_dims": [("7", "0")],
            "unpacked_dims": [],
        },
        {
            "name": "o",
            "direction": "out",
            "is_interface": False,
            "is_struct": False,
            "type_name": "",
            "packed_dims": [("8", "0")],
            "unpacked_dims": [],
        },
    ]


def test_extract_parameters_with_parametric_vector_width():
    header = _header(FIXTURES / "apb_gpio" / "apb_gpio.sv")

    assert extract_parameters(header) == [{"name": "DATA_W", "dataType": "int", "value": "8", "arrays": []}]

    ports_by_name = {p["name"]: p for p in extract_ports(header)}
    assert ports_by_name["pwdata"]["packed_dims"] == [("DATA_W-1", "0")]
    assert ports_by_name["paddr"]["packed_dims"] == [("3", "0")]


def test_direction_less_first_port_defaults_to_inout(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m ([7:0] a, input logic [7:0] b);\nendmodule\n")

    header = _header(sv_file)
    ports_by_name = {p["name"]: p for p in extract_ports(header)}
    assert ports_by_name["a"]["direction"] == "inout"
    assert ports_by_name["b"]["direction"] == "in"


def test_explicit_ansi_port_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m(output .foo(internal_sig), input logic bar);\nlogic internal_sig;\nendmodule\n"
    )

    with pytest.raises(NotImplementedError, match="ExplicitAnsiPort"):
        extract_ports(_header(sv_file))


def test_non_ansi_port_list_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m(a, b);\ninput a;\noutput b;\nendmodule\n")

    with pytest.raises(NotImplementedError, match="ImplicitNonAnsiPort"):
        extract_ports(_header(sv_file))


def test_indexed_part_select_dimension_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m(input logic [BASE+:8] foo);\nparameter BASE = 0;\nendmodule\n")

    with pytest.raises(NotImplementedError, match="AscendingRangeSelect"):
        extract_ports(_header(sv_file))


def test_shorthand_unpacked_array_size_dimension():
    header = _header(FIXTURES / "unsupported" / "unpacked_port.sv")

    ports_by_name = {p["name"]: p for p in extract_ports(header)}
    assert ports_by_name["mem_sized"]["unpacked_dims"] == [("(16)-1", "0")]
    assert ports_by_name["ways"]["unpacked_dims"] == [("(NumWays)-1", "0")]


def test_shorthand_unpacked_array_size_is_parenthesized_to_keep_precedence(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m #(\n"
        "    parameter int ADDR_WIDTH = 4\n"
        ") (\n"
        "    output logic [7:0] mem [1 << ADDR_WIDTH]\n"
        ");\nendmodule\n"
    )

    ports_by_name = {p["name"]: p for p in extract_ports(_header(sv_file))}
    # Without the parentheses, "1<<ADDR_WIDTH-1" would be misread as "1 << (ADDR_WIDTH-1)"
    # instead of the intended "(1<<ADDR_WIDTH)-1".
    assert ports_by_name["mem"]["unpacked_dims"] == [("(1<<ADDR_WIDTH)-1", "0")]


def test_array_size_shorthand_on_a_packed_port_dimension_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m(output logic [4] x);\nendmodule\n")

    # [N] is only valid SV grammar for an unpacked dimension; a bare [N] as a packed
    # dimension (meant as [3:0], say) must not be silently reinterpreted as array-size
    # shorthand just because pyslang's syntax-only parse doesn't reject it either.
    with pytest.raises(NotImplementedError, match="BitSelect"):
        extract_ports(_header(sv_file))


def test_array_size_shorthand_on_a_packed_parameter_dimension_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m #(parameter logic [4] BAD = 0) (input logic clk);\nendmodule\n")

    with pytest.raises(NotImplementedError, match="BitSelect"):
        extract_parameters(_header(sv_file))


def test_zero_size_unpacked_array_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m(output logic [7:0] mem [0]);\nendmodule\n")

    with pytest.raises(NotImplementedError, match="zero-size"):
        extract_ports(_header(sv_file))


def test_queue_dimension_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m(output logic [7:0] mem_q [$]);\nendmodule\n")

    # A queue's specifier has no "selector" at all (unlike a range or [N] array size), so
    # this must be rejected by the specifier's own kind, not silently pass through as if
    # there were nothing to reject.
    with pytest.raises(NotImplementedError, match="QueueDimensionSpecifier"):
        extract_ports(_header(sv_file))


def test_syntax_error_raises_with_file_and_line(tmp_path):
    sv_file = tmp_path / "m.sv"
    # Missing comma after port 'a': pyslang would otherwise recover by dropping port 'b'.
    sv_file.write_text(
        "module m (\n  input logic a\n  output logic b,\n  input logic c\n);\nendmodule\n"
    )

    with pytest.raises(ValueError, match=r"m\.sv:2:16: error: expected ','"):
        parse_sv(sv_file, [])


def test_missing_include_file_raises(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text('`include "defs.svh"\nmodule m (input logic [`DW-1:0] data);\nendmodule\n')

    with pytest.raises(ValueError, match="'defs.svh': No such file or directory"):
        parse_sv(sv_file, [])


def test_include_dirs_are_searched(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "defs.svh").write_text("`define DW 16\n")
    sv_file = tmp_path / "m.sv"
    sv_file.write_text('`include "defs.svh"\nmodule m (input logic [`DW-1:0] data);\nendmodule\n')

    tree_json = parse_sv(sv_file, [], [str(tmp_path / "inc")])
    ports = extract_ports(find_module(tree_json).get("header", {}))
    assert ports[0]["packed_dims"] == [("16-1", "0")]


def test_several_modules_without_module_name_raises(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module helper (input logic x);\nendmodule\nmodule top (input logic clk);\nendmodule\n")

    with pytest.raises(ValueError, match=r"several modules \(helper, top\)"):
        find_module(parse_sv(sv_file, []))


def test_module_name_selects_the_module(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module helper (input logic x);\nendmodule\nmodule top (input logic clk);\nendmodule\n")

    module_node = find_module(parse_sv(sv_file, []), "top")
    assert extract_module_name(module_node.get("header", {})) == "top"


def test_unknown_module_name_raises(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module helper (input logic x);\nendmodule\n")

    with pytest.raises(ValueError, match="module 'top' not found in input file, found: helper"):
        find_module(parse_sv(sv_file, []), "top")


def _parameters(tmp_path, source: str) -> list[dict]:
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(source)
    module_node = find_module(parse_sv(sv_file, []))
    return extract_parameters(module_node.get("header", {}), module_node.get("members", []))


def test_parameter_without_keyword_after_localparam_is_local(tmp_path):
    params = _parameters(
        tmp_path,
        "module m #(\n  parameter int P = 1,\n  localparam int L = 4,\n  int A = 5\n) (input logic clk);\nendmodule\n",
    )

    # Per the SV LRM, 'A' takes the 'localparam' keyword of the declaration before it.
    assert [p["name"] for p in params] == ["P"]


def test_first_parameter_without_keyword_is_a_parameter(tmp_path):
    params = _parameters(tmp_path, "module m #(int A = 5, localparam int L = 4) (input logic clk);\nendmodule\n")

    assert [p["name"] for p in params] == ["A"]


def test_body_parameters_without_parameter_port_list(tmp_path):
    params = _parameters(
        tmp_path,
        "module m (input logic clk);\n"
        "  parameter int WIDTH = 8, DEPTH = 4;\n"
        "  localparam int L = 1;\n"
        "  parameter type T = logic;\n"
        "endmodule\n",
    )

    assert [(p["name"], p["dataType"], p["value"]) for p in params] == [
        ("WIDTH", "int", "8"),
        ("DEPTH", "int", "4"),
        ("T", "type", "logic"),
    ]


def test_body_parameters_are_local_with_a_parameter_port_list(tmp_path):
    params = _parameters(
        tmp_path, "module m #(parameter int P = 1) (input logic clk);\n  parameter int B = 2;\nendmodule\n"
    )

    # With a parameter port list, the SV LRM makes a body 'parameter' a localparam.
    assert [p["name"] for p in params] == ["P"]


def test_extract_local_parameters(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m #(\n"
        "  parameter int P = 1,\n"
        "  localparam int L = P + 1,\n"
        "  int A = 5,\n"
        "  localparam type T = logic\n"
        ") (input logic clk);\n"
        "  localparam int BODY = 2;\n"
        "endmodule\n"
    )
    module_node = find_module(parse_sv(sv_file, []))

    # 'A' is local (see above), the type localparam and the body ones are left out.
    local_params = extract_local_parameters(module_node.get("header", {}), module_node.get("members", []))
    assert [(p["name"], p["value"]) for p in local_params] == [("L", "P+1"), ("A", "5")]


def test_used_local_parameters_skips_names_that_are_not_references():
    local_params = [{"name": n, "value": "1", "arrays": []} for n in ("hFF", "clog2", "W", "pkg", "X")]
    ports = [{"packed_dims": [("8'hFF + $clog2(4) + pkg::W", "0")], "unpacked_dims": []}]

    assert used_local_parameters(local_params, [], ports) == []
    ports[0]["unpacked_dims"] = [("X", "0")]
    assert [p["name"] for p in used_local_parameters(local_params, [], ports)] == ["X"]


@pytest.mark.parametrize("declaration", ["parameter int N", "parameter type T"])
def test_parameter_without_default_raises_not_implemented(tmp_path, declaration):
    with pytest.raises(NotImplementedError, match="has no default value"):
        _parameters(tmp_path, f"module m #({declaration}) (input logic clk);\nendmodule\n")


def test_parameter_data_type_keeps_signing_and_implicit_base_type(tmp_path):
    params = _parameters(
        tmp_path,
        "module m #(\n"
        "  parameter bit signed [3:0] SB = -2,\n"
        "  parameter signed [3:0] IMPL = 3,\n"
        "  parameter [7:0] IMPL_RANGE = 3,\n"
        "  parameter IMPL_NONE = 3,\n"
        "  parameter signed IMPL_SIGNED = -3,\n"
        "  parameter int unsigned U = 1\n"
        ") (input logic clk);\nendmodule\n",
    )

    assert {p["name"]: p["dataType"] for p in params} == {
        "SB": "bit signed [3:0]",
        "IMPL": "logic signed [3:0]",
        "IMPL_RANGE": "logic [7:0]",
        "IMPL_NONE": "int",
        "IMPL_SIGNED": "int signed",
        "U": "int unsigned",
    }


def test_parameter_unpacked_dimensions(tmp_path):
    params = _parameters(
        tmp_path,
        "module m #(parameter int ARR [2] = '{1, 2}, parameter int RNG [0:3] = '{0, 1, 2, 3}) "
        "(input logic clk);\nendmodule\n",
    )

    assert {p["name"]: p["arrays"] for p in params} == {"ARR": [("(2)-1", "0")], "RNG": [("0", "3")]}


def test_integer_type_ports_get_their_width(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m (\n"
        "  input byte a_byte, input shortint a_shortint, input int a_int, input int unsigned a_uint,\n"
        "  input integer a_integer, input longint a_longint, input time a_time,\n"
        "  output int a_int_arr [2]\n"
        ");\nendmodule\n"
    )

    ports_by_name = {p["name"]: p for p in extract_ports(_header(sv_file))}
    assert {name: p["packed_dims"] for name, p in ports_by_name.items()} == {
        "a_byte": [("7", "0")],
        "a_shortint": [("15", "0")],
        "a_int": [("31", "0")],
        "a_uint": [("31", "0")],
        "a_integer": [("31", "0")],
        "a_longint": [("63", "0")],
        "a_time": [("63", "0")],
        "a_int_arr": [("31", "0")],
    }
    assert ports_by_name["a_int_arr"]["unpacked_dims"] == [("(2)-1", "0")]


@pytest.mark.parametrize(
    "data_type, kind",
    [
        ("real", "RealType"),
        ("shortreal", "ShortRealType"),
        ("realtime", "RealTimeType"),
        ("string", "StringType"),
        ("chandle", "CHandleType"),
        ("event", "EventType"),
    ],
)
def test_port_type_without_bit_width_raises_not_implemented(tmp_path, data_type, kind):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(f"module m (input {data_type} a);\nendmodule\n")

    with pytest.raises(NotImplementedError, match=f"port 'a' has data type '{data_type}' \\({kind}\\)"):
        extract_ports(_header(sv_file))


def test_port_without_direction_and_type_takes_the_previous_port_header(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "module m (\n"
        "  input logic [7:0] a, b, input int c, d, input apb_req_t r1, r2,\n"
        "  apb_if.slave s0, s1, input wire [3:0] w0, w1,\n"
        "  output logic [3:0] e [2], f, output g\n"
        ");\nendmodule\n"
    )

    with pytest.warns(UserWarning, match="'apb_req_t'"):
        ports_by_name = {p["name"]: p for p in extract_ports(_header(sv_file))}
    for first, second in [("a", "b"), ("c", "d"), ("r1", "r2"), ("s0", "s1"), ("w0", "w1")]:
        assert ports_by_name[second] == {**ports_by_name[first], "name": second}
    # The data type is inherited, not the unpacked dimensions of the previous declarator.
    assert ports_by_name["f"]["packed_dims"] == [("3", "0")]
    assert ports_by_name["f"]["unpacked_dims"] == []
    # A port with its own direction does not inherit the previous data type.
    assert ports_by_name["g"]["packed_dims"] == []


def test_duplicate_module_names_raise(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m (input logic x);\nendmodule\nmodule m (input logic y);\nendmodule\n")

    with pytest.raises(ValueError, match="declares module\\(s\\) m more than once"):
        find_module(parse_sv(sv_file, []), "m")


TYPEDEF_PORTS = FIXTURES / "typedef_ports"


def _typedef_ports(package_files):
    sv_file = TYPEDEF_PORTS / "typedef_ports.sv"
    port_types = resolve_port_types(sv_file, "typedef_ports", [], package_files=package_files)
    return {p["name"]: p for p in extract_ports(_header(sv_file), port_types)}


def test_typedef_ports_take_their_kind_and_packedness_from_the_package():
    ports = _typedef_ports([str(TYPEDEF_PORTS / "types_pkg.sv")])

    def struct(name):
        return {key: ports[name][key] for key in ("is_struct", "struct_type", "packed", "type_name")}

    assert struct("packed_req_i") == {
        "is_struct": True, "struct_type": "struct", "packed": True, "type_name": "types_pkg::packed_req_t"
    }
    assert struct("unpacked_req_i") == {
        "is_struct": True, "struct_type": "struct", "packed": False, "type_name": "unpacked_req_t"
    }
    assert struct("packed_word_i") == {
        "is_struct": True, "struct_type": "union", "packed": True, "type_name": "packed_word_t"
    }
    assert struct("unpacked_word_o") == {
        "is_struct": True, "struct_type": "union", "packed": False, "type_name": "unpacked_word_t"
    }
    # A typedef of a typedef resolves to the struct it names.
    assert struct("alias_req_i")["packed"] is True
    # An array of structs is resolved through to its element type, unpacked dimensions staying
    # the port's arrays.
    assert ports["packed_reqs_i"]["packed"] is True
    assert ports["unpacked_reqs_i"]["packed"] is False
    assert ports["unpacked_reqs_i"]["unpacked_dims"] == [("(2)-1", "0")]


def test_enum_and_vector_typedef_ports_are_wire_ports_of_their_width():
    ports = _typedef_ports([str(TYPEDEF_PORTS / "types_pkg.sv")])

    assert ports["state_o"]["is_struct"] is False
    assert ports["state_o"]["type_name"] == "state_t"
    assert ports["state_o"]["packed_dims"] == [("1", "0")]
    assert ports["half_o"]["packed_dims"] == [("15", "0")]
    # The port's own packed dimensions are part of its width.
    assert ports["halves_o"]["packed_dims"] == [("31", "0")]


def test_unresolved_typedef_port_is_unpacked_with_a_warning():
    with pytest.warns(UserWarning) as record:
        ports = _typedef_ports([])

    messages = [str(w.message) for w in record]
    assert any("'types_pkg::packed_req_t' of port 'packed_req_i'" in m for m in messages)
    assert ports["packed_req_i"]["is_struct"] is True
    assert ports["packed_req_i"]["packed"] is False
    # Without the package, an enum typedef cannot be told from a struct either.
    assert ports["state_o"]["is_struct"] is True


def test_typedef_in_the_module_file_is_resolved_without_package_files(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("typedef struct { logic a; } s_t;\nmodule m (input s_t s);\nendmodule\n")

    port_types = resolve_port_types(sv_file, "m", [])
    (port,) = extract_ports(_header(sv_file), port_types)
    assert (port["is_struct"], port["packed"]) == (True, False)


def test_only_the_chosen_module_is_resolved(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text(
        "typedef struct packed { logic a; } s_t;\n"
        "module top (input s_t t);\n  m u (.s(t));\nendmodule\n"
        "module m (input s_t s);\nendmodule\n"
    )

    assert resolve_port_types(sv_file, "m", []) == {
        "s": {
            "kind": "struct",
            "packed": True,
            "sub_ports": [{"name": "a", "kind": "wire", "type_name": "", "packed_dims": [], "unpacked_dims": []}],
        }
    }


def test_struct_field_of_a_package_not_given_is_named_in_the_warning(tmp_path):
    a_pkg = tmp_path / "a_pkg.sv"
    a_pkg.write_text("package a_pkg;\n  typedef struct { b_pkg::mid_t mid; logic x; } top_t;\nendpackage\n")
    b_pkg = tmp_path / "b_pkg.sv"
    b_pkg.write_text("package b_pkg;\n  typedef struct packed { logic v; } mid_t;\nendpackage\n")
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("module m (input a_pkg::top_t t);\nendmodule\n")

    with pytest.warns(UserWarning, match="the type 'b_pkg::mid_t' of field 'mid' cannot be resolved"):
        port_types = resolve_port_types(sv_file, "m", [], package_files=[str(a_pkg)])
    # The port itself is resolved, only its subPorts are left out.
    assert port_types["t"] == {"kind": "struct", "packed": False, "sub_ports": None}

    port_types = resolve_port_types(sv_file, "m", [], package_files=[str(a_pkg), str(b_pkg)])
    assert [s["name"] for s in port_types["t"]["sub_ports"][0]["sub_ports"]] == ["v"]


def test_typedef_without_bit_width_raises_not_implemented(tmp_path):
    sv_file = tmp_path / "m.sv"
    sv_file.write_text("typedef real r_t;\nmodule m (input r_t a);\nendmodule\n")

    port_types = resolve_port_types(sv_file, "m", [])
    with pytest.raises(NotImplementedError, match="port 'a' has data type 'r_t'"):
        extract_ports(_header(sv_file), port_types)


def test_missing_package_file_raises(tmp_path):
    with pytest.raises(ValueError, match="package file .*missing_pkg.sv not found"):
        _typedef_ports([str(tmp_path / "missing_pkg.sv")])


def test_package_file_with_errors_raises(tmp_path):
    bad_pkg = tmp_path / "bad_pkg.sv"
    bad_pkg.write_text("package bad_pkg;\n  typedef struct { logic a } s_t;\nendpackage\n")

    with pytest.raises(ValueError, match="bad_pkg.sv has SystemVerilog errors"):
        _typedef_ports([str(bad_pkg)])
