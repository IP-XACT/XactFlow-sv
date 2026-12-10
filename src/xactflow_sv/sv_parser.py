"""sv_parser.py: read a SystemVerilog module's parameters and ports into plain dicts.

Uses pyslang to parse the file into a SyntaxTree, then reads the tree as JSON. Only the
module's parameters and ports are read (the header, plus the body parameters when there is
no parameter port list). Types, values, and dimension expressions are taken verbatim from the
source text, matching how IP-XACT's own expression model treats them.

The one exception is a port whose type is a typedef: whether it is a packed or unpacked
struct, a union or a plain vector is only known from the typedef, which usually lives in a
package of another file. resolve_port_types() elaborates the module with those package files
to find out, and extract_ports() takes its result.
"""

from __future__ import annotations

import json
import re
import warnings
from pathlib import Path
from typing import Optional

import pyslang


def _bag(defines: list[str], include_dirs: Optional[list[str]]) -> pyslang.Bag:
    options = pyslang.parsing.PreprocessorOptions()
    options.predefines = list(defines)
    options.additionalIncludePaths = list(include_dirs or [])
    bag = pyslang.Bag()
    bag.preprocessorOptions = options
    return bag


def _syntax_tree(sv_file: Path, source_manager: pyslang.SourceManager, bag: pyslang.Bag) -> pyslang.syntax.SyntaxTree:
    """Parse `sv_file`, raising a ValueError on any SystemVerilog error."""
    tree = pyslang.syntax.SyntaxTree.fromFile(str(sv_file), source_manager, bag)

    errors = [d for d in tree.diagnostics if d.isError()]
    if errors:
        raise ValueError(
            f"{sv_file} has SystemVerilog errors:\n" + pyslang.DiagnosticEngine.reportAll(source_manager, errors)
        )
    return tree


def parse_sv(sv_file: Path, defines: list[str], include_dirs: Optional[list[str]] = None) -> dict:
    """Parse `sv_file` with pyslang and return its SyntaxTree as a dict."""
    tree = _syntax_tree(sv_file, pyslang.SourceManager(), _bag(defines, include_dirs))
    return json.loads(tree.to_json())


_STRUCT_KINDS = {
    pyslang.ast.SymbolKind.PackedStructType: ("struct", True),
    pyslang.ast.SymbolKind.UnpackedStructType: ("struct", False),
    pyslang.ast.SymbolKind.PackedUnionType: ("union", True),
    pyslang.ast.SymbolKind.UnpackedUnionType: ("union", False),
}


class _UnsupportedField(Exception):
    """A struct or union field that cannot be described as a sub-port."""


def _range(constant_range: pyslang.ConstantRange) -> tuple[str, str]:
    return str(constant_range.left), str(constant_range.right)


# The scope pyslang appends to the name of an anonymous struct or union, e.g. "pkg.s$3" in
# "struct packed{logic x;}pkg.s$3".
_ANONYMOUS_TYPE_SCOPE = re.compile(r"\}[\w.]*\$\d+")


def _sub_port(field: pyslang.ast.FieldSymbol) -> dict:
    """A struct or union field as a sub-port dict with keys: name, kind ("wire", "struct" or
    "union"), type_name, packed_dims, unpacked_dims, plus packed and sub_ports for a struct or
    union. type_name is the field's typedef, "" if none, but for a struct or union, which needs
    a typeName (port.xsd), it is the SV text of an anonymous one, e.g. "struct packed{logic x;}".

    Dimensions are elaborated values, e.g. ("7", "0") for `logic [W-1:0]` with W = 8.
    """
    field_type = field.type
    unpacked_dims = []
    while field_type.canonicalType.kind == pyslang.ast.SymbolKind.FixedSizeUnpackedArrayType:
        unpacked_dims.append(_range(field_type.canonicalType.range))
        field_type = field_type.canonicalType.arrayElementType
    packed_dims = []
    base = field_type
    while base.canonicalType.isPackedArray:
        packed_dims.append(_range(base.canonicalType.range))
        base = base.canonicalType.arrayElementType

    type_name = str(field_type) if field_type.isAlias else str(base) if base.isAlias else ""
    entry = {"name": field.name, "type_name": type_name, "packed_dims": packed_dims, "unpacked_dims": unpacked_dims}
    canonical = base.canonicalType
    if canonical.isError:
        # e.g. a type of another package, whose file was not given. Its name is only in the source.
        written = str(field.declaredType.typeSyntax).strip()
        raise _UnsupportedField(
            f"the type '{written}' of field '{field.name}' cannot be resolved, give the file that "
            "declares it as a package file ('package' option)"
        )
    if canonical.kind in _STRUCT_KINDS:
        struct_type, packed = _STRUCT_KINDS[canonical.kind]
        entry.update(kind=struct_type, packed=packed, sub_ports=[_sub_port(f) for f in canonical])
        entry["type_name"] = type_name or _ANONYMOUS_TYPE_SCOPE.sub("}", str(canonical))
    elif canonical.isIntegral:
        # An enum or a built-in integer type has no packed dimension to give its width.
        if not canonical.isScalar:
            packed_dims.append((str(canonical.bitWidth - 1), "0"))
        entry["kind"] = "wire"
    else:
        raise _UnsupportedField(f"field '{field.name}' of type '{field.type}' has no fixed bit width")
    return entry


