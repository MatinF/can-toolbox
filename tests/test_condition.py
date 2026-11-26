"""Signal conditions: the parser, binding to a log's signals and evaluation, checked against decode_frame (Qt-free)."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from can_toolbox.canlog import condition as condition_module
from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.condition import (
    Bound,
    Compare,
    ConditionError,
    Not,
    SignalName,
    bind,
    evaluate,
    parse_condition,
)
from can_toolbox.canlog.database import DbcAssignment, LogDatabase, decode_frame
from can_toolbox.canlog.decode import frame_keys
from can_toolbox.canlog.reader import LogFile
from can_toolbox.canlog.signals import SignalSource
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_RX, FrameTable
from can_toolbox.canlog.view import FrameFilter, LogView

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 257 Brake: 8 ECU
 SG_ Pressure : 0|8@1+ (1,0) [0|255] "bar" ECU
 SG_ Gear : 8|3@1+ (1,0) [0|7] "" ECU
BO_ 512 Mux: 8 ECU
 SG_ Sel M : 0|8@1+ (1,0) [0|255] "" ECU
 SG_ A m0 : 8|8@1+ (1,0) [0|255] "" ECU
 SG_ B m1 : 8|8@1+ (1,0) [0|255] "" ECU
VAL_ 256 Gear 0 "Neutral" 1 "Drive" 2 "Reverse" ;
VAL_ 257 Gear 0 "Off" 1 "On" ;
"""


@pytest.fixture(scope="module")
def database(tmp_path_factory) -> LogDatabase:
    path = tmp_path_factory.mktemp("dbc") / "condition.dbc"
    path.write_text(_DBC, encoding="ascii")
    return LogDatabase.load([DbcAssignment(Path(path))])


def _table(frames) -> FrameTable:
    sizes = [len(data) for _, _, data, _ in frames]
    return FrameTable(
        time_ns=np.arange(len(frames), dtype=np.int64) * 1_000_000,
        arbitration_id=np.array([ident for ident, _, _, _ in frames], np.uint32),
        channel=np.array([channel for _, channel, _, _ in frames], np.uint16),
        dlc=np.array(sizes, np.uint8),
        flags=np.array([flags for _, _, _, flags in frames], np.uint8),
        offsets=np.concatenate(([0], np.cumsum(sizes))).astype(np.int64),
        payload=np.frombuffer(b"".join(data for _, _, data, _ in frames), np.uint8).copy(),
        start_time=0.0,
    )


def _engine(rpm: float, gear: int) -> bytes:
    raw = int(rpm * 4)
    return bytes([raw & 0xFF, raw >> 8, gear, 0, 0, 0, 0, 0])


def _frames():
    rng = random.Random(5)
    frames = []
    for index in range(300):
        channel = rng.choice((1, 1, 2))
        pick = rng.random()
        if pick < 0.4:
            frames.append((0x100, channel, _engine(rng.randrange(1500, 3000), rng.randrange(0, 4)), FLAG_RX))
        elif pick < 0.6:
            frames.append((0x101, channel, bytes([rng.randrange(256), rng.randrange(0, 3) << 0, 0, 0, 0, 0, 0, 0]),
                           FLAG_RX))
        elif pick < 0.8:
            frames.append((0x200, channel, bytes([rng.choice((0, 1, 2)), rng.randrange(256), 0, 0, 0, 0, 0, 0]), FLAG_RX))
        elif pick < 0.9:
            frames.append((0x555, channel, bytes(8), FLAG_RX))  # no DBC message
        else:
            frames.append((0, channel, b"", FLAG_RX | FLAG_ERROR))
    return frames


@pytest.fixture(scope="module")
def source(database) -> SignalSource:
    view = LogView(LogFile(Path("c.blf"), _table(_frames()), "BLF"), database)
    view.apply(FrameFilter())
    return SignalSource(view)


def _decoded(source) -> list[dict[tuple[int, str], object]]:
    """Per frame: ``{(channel, "Message.Signal"): SignalValue}`` for every signal the frame carries (oracle)."""
    frames = source.view.frames
    keys = frame_keys(frames)
    out = []
    for row in range(len(frames)):
        codec = source.view.database.codec(int(keys[row]), int(frames.channel[row])) if keys[row] >= 0 else None
        found = {}
        if codec is not None:
            for value in decode_frame(codec, frames.data(row)):
                found[(int(frames.channel[row]), f"{codec.name}.{value.name}")] = value
        out.append(found)
    return out


def _mask(source, text: str) -> np.ndarray:
    return evaluate(bind(parse_condition(text), source), source)


# -- parsing ------------------------------------------------------------------------


def test_blank_text_is_no_condition():
    assert parse_condition("") is None and parse_condition("  \t ") is None


