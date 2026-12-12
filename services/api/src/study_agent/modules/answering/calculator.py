"""Interpret a small mathematics language without executing Python source.

This file is also a standalone, standard-library-only subprocess entry point.
Model input is parsed as data, never evaluated or executed as Python bytecode.
"""

from __future__ import annotations

import ast
import math
import operator
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import cast

type Number = int | float
type Value = Number | str | list[Value] | tuple[Value, ...] | range | None

MAX_INTEGER_BITS = 4096
MAX_SEQUENCE_ITEMS = 10_000
MAX_STRING_CHARS = 128 * 1024
_MATH_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_MATH_FUNCTIONS: dict[str, Callable[..., Number]] = {
    "sqrt": math.sqrt,
    "ceil": math.ceil,
    "floor": math.floor,
    "trunc": math.trunc,
    "fabs": math.fabs,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "exp": math.exp,
    "pow": math.pow,
    "hypot": math.hypot,
    "radians": math.radians,
    "degrees": math.degrees,
    "isfinite": math.isfinite,
}
_BINARY_OPERATIONS: dict[type[ast.operator], Callable[[Number, Number], Number]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
}
_COMPARISONS: dict[type[ast.cmpop], Callable[[Number, Number], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BUILTIN_NAMES = {"print", "abs", "round", "int", "float", "min", "max", "sum", "len", "range"}
_ALLOWED_NODES = (
    ast.Module,
    ast.Assign,
    ast.AugAssign,
    ast.Expr,
    ast.For,
    ast.If,
    ast.Constant,
    ast.Name,
    ast.List,
    ast.Tuple,
    ast.Subscript,
    ast.IfExp,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.Call,
    ast.Attribute,
    ast.Load,
    ast.Store,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.LShift,
    ast.RShift,
    ast.BitAnd,
    ast.BitOr,
    ast.BitXor,
    ast.UAdd,
    ast.USub,
    ast.Invert,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)


class CalculationRejected(ValueError):
    """Input requests syntax or resources outside the mathematics language."""


def _number(value: Value) -> Number:
    if not isinstance(value, int | float):
        raise CalculationRejected("a number is required")
    return value


def _integer(value: Value) -> int:
    if not isinstance(value, int):
        raise CalculationRejected("an integer is required")
    return value


def _sequence(value: Value) -> list[Value] | tuple[Value, ...] | range:
    if not isinstance(value, list | tuple | range):
        raise CalculationRejected("a numeric sequence is required")
    return value


def _checked(value: Value) -> Value:
    # Count shared children on every occurrence: a tiny graph of repeated lists
    # can otherwise expand exponentially when print builds its representation.
    pending = [value]
    expanded_items = 0
    display_units = 0
    while pending:
        item = pending.pop()
        expanded_items += 1
        if expanded_items > MAX_SEQUENCE_ITEMS:
            raise CalculationRejected("expanded sequence size limit exceeded")
        if isinstance(item, int):
            if item.bit_length() > MAX_INTEGER_BITS:
                raise CalculationRejected("integer size limit exceeded")
            display_units += max(1, item.bit_length())
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise CalculationRejected("a finite result is required")
            display_units += 24
        elif isinstance(item, str):
            display_units += len(item)
        elif isinstance(item, list | tuple | range):
            if len(item) > MAX_SEQUENCE_ITEMS:
                raise CalculationRejected("sequence size limit exceeded")
            if not isinstance(item, range):
                pending.extend(item)
                display_units += 2 + 2 * len(item)
        if display_units > MAX_STRING_CHARS:
            raise CalculationRejected("expanded value size limit exceeded")
    return value


class Calculator:
    def __init__(self) -> None:
        self._variables: dict[str, Value] = {}

    def run(self, source: str) -> None:
        tree = ast.parse(source, mode="exec")
        for count, node in enumerate(ast.walk(tree)):
            if count >= 2000 or not isinstance(node, _ALLOWED_NODES):
                raise CalculationRejected("unsupported mathematics syntax")
            if isinstance(node, ast.Name) and node.id.startswith("_"):
                raise CalculationRejected("private names are not allowed")
        self._statements(tree.body)

    def _assign(self, target: ast.expr, value: Value) -> None:
        if not isinstance(target, ast.Name) or target.id in _BUILTIN_NAMES | {"math"}:
            raise CalculationRejected("only plain variable assignments are allowed")
        self._variables[target.id] = _checked(value)

    def _statements(self, statements: Iterable[ast.stmt]) -> None:
        for statement in statements:
            if isinstance(statement, ast.Assign):
                value = self._expression(statement.value)
                for target in statement.targets:
                    self._assign(target, value)
            elif isinstance(statement, ast.AugAssign):
                self._assign(
                    statement.target,
                    self._binary(
                        statement.op,
                        self._expression(statement.target),
                        self._expression(statement.value),
                    ),
                )
            elif isinstance(statement, ast.Expr):
                self._expression(statement.value)
            elif isinstance(statement, ast.If):
                self._statements(
                    statement.body if self._expression(statement.test) else statement.orelse
                )
            elif isinstance(statement, ast.For):
                for value in _sequence(self._expression(statement.iter)):
                    self._assign(statement.target, value)
                    self._statements(statement.body)
                self._statements(statement.orelse)
            else:
                raise CalculationRejected("unsupported statement")

    def _expression(self, node: ast.expr) -> Value:
        if isinstance(node, ast.Constant):
            if node.value is not None and not isinstance(node.value, int | float | str):
                raise CalculationRejected("unsupported constant")
            return _checked(cast(Value, node.value))
        if isinstance(node, ast.Name):
            if node.id not in self._variables:
                raise CalculationRejected("unknown variable")
            return self._variables[node.id]
        if isinstance(node, ast.List | ast.Tuple):
            values = [self._expression(item) for item in node.elts]
            return _checked(values if isinstance(node, ast.List) else tuple(values))
        if isinstance(node, ast.BinOp):
            return self._binary(node.op, self._expression(node.left), self._expression(node.right))
        if isinstance(node, ast.UnaryOp):
            value = self._expression(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            number = _number(value)
            if isinstance(node.op, ast.USub):
                return -number
            if isinstance(node.op, ast.UAdd):
                return number
            if isinstance(node.op, ast.Invert):
                return ~_integer(number)
        if isinstance(node, ast.BoolOp):
            value = self._expression(node.values[0])
            for operand in node.values[1:]:
                if (isinstance(node.op, ast.And) and not value) or (
                    isinstance(node.op, ast.Or) and value
                ):
                    break
                value = self._expression(operand)
            return value
        if isinstance(node, ast.Compare):
            left = _number(self._expression(node.left))
            for comparison, operand in zip(node.ops, node.comparators, strict=True):
                right = _number(self._expression(operand))
                if not _COMPARISONS[type(comparison)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self._expression(node.body if self._expression(node.test) else node.orelse)
        if isinstance(node, ast.Subscript):
            sequence = _sequence(self._expression(node.value))
            return sequence[_integer(self._expression(node.slice))]
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "math"
            and node.attr in _MATH_CONSTANTS
        ):
            return _MATH_CONSTANTS[node.attr]
        if isinstance(node, ast.Call):
            if node.keywords:
                raise CalculationRejected("keyword arguments are not allowed")
            values = [self._expression(argument) for argument in node.args]
            if isinstance(node.func, ast.Name) and node.func.id in _BUILTIN_NAMES:
                return _checked(self._call(node.func.id, values))
            if (
                isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "math"
            ):
                function = _MATH_FUNCTIONS.get(node.func.attr)
                if function is not None:
                    return _checked(function(*[_number(value) for value in values]))
        raise CalculationRejected("unsupported expression or function")

    @staticmethod
    def _binary(operation: ast.operator, left: Value, right: Value) -> Value:
        if isinstance(operation, ast.Add) and isinstance(left, str) and isinstance(right, str):
            return _checked(left + right)
        if isinstance(operation, ast.Mult) and (isinstance(left, str) or isinstance(right, str)):
            text, repetitions = (left, right) if isinstance(left, str) else (right, left)
            assert isinstance(text, str)
            count = _integer(repetitions)
            if len(text) * max(0, count) > MAX_STRING_CHARS:
                raise CalculationRejected("string size limit exceeded")
            return text * count
        first, second = _number(left), _number(right)
        if isinstance(operation, ast.Pow) and (
            abs(second) > 10_000
            or (
                isinstance(first, int)
                and second > 0
                and first.bit_length() * second > MAX_INTEGER_BITS * 2
            )
        ):
            raise CalculationRejected("power size limit exceeded")
        if isinstance(operation, ast.LShift | ast.RShift) and not 0 <= second <= MAX_INTEGER_BITS:
            raise CalculationRejected("shift size limit exceeded")
        result = _BINARY_OPERATIONS[type(operation)](first, second)
        if not isinstance(result, int | float):
            raise CalculationRejected("a real result is required")
        return _checked(result)

    @staticmethod
    def _call(name: str, values: list[Value]) -> Value:
        if name == "print":
            print(*values, flush=True)
            return None
        if name == "range":
            if not 1 <= len(values) <= 3:
                raise CalculationRejected("range requires one to three integers")
            return range(*[_integer(value) for value in values])
        if name == "len" and len(values) == 1:
            return len(_sequence(values[0]))
        if name == "sum" and 1 <= len(values) <= 2:
            numbers = [_number(value) for value in _sequence(values[0])]
            return sum(numbers, _number(values[1]) if len(values) == 2 else 0)
        if name in {"min", "max"}:
            numbers = (
                [_number(value) for value in _sequence(values[0])]
                if len(values) == 1
                else [_number(value) for value in values]
            )
            return min(numbers) if name == "min" else max(numbers)
        if name == "round" and 1 <= len(values) <= 2:
            number = _number(values[0])
            return round(number, _integer(values[1])) if len(values) == 2 else round(number)
        if len(values) == 1:
            number = _number(values[0])
            if name == "abs":
                return abs(number)
            if name == "int":
                return int(number)
            if name == "float":
                return float(number)
        raise CalculationRejected("unsupported function arguments")


def main() -> int:
    try:
        Calculator().run(Path(sys.argv[1]).read_text(encoding="utf-8"))
    except (
        ArithmeticError,
        IndexError,
        KeyError,
        RecursionError,
        SyntaxError,
        TypeError,
        ValueError,
    ) as error:
        print(f"calculation rejected: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