def _resolved_type(port_name: str, port_type: pyslang.ast.Type) -> dict:
    """What `port_type` resolves to, its unpacked dimensions (the port's `arrays`) left out:
    - {"kind": "struct" or "union", "packed": bool, "sub_ports": list}, also for a packed array
      of a packed struct or union, whose packed dimensions are written on the port. sub_ports
      are its fields, see _sub_port(), or None if one cannot be described, with a warning;
    - {"kind": "integral", "width": int, "scalar": bool} for an enum or a vector;
    - {"kind": "unresolved"} when the type is not declared in the files given;
    - {"kind": "other"} for a type with no bit width, e.g. real or string.
    """
    while port_type.canonicalType.isUnpackedArray:
        port_type = port_type.canonicalType.arrayElementType
    base = port_type.canonicalType
    while base.isPackedArray:
        base = base.arrayElementType.canonicalType

    if base.isError:
        return {"kind": "unresolved"}
    if base.kind in _STRUCT_KINDS:
        struct_type, packed = _STRUCT_KINDS[base.kind]
        try:
            sub_ports: Optional[list[dict]] = [_sub_port(field) for field in base]
        except _UnsupportedField as exc:
            # subPorts are optional, so the port is still right without them, only less detailed.
            warnings.warn(f"port '{port_name}' is written without its subPorts: {exc}", stacklevel=3)
            sub_ports = None
        return {"kind": struct_type, "packed": packed, "sub_ports": sub_ports}
    if port_type.isIntegral:
        return {"kind": "integral", "width": port_type.bitWidth, "scalar": port_type.canonicalType.isScalar}
    return {"kind": "other"}


def resolve_port_types(
    sv_file: Path,
    module_name: str,
    defines: list[str],
    include_dirs: Optional[list[str]] = None,
    package_files: Optional[list[str]] = None,
) -> dict[str, dict]:
    """Elaborate module `module_name` of `sv_file` together with `package_files` (the files
    declaring the packages its port types come from), and return what the data type of each of
    its ports resolves to, by port name, see _resolved_type(). Interface ports are left out.

    Anything else the elaboration reports (an unknown submodule, an unresolved name in the
    module body) is ignored: only the port types are read, and a type that cannot be resolved
    is reported by extract_ports().
    """
    source_manager = pyslang.SourceManager()
    bag = _bag(defines, include_dirs)
    compilation_options = pyslang.ast.CompilationOptions()
    compilation_options.topModules = {module_name}
    bag.compilationOptions = compilation_options

    compilation = pyslang.ast.Compilation(bag)
    for package_file in package_files or []:
        if not Path(package_file).is_file():
            raise ValueError(f"package file {package_file} not found")
        compilation.addSyntaxTree(_syntax_tree(Path(package_file), source_manager, bag))
    compilation.addSyntaxTree(_syntax_tree(sv_file, source_manager, bag))

    result = {}
    for instance in compilation.getRoot().topInstances:
        if instance.name != module_name:
            continue
        for port in instance.body.portList:
            if port.kind == pyslang.ast.SymbolKind.Port:
                result[port.name] = _resolved_type(port.name, port.type)
    return result