def test_comparisons_literals_and_names():
    assert parse_condition("Rpm > 3000") == Compare(SignalName("Rpm"), ">", 3000.0, 0)
    assert parse_condition("Engine.Rpm<=-1.5") == Compare(SignalName("Rpm", "Engine"), "<=", -1.5, 0)
    assert parse_condition("CAN2::Engine.Rpm != 0x1F").name == SignalName("Rpm", "Engine", 2)
    assert parse_condition("x == 2e3").value == 2000.0 and parse_condition("x == 0x1F").value == 31.0
    assert parse_condition("x == .5").value == 0.5
    assert parse_condition('Gear == "LOCKED"').value == "LOCKED" and parse_condition("Gear == 'P'").value == "P"
    assert parse_condition(r'Gear == "a\"b"').value == 'a"b'
    assert parse_condition("can12::Rpm > 1").name.channel == 12


def _shape(node):
    """The tree without text positions: nested tuples of (kind, ...) with comparisons as (name, op, value)."""
    if isinstance(node, Compare):
        return (str(node.name), node.op, node.value)
    kind = type(node).__name__
    if isinstance(node, Not):
        return (kind, _shape(node.operand))
    return (kind, *(_shape(operand) for operand in node.operands))


def test_precedence_brackets_and_keyword_case():
    a, b, c = ("a", ">", 1.0), ("b", ">", 1.0), ("c", ">", 1.0)
    assert _shape(parse_condition("a > 1 or b > 1 and c > 1")) == ("Any", a, ("All", b, c))
    assert _shape(parse_condition("a > 1 AND b > 1 Or c > 1")) == ("Any", ("All", a, b), c)
    assert _shape(parse_condition("not a > 1 and b > 1")) == ("All", ("Not", a), b)
    assert _shape(parse_condition("not (a > 1 or b > 1)")) == ("Not", ("Any", a, b))
    assert _shape(parse_condition("not not a > 1")) == ("Not", ("Not", a))
    assert _shape(parse_condition("(a > 1 or b > 1) and c > 1")) == ("All", ("Any", a, b), c)
    assert parse_condition("x > 1 or yy > 2").operands[1].position == 9


@pytest.mark.parametrize("text, position", [
    ("a = 1", 2), ("a >", 3), ('a == "abc', 5), ("(a > 1", 0), ("a > 1 b", 6), ("a > $", 4), ("> 1", 0),
    ("a > 1 and", 9), ("a > 1)", 5), ("a b", 2), ("CAN2:: > 1", 7), ("a > ", 4), ("a !1", 2),
])
def test_syntax_errors_say_where(text, position):
    with pytest.raises(ConditionError) as raised:
        parse_condition(text)
    assert raised.value.position == position, (text, str(raised.value))


def test_the_parser_does_not_use_eval():
    source = Path(condition_module.__file__).read_text(encoding="utf-8")
    assert "eval(" not in source.replace("def evaluate(", "").replace("_evaluate(", "").replace("evaluate(", "")
    assert "exec(" not in source and "ast." not in source


# -- binding ------------------------------------------------------------------------


def test_bind_resolves_names_against_the_catalog(source):
    bound = bind(parse_condition("Gear == 1"), source)
    assert isinstance(bound, Bound)
    # Gear is in Engine and Brake, on both channels: four refs.
    assert {(ref.channel, ref.message) for ref in bound.refs} == {
        (1, "Engine"), (2, "Engine"), (1, "Brake"), (2, "Brake")}
    only = bind(parse_condition("CAN2::Brake.Gear == 1"), source)
    assert [(ref.channel, ref.message) for ref in only.refs] == [(2, "Brake")]


@pytest.mark.parametrize("text, position", [
    ("Nope > 1", 0), ("Rpm > 1 or Engine.Nope > 1", 11), ("CAN3::Rpm > 1", 0), ("Brake.Rpm > 1", 0),
    ('Rpm == "Fast"', 0), ('Gear > "Drive"', 0), ('Gear == "Banana"', 0), ("Rpm > 1 and Gear < 'x'", 12),
])
def test_bind_errors_point_at_the_comparison(source, text, position):
    with pytest.raises(ConditionError) as raised:
        bind(parse_condition(text), source)
    assert raised.value.position == position, (text, str(raised.value))


def test_a_label_known_to_one_message_only_is_enough(source):
    bound = bind(parse_condition('Gear == "Reverse"'), source)  # Brake's table has no Reverse
    by_message = {ref.message: codes for ref, codes in zip(bound.refs, bound.raw_codes, strict=True)}
    assert by_message["Engine"] == frozenset({2}) and by_message["Brake"] == frozenset()


# -- evaluation ---------------------------------------------------------------------


def test_a_number_compares_the_physical_value_frame_by_frame(source):
    expected = np.array([("Engine.Rpm" in {name for _, name in found}) and
                         next(v.physical for (_, name), v in found.items() if name == "Engine.Rpm") > 2100
                         for found in _decoded(source)])
    mask = _mask(source, "Rpm > 2100")
    assert mask.dtype == np.bool_ and len(mask) == len(source.view.frames)
    assert mask.tolist() == expected.tolist() and expected.any() and not expected.all()


