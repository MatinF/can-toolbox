"""Trace filter on signal values, e.g. ``EngSpeed > 3000 and not GearLock == "LOCKED"`` (Qt-free, no eval).

Grammar (keywords case-insensitive)::

    condition  := or_expr
    or_expr    := and_expr ("or" and_expr)*
    and_expr   := not_expr ("and" not_expr)*
    not_expr   := "not" not_expr | "(" or_expr ")" | compare
    compare    := name op literal
    name       := ["CAN" digits "::"] identifier ["." identifier]     # [channel::][Message.]Signal
    op         := "==" | "!=" | "<" | "<=" | ">" | ">="
    literal    := number | string                                    # 3000, -1.5, 2e3, 0x1F, "LOCKED", 'P'

A frame passes when the condition is TRUE for it. A comparison is UNKNOWN for a frame whose message
does not carry the signal; ``not``, ``and`` and ``or`` follow three-valued (Kleene) logic, so a frame
carrying none of the condition's signals never passes, and ``and`` across two messages never matches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np


class ConditionError(ValueError):
    """A condition that cannot be used; ``position`` is the character offset of the problem, -1 when none."""

    def __init__(self, message: str, position: int = -1) -> None:
        super().__init__(message)
        self.position = position


@dataclass(frozen=True)
class SignalName:
    signal: str
    message: str | None = None
    channel: int | None = None

    def __str__(self) -> str:
        text = self.signal if self.message is None else f"{self.message}.{self.signal}"
        return text if self.channel is None else f"CAN{self.channel}::{text}"


@dataclass(frozen=True)
class Compare:
    name: SignalName
    op: str
    value: float | str
    position: int  # where the comparison starts in the text


@dataclass(frozen=True)
class Not:
    operand: Condition


@dataclass(frozen=True)
class All:
    operands: tuple[Condition, ...]


@dataclass(frozen=True)
class Any:
    operands: tuple[Condition, ...]


@dataclass(frozen=True)
class Bound:
    """A comparison tied to the signals of a log: every (channel, message, signal) the name matches."""

    compare: Compare
    refs: tuple  # SignalRef, ...
    # For a string literal: per ref, the raw values whose value-table name equals it.
    raw_codes: tuple[frozenset[int], ...] | None = None


Condition = Compare | Not | All | Any | Bound

_OPERATORS = ("==", "!=", "<=", ">=", "<", ">")
_NUMBER = re.compile(r"[+-]?(?:0[xX][0-9A-Fa-f]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CHANNEL = re.compile(r"CAN(\d+)\Z", re.IGNORECASE)
_KEYWORDS = ("and", "or", "not")


@dataclass(frozen=True)
class _Token:
    kind: str       # "ident", "keyword", "number", "string", "op", "(", ")", ".", "::", "end"
    text: str
    position: int
    value: float | str | None = None


def _tokens(text: str) -> list[_Token]:
    found: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in "'\"":
            end, value = _string(text, index)
            found.append(_Token("string", text[index:end], index, value))
            index = end
            continue
        number = _NUMBER.match(text, index) if char in "+-.0123456789" else None
        if number:
            raw = number.group()
            value = float(int(raw, 16)) if "x" in raw.lower() else float(raw)
            found.append(_Token("number", raw, index, value))
            index = number.end()
            continue
        name = _IDENTIFIER.match(text, index)
        if name:
            word = name.group()
            kind = "keyword" if word.lower() in _KEYWORDS else "ident"
            found.append(_Token(kind, word, index, word.lower() if kind == "keyword" else None))
            index = name.end()
            continue
        if text.startswith("::", index):
            found.append(_Token("::", "::", index))
            index += 2
            continue
        operator = next((op for op in _OPERATORS if text.startswith(op, index)), None)
        if operator:
            found.append(_Token("op", operator, index))
            index += len(operator)
            continue
        if char in "().":
            found.append(_Token(char, char, index))
            index += 1
            continue
        if char == "=":
            raise ConditionError('Use "==" to compare', index)
        raise ConditionError(f"Unexpected character {char!r}", index)
    found.append(_Token("end", "", len(text)))
    return found


def _string(text: str, start: int) -> tuple[int, str]:
    """The string literal opening at ``start``: ``(index after the closing quote, its value)``."""
    quote = text[start]
    out: list[str] = []
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(text[index + 1])
            index += 2
            continue
        if char == quote:
            return index + 1, "".join(out)
        out.append(char)
        index += 1
    raise ConditionError("Unclosed string", start)


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens = _tokens(text)
        self.index = 0

    @property
    def current(self) -> _Token:
        return self.tokens[self.index]

    def take(self) -> _Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def parse(self) -> Condition:
        condition = self.or_expr()
        if self.current.kind != "end":
            raise ConditionError(f"Unexpected {self.current.text!r}", self.current.position)
        return condition

    def _keyword(self, word: str) -> bool:
        return self.current.kind == "keyword" and self.current.value == word

    def or_expr(self) -> Condition:
        operands = [self.and_expr()]
        while self._keyword("or"):
            self.take()
            operands.append(self.and_expr())
        return operands[0] if len(operands) == 1 else Any(tuple(operands))

    def and_expr(self) -> Condition:
        operands = [self.not_expr()]
        while self._keyword("and"):
            self.take()
            operands.append(self.not_expr())
        return operands[0] if len(operands) == 1 else All(tuple(operands))

    def not_expr(self) -> Condition:
        if self._keyword("not"):
            self.take()
            return Not(self.not_expr())
        if self.current.kind == "(":
            opening = self.take()
            inner = self.or_expr()
            if self.current.kind != ")":
                raise ConditionError("Missing ')'", opening.position)
            self.take()
            return inner
        return self.compare()

    def compare(self) -> Compare:
        start = self.current
        channel = None
        if start.kind == "ident" and _CHANNEL.match(start.text) and self.tokens[self.index + 1].kind == "::":
            channel = int(_CHANNEL.match(start.text).group(1))
            self.take()
            self.take()
        first = self._identifier()
        message = None
        signal = first
        if self.current.kind == ".":
            self.take()
            message, signal = first, self._identifier()
        if self.current.kind != "op":
            raise ConditionError("Expected a comparison: ==, !=, <, <=, > or >=", self.current.position)
        op = self.take().text
        literal = self.current
        if literal.kind not in ("number", "string"):
            raise ConditionError("Expected a number or a quoted text", literal.position)
        self.take()
        return Compare(SignalName(signal, message, channel), op, literal.value, start.position)

    def _identifier(self) -> str:
        token = self.current
        if token.kind != "ident":
            raise ConditionError("Expected a signal name", token.position)
        self.take()
        return token.text


def parse_condition(text: str) -> Condition | None:
    """The condition ``text`` describes; None for blank text. ConditionError with the position of a syntax
    error ("=" suggests "=="; an unknown character, an unclosed string or bracket, a missing operand)."""
    if not text.strip():
        return None
    return _Parser(text).parse()


def bind(condition: Condition, source) -> Condition:
    """The same tree with every Compare replaced by a Bound, resolved against ``source`` (a SignalSource):
    its catalog for the names and the DBC value tables for string literals. Decodes nothing.

    ConditionError (at the comparison's position) for a name no message carries, a string compared with
    <, <=, > or >=, or a string that no matching signal's value table holds.
    """
    catalog = source.catalog()
    return _bind(condition, source, catalog)


def _bind(node: Condition, source, catalog) -> Condition:
    if isinstance(node, Not):
        return Not(_bind(node.operand, source, catalog))
    if isinstance(node, All):
        return All(tuple(_bind(operand, source, catalog) for operand in node.operands))
    if isinstance(node, Any):
        return Any(tuple(_bind(operand, source, catalog) for operand in node.operands))
    if isinstance(node, Bound):
        return node
    return _bind_compare(node, source, catalog)


def _bind_compare(compare: Compare, source, catalog) -> Bound:
    from can_toolbox.canlog.refs import SignalRef

    name = compare.name
    refs = tuple(
        SignalRef(entry.channel, entry.key, entry.message, name.signal)
        for entry in catalog
        if (name.channel is None or entry.channel == name.channel)
        and (name.message is None or entry.message == name.message)
        and name.signal in entry.signals
    )
    if not refs:
        raise ConditionError(f"No signal {name} in this log", compare.position)
    if isinstance(compare.value, str):
        if compare.op not in ("==", "!="):
            raise ConditionError("A text can only be compared with == or !=", compare.position)
        codes = tuple(_labelled(source, ref, compare.value) for ref in refs)
        if not any(codes):
            raise ConditionError(f"No value named {compare.value!r} for {name}", compare.position)
        return Bound(compare, refs, codes)
    return Bound(compare, refs)


def _labelled(source, ref, text: str) -> frozenset[int]:
    """The raw values the value table of ``ref`` names ``text``."""
    codec = source.view.database.codec(ref.key, ref.channel)
    if codec is None:
        return frozenset()
    choices = codec.message.get_signal_by_name(ref.signal).conversion.choices or {}
    return frozenset(int(raw) for raw, label in choices.items() if str(label) == text)


def evaluate(condition: Condition, source, cancel=None) -> np.ndarray:
    """Boolean mask over ``source.view.frames``: True where a bound condition is TRUE. Decodes the
    messages it needs through ``source`` (cached there) and polls ``cancel`` per comparison."""
    true, _false = _evaluate(condition, source, cancel, len(source.view.frames))
    return true


def _evaluate(node: Condition, source, cancel, count: int) -> tuple[np.ndarray, np.ndarray]:
    """``(TRUE mask, FALSE mask)``; a frame in neither is UNKNOWN."""
    if isinstance(node, Bound):
        return _evaluate_bound(node, source, cancel, count)
    if isinstance(node, Compare):
        raise ValueError("evaluate needs a condition made by bind()")
    if isinstance(node, Not):
        true, false = _evaluate(node.operand, source, cancel, count)
        return false, true
    parts = [_evaluate(operand, source, cancel, count) for operand in node.operands]
    trues = np.logical_and.reduce([part[0] for part in parts]) if isinstance(node, All) \
        else np.logical_or.reduce([part[0] for part in parts])
    falses = np.logical_or.reduce([part[1] for part in parts]) if isinstance(node, All) \
        else np.logical_and.reduce([part[1] for part in parts])
    return trues, falses


_COMPARISONS = {
    "==": np.equal, "!=": np.not_equal, "<": np.less, "<=": np.less_equal, ">": np.greater, ">=": np.greater_equal,
}


def _evaluate_bound(bound: Bound, source, cancel, count: int) -> tuple[np.ndarray, np.ndarray]:
    from can_toolbox.canlog.blf import ReadCancelled

    if cancel is not None and cancel():
        raise ReadCancelled("Filtering cancelled")
    true = np.zeros(count, np.bool_)
    false = np.zeros(count, np.bool_)
    compare = bound.compare
    for number, ref in enumerate(bound.refs):
        rows, values = source.frame_values(ref)
        if bound.raw_codes is not None:
            codec = source.view.database.codec(ref.key, ref.channel)
            signal = codec.message.get_signal_by_name(ref.signal)
            scale = float(signal.scale) or 1.0
            raw = np.rint((values - float(signal.offset)) / scale).astype(np.int64)
            named = np.isin(raw, np.fromiter(bound.raw_codes[number], np.int64, len(bound.raw_codes[number])))
            hit = named if compare.op == "==" else ~named
        else:
            hit = _COMPARISONS[compare.op](values, compare.value)
        true[rows] = hit
        false[rows] = ~hit
    return true, false