def find_module(tree_json: dict, module_name: Optional[str] = None) -> dict:
    """Return the ModuleDeclaration node named `module_name`.

    Without `module_name`, the file must declare exactly one module: picking the first one
    would silently ignore the others.
    """
    modules = [m for m in tree_json.get("root", {}).get("members", []) if m.get("kind") == "ModuleDeclaration"]
    if not modules:
        raise ValueError("no module declaration found in input file")

    names = [extract_module_name(m.get("header", {})) for m in modules]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"input file declares module(s) {', '.join(duplicates)} more than once")

    by_name = dict(zip(names, modules))
    if module_name is not None:
        if module_name not in by_name:
            raise ValueError(f"module '{module_name}' not found in input file, found: {', '.join(by_name)}")
        return by_name[module_name]
    if len(modules) > 1:
        raise ValueError(
            f"input file declares several modules ({', '.join(by_name)}), choose one with the 'module' option"
        )
    return modules[0]


def _text(node: dict | list | str | None) -> str:
    """Recursively collect all 'text' leaf values from a JSON node, joined without spaces.

    This reassembles any expression exactly as written in the source (e.g. 'DATA_W-1',
    'pkg::CONST', '2**N'). Trivia (whitespace, comments) is intentionally skipped.
    """
    if node is None:
        return ""
    if isinstance(node, str):
        return ""  # bare strings are key names, not text
    if isinstance(node, list):
        return "".join(_text(n) for n in node)
    if isinstance(node, dict):
        kind = node.get("kind", "")
        if kind in ("Whitespace", "EndOfLine", "BlockComment", "LineComment"):
            return ""
        if "text" in node and not any(isinstance(v, dict) for v in node.values()):
            return node["text"]
        return "".join(_text(v) for k, v in node.items() if k != "kind")
    return ""


def _range_bounds(dim: dict, allow_size_shorthand: bool = False) -> tuple[str, str]:
    """Extract (left, right) from a VariableDimension node, as raw source text.

    A plain `[left:right]` selector (SimpleRangeSelect) gives the bounds directly. A lone
    `[N]` selector (BitSelect) is only valid SV grammar as an actual unpacked dimension (SV's
    shorthand for "array of N elements", implicitly bounded 0 to N-1, converted here to
    (N-1, 0)); pyslang's syntax-only parsing doesn't reject it appearing as a packed
    dimension too (e.g. a typo'd `logic [4] x` meaning `[3:0]`), so callers must only pass
    allow_size_shorthand=True when `dim` is actually an unpacked dimension. An indexed
    part-select (`[base+:width]`/`[base-:width]`, Ascending/DescendingRangeSelect) encodes a
    base and a width, not a left/right bound, and would need arithmetic to convert, so it is
    not yet supported.
    """
    spec = dim.get("specifier", {})
    sel = spec.get("selector", {})
    selector_kind = sel.get("kind", "")
    if allow_size_shorthand and selector_kind == "BitSelect":
        size = _text(sel.get("expr"))
        if size == "0":
            raise NotImplementedError("a zero-size array dimension ('[0]') is not supported")
        return f"({size})-1", "0"

    # A queue ([$]), dynamic array ([]), or wildcard ([*]) dimension has a different
    # specifier kind and no "selector", so it must be checked, not just the selector kind.
    is_range = spec.get("kind") == "RangeDimensionSpecifier"
    if not is_range or selector_kind != "SimpleRangeSelect":
        kind = selector_kind if is_range else spec.get("kind")
        raise NotImplementedError(
            f"dimension of kind '{kind}' is not yet supported, only a plain [left:right] range"
            + (" or a [N] array size is" if allow_size_shorthand else " is")
        )
    return _text(sel.get("left")), _text(sel.get("right"))