@pytest.mark.parametrize("op, test", [
    ("==", lambda x: x == 2000), ("!=", lambda x: x != 2000), ("<", lambda x: x < 2000), ("<=", lambda x: x <= 2000),
    (">", lambda x: x > 2000), (">=", lambda x: x >= 2000),
])
def test_every_operator(source, op, test):
    expected = [any(name == "Engine.Rpm" and test(v.physical) for (_, name), v in found.items())
                for found in _decoded(source)]
    assert _mask(source, f"Engine.Rpm {op} 2000").tolist() == expected


def test_a_value_table_name_matches_its_raw_value(source):
    expected = [any(name == "Engine.Gear" and v.label == "Neutral" for (_, name), v in found.items())
                for found in _decoded(source)]
    assert _mask(source, 'Engine.Gear == "Neutral"').tolist() == expected and any(expected)
    not_neutral = [any(name == "Engine.Gear" and v.label != "Neutral" for (_, name), v in found.items())
                   for found in _decoded(source)]
    # != is TRUE only for frames that carry the signal.
    assert _mask(source, 'Engine.Gear != "Neutral"').tolist() == not_neutral


def test_not_or_and_and_follow_three_valued_logic(source):
    decoded = _decoded(source)
    rpm_high = _mask(source, "Rpm > 2100")
    rpm_known = np.array([any(name == "Engine.Rpm" for _, name in found) for found in decoded])
    # not: UNKNOWN stays UNKNOWN, so a Brake frame passes neither "Rpm > 2100" nor its negation.
    assert _mask(source, "not Rpm > 2100").tolist() == (rpm_known & ~rpm_high).tolist()
    # or across two messages: either one.
    pressure = _mask(source, "Pressure > 100")
    assert _mask(source, "Rpm > 2100 or Pressure > 100").tolist() == (rpm_high | pressure).tolist()
    assert pressure.any() and rpm_high.any()
    # and across two messages never matches (no frame carries both).
    assert not _mask(source, "Rpm > 0 and Pressure >= 0").any()
    # TRUE and UNKNOWN is UNKNOWN, so its negation hides the frame too ...
    assert not _mask(source, "not (Rpm > 0 and Pressure >= 0)").any()
    # ... while FALSE and UNKNOWN is FALSE: Engine frames pass the negation of a comparison that fails.
    assert _mask(source, "not (Rpm > 99999 and Pressure >= 0)").tolist() == rpm_known.tolist()


def test_frames_without_the_signal_are_hidden(source):
    mask = _mask(source, "Rpm >= 0")
    frames = source.view.frames
    keys = frame_keys(frames)
    assert not mask[keys < 0].any() and not mask[frames.arbitration_id == 0x555].any()
    assert mask[frames.arbitration_id == 0x100].all()


def test_only_frames_that_select_a_multiplexed_signal_carry_it(source):
    frames = source.view.frames
    mux = frames.arbitration_id == 0x200
    selector = np.array([frames.data(row)[0] if mux[row] else 255 for row in range(len(frames))])
    assert _mask(source, "A >= 0").tolist() == (mux & (selector == 0)).tolist()
    assert _mask(source, "B >= 0").tolist() == (mux & (selector == 1)).tolist()


def test_a_channel_prefix_limits_the_condition(source):
    frames = source.view.frames
    everywhere = _mask(source, "Engine.Rpm >= 0")
    on_two = _mask(source, "CAN2::Engine.Rpm >= 0")
    assert on_two.tolist() == (everywhere & (frames.channel == 2)).tolist() and on_two.any()
    assert not _mask(source, "CAN1::Engine.Rpm >= 0")[frames.channel == 2].any()


def test_the_mask_combines_with_the_other_filters(source):
    view = source.view
    mask = _mask(source, "Rpm > 2100")
    view.apply(FrameFilter(frames=mask, channels=frozenset({2}), direction="rx", condition="Rpm > 2100"))
    shown = view.rows
    assert len(shown) and mask[shown].all() and (view.frames.channel[shown] == 2).all()
    view.apply(FrameFilter())
    assert len(view.rows) == len(view.frames)
    # Only the text counts when filters are compared; the mask follows it.
    assert FrameFilter(condition="a", frames=mask) == FrameFilter(condition="a", frames=None)
    assert FrameFilter(condition="a") != FrameFilter(condition="b")


def test_cancel_stops_the_evaluation(source):
    with pytest.raises(ReadCancelled):
        evaluate(bind(parse_condition("Rpm > 1"), source), source, cancel=lambda: True)


def test_evaluate_refuses_a_condition_that_was_not_bound(source):
    with pytest.raises(ValueError, match="bind"):
        evaluate(parse_condition("Rpm > 1"), source)