def _type_text(type_node: dict) -> str:
    """Return a parameter's data type as a string, built from the source text.

    The string is the type keyword, then the signing, then the packed dimensions, e.g.
    'int', 'int unsigned', 'bit signed [3:0]', 'logic [3:0]', 'my_pkg::my_t'.
    A parameter with no type keyword:
    - gets 'logic' when it has a range (`parameter signed [3:0] P` gives
      'logic signed [3:0]'),
    - gets 'int' otherwise, plus its signing if any (`parameter P = 3` gives 'int',
      `parameter signed P = 3` gives 'int signed'). Per the SV LRM, such a parameter takes the
      range of its final value, which is 'int' for the usual unsized literal.
    """
    if not type_node:
        return "int"  # implicit type, SV default is int for parameter

    kind = type_node.get("kind", "")

    if "keyword" in type_node and kind not in ("LogicType", "BitType", "RegType"):
        kw = _text(type_node["keyword"])
        signing = _text(type_node.get("signing")) if "signing" in type_node else ""
        return (kw + " " + signing).strip()

    if kind in ("LogicType", "BitType", "RegType", "ImplicitType"):
        kw = _text(type_node.get("keyword", {})) if kind != "ImplicitType" else "logic"
        signing = _text(type_node.get("signing"))
        dims = "".join(f"[{left}:{right}]" for left, right in _extract_dims(type_node))
        if kind == "ImplicitType" and not dims:
            return f"int {signing}".strip()
        return " ".join(part for part in (kw, signing, dims) if part)

    if kind in ("NamedType", "ScopedType"):
        return _text(type_node)

    return _text(type_node).strip() or "int"


def _value_text(declarator: dict) -> str:
    """Return the default value expression text for a parameter declarator."""
    init = declarator.get("initializer") or declarator.get("assignment")
    if not init:
        return ""
    expr = init.get("expr") or init.get("type")
    return _text(expr).strip()


def extract_module_name(header: dict) -> str:
    return _text(header.get("name", {}))


def _parameter_declarations(header: dict, members: Optional[list[dict]]) -> list[tuple[dict, bool]]:
    """Return the module's parameter declarations, as (declaration, is_local) pairs.

    Following the SV LRM:
    - If the module has a parameter port list (`#(...)`), only that list is read. A
      declaration without a keyword takes the keyword of the one before it, and the first
      one defaults to 'parameter'. Body parameters are then local, and cannot be used by the
      header (they are declared after it), so they are ignored.
    - Otherwise, the declarations of the module body (`members`) are read.
    """
    params_node = header.get("parameters")
    if params_node:
        declarations = params_node.get("declarations", [])
    else:
        declarations = [
            m.get("parameter", {}) for m in members or [] if m.get("kind") == "ParameterDeclarationStatement"
        ]

    result = []
    keyword = "ParameterKeyword"  # a first declaration without a keyword is a parameter
    for decl in declarations:
        if decl.get("kind") not in ("ParameterDeclaration", "TypeParameterDeclaration"):
            continue
        keyword = decl.get("keyword", {}).get("kind") or keyword
        result.append((decl, keyword == "LocalParamKeyword"))
    return result


def _declared_parameters(decl: dict) -> list[dict]:
    if decl.get("kind") == "TypeParameterDeclaration":
        return [
            _parameter(ta, "type", arrays=[]) for ta in decl.get("declarators", []) if ta.get("kind") == "TypeAssignment"
        ]
    dtype = _type_text(decl.get("type", {}))
    return [
        _parameter(d, dtype, arrays=_extract_dims(d, allow_size_shorthand=True))
        for d in decl.get("declarators", [])
        if d.get("kind") == "Declarator"
    ]


def extract_parameters(header: dict, members: Optional[list[dict]] = None) -> list[dict]:
    """Return the module's overridable parameters, as dicts: name, dataType, value, arrays.

    See _parameter_declarations() for which declarations are read. 'localparam' declarations
    are skipped, see extract_local_parameters().
    """
    return [
        p
        for decl, is_local in _parameter_declarations(header, members)
        if not is_local
        for p in _declared_parameters(decl)
    ]


def extract_local_parameters(header: dict, members: Optional[list[dict]] = None) -> list[dict]:
    """Return the module's 'localparam' value parameters, as extract_parameters() does.

    A 'localparam type' is skipped: it cannot be the value of an IP-XACT parameter.
    """
    return [
        p
        for decl, is_local in _parameter_declarations(header, members)
        if is_local and decl.get("kind") == "ParameterDeclaration"
        for p in _declared_parameters(decl)
    ]


# An identifier of an expression: not a system function ($clog2), not the base or digits of a
# based literal (8'hFF), not a member of a hierarchical or package name.
_IDENTIFIER = re.compile(r"(?<![\w$'.:])[A-Za-z_]\w*(?![\w$]|\s*::)")


def used_local_parameters(local_params: list[dict], params: list[dict], ports: list[dict]) -> list[dict]:
    """Return the `local_params` used by the parameter values and port dimensions, directly or
    through another local parameter, in their declaration order.

    The component has to declare them: an IP-XACT expression may only reference the
    parameterIds of its own document (SCR 5.18).
    """
    by_name = {p["name"]: p for p in local_params}

    def expressions(item: dict) -> list[str]:
        dims = item.get("arrays", []) + item.get("packed_dims", []) + item.get("unpacked_dims", [])
        texts = [item["value"]] if "value" in item else []
        texts += [bound for dim in dims for bound in dim]
        return texts + [text for sub_port in item.get("sub_ports", []) for text in expressions(sub_port)]

    used: set[str] = set()
    pending = [text for item in params + ports for text in expressions(item)]
    while pending:
        for name in _IDENTIFIER.findall(pending.pop()):
            if name in by_name and name not in used:
                used.add(name)
                pending.extend(expressions(by_name[name]))
    return [p for p in local_params if p["name"] in used]


def _parameter(declarator: dict, data_type: str, arrays: list[tuple[str, str]]) -> dict:
    name = _text(declarator.get("name"))
    value = _value_text(declarator)
    # A parameter without a default must be overridden by every instance, there is no value
    # to give the component parameter, and making one up would be silently wrong.
    if not value:
        raise NotImplementedError(f"parameter '{name}' has no default value, which is not yet supported")
    return {"name": name, "dataType": data_type, "value": value, "arrays": arrays}


# Map SV direction keyword kinds to IP-XACT direction strings.
_DIRECTION_MAP = {
    "InputKeyword": "in",
    "OutputKeyword": "out",
    "InOutKeyword": "inout",
    "RefKeyword": "inout",  # best approximation in IP-XACT
}


# Bit width of the SV built-in integer types, which have no packed dimensions to read it from.
_INTEGER_TYPE_WIDTHS = {
    "ByteType": 8,
    "ShortIntType": 16,
    "IntType": 32,
    "IntegerType": 32,
    "LongIntType": 64,
    "TimeType": 64,
}

# Port data type kinds whose width is given by their packed dimensions (none means 1 bit),
# or is unknown without elaboration for a struct/typedef reference. An empty kind is a port
# with no data type at all.
_DIMENSIONED_TYPE_KINDS = ("LogicType", "BitType", "RegType", "ImplicitType", "NamedType", "ScopedType", None)


def _is_bare_port_header(port_header: dict) -> bool:
    """True for a port header with no direction, no net/var keyword and no data type."""
    data_type = port_header.get("dataType", {})
    return (
        port_header.get("kind") == "VariablePortHeader"
        and set(port_header) <= {"kind", "dataType"}
        and data_type.get("kind") == "ImplicitType"
        and set(data_type) == {"kind"}
    )


def _extract_dims(node: dict, allow_size_shorthand: bool = False) -> list[tuple[str, str]]:
    """Return the (left, right) dimensions listed in `node`'s 'dimensions' field.
    """
    return [
        _range_bounds(d, allow_size_shorthand)
        for d in node.get("dimensions", [])
        if d.get("kind") == "VariableDimension"
    ]


def _typedef_port(name: str, type_name: str, resolved: Optional[dict]) -> dict:
    """The entries of the port dict of port `name`, of typedef `type_name`, that depend on what
    the typedef resolves to, see extract_ports()."""
    resolved = resolved or {"kind": "unresolved"}
    kind = resolved["kind"]
    if kind == "unresolved":
        warnings.warn(
            f"the type '{type_name}' of port '{name}' cannot be resolved, so the port is written as an "
            "unpacked struct: give the file that declares it as a package file ('package' option)",
            stacklevel=3,
        )
        return {"is_struct": True, "type_name": type_name, "struct_type": "struct", "packed": False}
    if kind in ("struct", "union"):
        entry = {"is_struct": True, "type_name": type_name, "struct_type": kind, "packed": resolved["packed"]}
        if resolved.get("sub_ports") is not None:
            entry["sub_ports"] = resolved["sub_ports"]
        return entry
    if kind == "integral":
        width = resolved["width"]
        return {"type_name": type_name, "packed_dims": [] if resolved["scalar"] else [(str(width - 1), "0")]}
    raise NotImplementedError(
        f"port '{name}' has data type '{type_name}', which is not yet supported, only integer, vector, "
        "enum and struct/union typedefs are"
    )


def extract_ports(header: dict, port_types: Optional[dict[str, dict]] = None) -> list[dict]:
    """Return a list of port dicts with keys:
    name, direction, is_interface, is_struct, type_name, packed_dims, unpacked_dims
    (plus iface_type, modport for interface ports, and struct_type, packed for struct ports, and
    sub_ports for a struct port whose fields are known, see _sub_port()).

    `port_types` is what the port types resolve to, from resolve_port_types(). A port whose type
    is a typedef becomes:
    - a struct port, with the struct_type ("struct" or "union") and packed-ness of the typedef;
    - a wire port if the typedef is an enum or a vector, its width as a single packed
      dimension, as it is not written on the port, and the typedef's name as type_name;
    - an unpacked struct port, with a warning, if the typedef cannot be resolved (it is not in
      `port_types`). Packed would be the more permissive guess: two packed struct ports are
      always compatible (IEEE 1685-2022 SCR 6.50), so a type mismatch would go unnoticed.
    """
    ports_node = header.get("ports", {})
    result = []

    # Carry the last seen direction across ports that omit it (ANSI implicit). Per the SV
    # LRM, a direction-less port with no preceding port defaults to inout, not in.
    last_direction = "inout"
    # Per the SV LRM, a port with no direction, port kind or data type (`b` in
    # `input logic [7:0] a, b`) takes all of them from the port before it.
    last_header = None

    for port in ports_node.get("ports", []):
        kind = port.get("kind")
        if kind == "Comma":
            continue
        if kind != "ImplicitAnsiPort":
            raise NotImplementedError(
                f"port list entry of kind '{kind}' is not yet supported, only implicit "
                "ANSI-style ports are (explicit ANSI ports and non-ANSI port lists need "
                "dedicated handling)"
            )

        port_header = port.get("header", {})
        if last_header is not None and _is_bare_port_header(port_header):
            port_header = last_header
        last_header = port_header
        declarator = port.get("declarator", {})
        name = _text(declarator.get("name", {}))

        dir_node = port_header.get("direction", {})
        dir_kind = dir_node.get("kind", "")
        direction = _DIRECTION_MAP.get(dir_kind, last_direction)
        if dir_kind:
            last_direction = direction

        if port_header.get("kind") == "InterfacePortHeader":
            iface_name = _text(port_header.get("nameOrKeyword", {}))
            modport = _text(port_header.get("modport", {}).get("member", {}))
            result.append(
                {
                    "name": name,
                    "direction": direction,
                    "is_interface": True,
                    "is_struct": False,
                    "iface_type": iface_name,
                    "modport": modport,
                    "packed_dims": [],
                    "unpacked_dims": _extract_dims(declarator, allow_size_shorthand=True),
                }
            )
            continue

        data_type = port_header.get("dataType", {})
        type_kind = data_type.get("kind")
        if type_kind in _INTEGER_TYPE_WIDTHS:
            packed_dims = [(str(_INTEGER_TYPE_WIDTHS[type_kind] - 1), "0")]
        elif type_kind in _DIMENSIONED_TYPE_KINDS:
            packed_dims = _extract_dims(data_type)
        else:
            # e.g. real, string, chandle, event: no bit width, so no IP-XACT wire vector.
            raise NotImplementedError(
                f"port '{name}' has data type '{_text(data_type)}' ({type_kind}), which is not yet "
                "supported, only integer, vector and struct/typedef types are"
            )
        unpacked_dims = _extract_dims(declarator, allow_size_shorthand=True)

        entry = {
            "name": name,
            "direction": direction,
            "is_interface": False,
            "is_struct": False,
            "type_name": "",
            "packed_dims": packed_dims,
            "unpacked_dims": unpacked_dims,
        }
        # A NamedType/ScopedType base (e.g. 'apb_req_t', 'my_pkg::my_req_t', or a
        # 'parameter type') is a typedef reference, not a builtin vector type.
        if type_kind in ("NamedType", "ScopedType"):
            entry.update(_typedef_port(name, _text(data_type), (port_types or {}).get(name)))
        result.append(entry)

    return result
