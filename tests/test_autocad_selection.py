"""Headless tests for the shared AutoCAD selection helpers.

Every test uses a fake document/COM object; AutoCAD does not need to run.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from civiltools.dxf import autocad_selection


class _BusyComError(Exception):
    def __init__(self) -> None:
        super().__init__(-2147418111, "Call was rejected by callee.")
        self.hresult = -2147418111


class _LispDoc:
    """Fake drawing that answers SendCommand LISP by writing marker files."""

    def __init__(
        self,
        result: str = "OK|12.5|34.0",
        *,
        answer: bool = True,
        fail_sends: int = 0,
    ) -> None:
        self.result = result
        self.answer = answer
        self.fail_sends = fail_sends
        self.commands: list[str] = []
        self.activated = 0

    def Activate(self) -> None:  # noqa: N802 - matches AutoCAD COM API
        self.activated += 1

    def SendCommand(self, command: str) -> None:  # noqa: N802 - AutoCAD API
        self.commands.append(command)
        if self.fail_sends > 0:
            self.fail_sends -= 1
            raise _BusyComError()
        if not self.answer:
            return
        paths = re.findall(r'"([^"]+\.(?:txt|done))"', command)
        target = next((p for p in paths if p.endswith(".txt")), None)
        marker = next((p for p in paths if p.endswith(".done")), None)
        if target and marker:
            Path(target).write_text(self.result, encoding="utf-8")
            Path(marker).write_text("", encoding="utf-8")


class _NoLispDoc:
    def Activate(self) -> None:  # noqa: N802 - matches AutoCAD COM API
        pass


class _Entity:
    def __init__(self, object_id: int, name: str, layer: str = "0") -> None:
        self.ObjectID = object_id
        self.ObjectName = name
        self.Layer = layer


class _Utility:
    def __init__(self, outcomes: list[object] | None = None) -> None:
        self.prompts: list[str] = []
        self.calls = 0
        self.outcomes = list(outcomes or [])

    def Prompt(self, prompt: str) -> None:  # noqa: N802 - AutoCAD COM API
        self.prompts.append(prompt)

    def GetPoint(self):  # noqa: N802 - AutoCAD COM API
        self.calls += 1
        if not self.outcomes:
            return None
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _SelectionSet:
    def __init__(self, name: str, doc: _SelectionDoc) -> None:
        self.Name = name
        self._doc = doc
        self.objects: list[_Entity] = []
        self.deleted = False
        self.select_args: tuple | None = None

    @property
    def Count(self) -> int:  # noqa: N802 - AutoCAD COM API
        return len(self.objects)

    def Item(self, index: int):  # noqa: N802 - AutoCAD COM API
        return self.objects[index]

    def SelectOnScreen(self) -> None:  # noqa: N802 - AutoCAD COM API
        if self._doc.fail_screen:
            raise RuntimeError("SelectOnScreen failed")
        self.objects = list(self._doc.on_screen_objects)

    def Select(self, mode, p1, p2, types, values) -> None:  # noqa: N802 - AutoCAD API
        self.select_args = (mode, types, values)
        if self._doc.fail_select:
            raise RuntimeError("Select failed")
        self.objects = list(self._doc.filter_objects)

    def Delete(self) -> None:  # noqa: N802 - AutoCAD COM API
        self.deleted = True
        self._doc.selection_sets.deleted.append(self.Name)
        if self in self._doc.selection_sets.items:
            self._doc.selection_sets.items.remove(self)


class _SelectionSets:
    def __init__(self, doc: _SelectionDoc) -> None:
        self._doc = doc
        self.items: list[_SelectionSet] = []
        self.added: list[_SelectionSet] = []
        self.deleted: list[str] = []

    @property
    def Count(self) -> int:  # noqa: N802 - AutoCAD COM API
        return len(self.items)

    def Item(self, index: int):  # noqa: N802 - AutoCAD COM API
        return self.items[index]

    def Add(self, name: str):  # noqa: N802 - AutoCAD COM API
        if self._doc.fail_add:
            raise RuntimeError("cannot add selection set")
        new_set = _SelectionSet(name, self._doc)
        self.items.append(new_set)
        self.added.append(new_set)
        return new_set


class _PickfirstSet:
    def __init__(self, objects: list[object]) -> None:
        self.objects = list(objects)

    @property
    def Count(self) -> int:  # noqa: N802 - AutoCAD COM API
        return len(self.objects)

    def Item(self, index: int):  # noqa: N802 - AutoCAD COM API
        return self.objects[index]


class _SelectionDoc:
    def __init__(
        self,
        *,
        on_screen: list[_Entity] | None = None,
        filter_objects: list[_Entity] | None = None,
        pickfirst: list[object] | None = None,
        fail_add: bool = False,
        fail_screen: bool = False,
        fail_select: bool = False,
    ) -> None:
        self.on_screen_objects = list(on_screen or [])
        self.filter_objects = list(filter_objects or [])
        self.fail_add = fail_add
        self.fail_screen = fail_screen
        self.fail_select = fail_select
        self.activated = 0
        self.Utility = _Utility()
        self.selection_sets = _SelectionSets(self)
        self.SelectionSets = self.selection_sets
        self._pickfirst = list(pickfirst or [])
        self.PickfirstSelectionSet = _PickfirstSet(self._pickfirst)

    def Activate(self) -> None:  # noqa: N802 - AutoCAD COM API
        self.activated += 1


# ── LISP-based selection ────────────────────────────────────────────────
def test_lisp_string_escapes_quotes_backslashes_and_newlines():
    assert autocad_selection.lisp_string('a"b\\c\nd') == '"a\\"b\\\\c\\nd"'


def test_pick_point_lisp_returns_the_point_and_cleans_temp_files():
    doc = _LispDoc("OK|12.5|34.0")
    focus_calls: list[str] = []
    point = autocad_selection.pick_point_lisp(
        doc,
        prompt="Pick here: ",
        timeout=1.0,
        poll=0.01,
        focus=lambda: focus_calls.append("focus"),
        wait_ready=lambda: True,
    )
    assert point == (12.5, 34.0)
    assert len(doc.commands) == 1
    assert "getpoint" in doc.commands[0]
    assert "Pick here:" in doc.commands[0]
    assert focus_calls == ["focus"]
    paths = re.findall(r'"([^"]+\.(?:txt|done))"', doc.commands[0])
    assert paths and all(not Path(p).exists() for p in paths)


def test_pick_point_lisp_returns_none_on_cancel_and_timeout():
    cancel = autocad_selection.pick_point_lisp(
        _LispDoc("CANCELLED"), timeout=1.0, poll=0.01
    )
    assert cancel is None
    timeout = autocad_selection.pick_point_lisp(
        _LispDoc(answer=False), timeout=0.05, poll=0.01
    )
    assert timeout is None


def test_pick_point_lisp_returns_none_without_send_command():
    assert autocad_selection.pick_point_lisp(_NoLispDoc(), timeout=0.05, poll=0.01) is None


def test_pick_point_lisp_retries_a_rejected_send_command():
    doc = _LispDoc("OK|1|2", fail_sends=1)
    waits: list[tuple[int, float]] = []

    def wait_ready(tries: int = 120, delay: float = 0.25) -> bool:
        waits.append((tries, delay))
        return True

    assert autocad_selection.pick_point_lisp(
        doc, timeout=1.0, poll=0.01, wait_ready=wait_ready
    ) == (1.0, 2.0)
    assert len(doc.commands) == 2
    assert waits == [(120, 0.25), (4, 0.1)]


def test_pick_point_lisp_returns_none_when_not_ready():
    called: list[str] = []
    doc = _LispDoc("OK|1|2")
    doc.SendCommand = lambda command: called.append(command)
    assert autocad_selection.pick_point_lisp(
        doc, timeout=0.05, poll=0.01, wait_ready=lambda: False
    ) is None
    assert called == []


def test_select_blocks_lisp_returns_uppercase_handles():
    doc = _LispDoc("A1\na2\n\nA3\n")
    result = autocad_selection.select_blocks_lisp(doc, timeout=1.0, poll=0.01)
    assert result == {"A1", "A2", "A3"}
    assert len(doc.commands) == 1
    command = doc.commands[0]
    assert "Select the rebar blocks" in command
    assert "(prompt " in command
    assert "(ssget '((0 . \"INSERT\")))" in command


def test_select_blocks_lisp_empty_file_means_enter_use_all():
    doc = _LispDoc("")
    assert autocad_selection.select_blocks_lisp(doc, timeout=1.0, poll=0.01) == set()


def test_select_blocks_lisp_without_send_command_returns_empty_set():
    assert autocad_selection.select_blocks_lisp(_NoLispDoc()) == set()


def test_select_blocks_lisp_returns_none_when_lisp_does_not_answer():
    doc = _LispDoc(answer=False)
    assert autocad_selection.select_blocks_lisp(doc, timeout=0.05, poll=0.01) is None


def test_select_blocks_lisp_returns_none_when_not_ready():
    doc = _LispDoc("A1")
    assert autocad_selection.select_blocks_lisp(
        doc, timeout=0.05, poll=0.01, wait_ready=lambda: False
    ) is None


# ── COM point pick and focus ────────────────────────────────────────────
def test_pick_point_com_returns_point_and_prompts():
    doc = _SelectionDoc()
    doc.Utility = _Utility([(10.0, 30.0, 0.0)])
    result = autocad_selection.pick_point_com(
        doc, "\nPick point: ", activate=True, focus=lambda: None
    )
    assert result == (10.0, 30.0)
    assert doc.activated == 1
    assert doc.Utility.prompts == ["\nPick point: "]


def test_pick_point_com_returns_none_on_cancel_or_bad_point():
    doc = _SelectionDoc()
    doc.Utility = _Utility([RuntimeError("Enter")])
    assert autocad_selection.pick_point_com(doc, "Pick") is None

    doc.Utility = _Utility([None])
    assert autocad_selection.pick_point_com(doc, "Pick") is None

    doc.Utility = _Utility([("x", "y")])
    assert autocad_selection.pick_point_com(doc, "Pick") is None


def test_pick_point_com_retries_a_busy_autocad():
    doc = _SelectionDoc()
    doc.Utility = _Utility([_BusyComError(), (4.0, 5.0, 0.0)])
    sleeps: list[float] = []
    result = autocad_selection.pick_point_com(
        doc, "Pick", attempts=2, retry_delay=0.01, sleep=sleeps.append
    )
    assert result == (4.0, 5.0)
    assert doc.Utility.calls == 2
    assert sleeps == [0.01]


def test_pick_point_com_does_not_retry_a_real_cancel():
    doc = _SelectionDoc()
    doc.Utility = _Utility([RuntimeError("Esc")])
    sleeps: list[float] = []
    assert autocad_selection.pick_point_com(
        doc, "Pick", attempts=2, sleep=sleeps.append
    ) is None
    assert doc.Utility.calls == 1
    assert sleeps == []


def test_pick_point_com_waits_for_document():
    doc = _SelectionDoc()
    doc.Utility = _Utility([(1.0, 2.0, 0.0)])
    assert autocad_selection.pick_point_com(
        doc, "Pick", wait_ready=lambda: False
    ) is None
    assert doc.Utility.calls == 0


def test_is_transient_com_error_recognizes_busy_and_attribute_error():
    assert autocad_selection.is_transient_com_error(_BusyComError())
    assert autocad_selection.is_transient_com_error(AttributeError("<unknown>"))
    assert not autocad_selection.is_transient_com_error(RuntimeError("cancel"))


def test_focus_autocad_activates_document_and_brings_window_forward(monkeypatch):
    foreground: list[object] = []
    monkeypatch.setattr(autocad_selection, "win32_foreground", foreground.append)

    class _Acad:
        HWND = 1234

    doc = _SelectionDoc()
    autocad_selection.focus_autocad(doc, _Acad())
    assert doc.activated == 1
    assert foreground == [1234]


# ── COM selection sets / filters ────────────────────────────────────────
def test_select_on_screen_returns_objects_and_deletes_the_selection_set():
    block = _Entity(1, "AcDbBlockReference")
    line = _Entity(2, "AcDbLine")
    doc = _SelectionDoc(on_screen=[block, line])

    result = autocad_selection.select_on_screen(doc, name="_Sel")

    assert result == [block, line]
    assert doc.selection_sets.items == []
    assert len(doc.selection_sets.added) == 1
    assert doc.selection_sets.added[0].deleted is True
    assert doc.selection_sets.deleted == ["_Sel"]


def test_select_on_screen_replaces_an_old_set_and_cleans_up_on_error():
    doc = _SelectionDoc(fail_screen=True)
    old = _SelectionSet("_Sel", doc)
    doc.selection_sets.items.append(old)

    with pytest.raises(RuntimeError, match="SelectOnScreen failed"):
        autocad_selection.select_on_screen(doc, name="_Sel")

    assert old.deleted is True
    assert doc.selection_sets.items == []
    assert doc.selection_sets.added[0] is not old
    assert doc.selection_sets.added[0].deleted is True


def test_prompt_selection_set_passes_the_prompt_and_focus():
    doc = _SelectionDoc(on_screen=[_Entity(1, "AcDbBlockReference")])
    focused: list[str] = []
    sset = autocad_selection.prompt_selection_set(
        doc, name="_X", prompt="\nChoose: ", focus=lambda: focused.append("ok")
    )
    try:
        assert sset.Count == 1
        assert doc.Utility.prompts == ["\nChoose: "]
        assert focused == ["ok"]
    finally:
        autocad_selection.delete_selection_set(sset)


def test_select_on_screen_supports_a_filter():
    block = _Entity(1, "AcDbBlockReference")
    line = _Entity(2, "AcDbLine")
    doc = _SelectionDoc(on_screen=[block, line])
    result = autocad_selection.select_on_screen(
        doc, filter_fn=lambda obj: obj.ObjectName == "AcDbBlockReference"
    )
    assert result == [block]


def test_select_blocks_on_screen_returns_block_object_ids():
    block = _Entity(11, "AcDbBlockReference")
    line = _Entity(12, "AcDbLine")
    doc = _SelectionDoc(on_screen=[block, line])
    assert autocad_selection.select_blocks_on_screen(doc) == [11]


def test_select_blocks_by_name_filters_inserts(monkeypatch):
    block = _Entity(7, "AcDbBlockReference")
    doc = _SelectionDoc(filter_objects=[block])
    monkeypatch.setattr(autocad_selection, "int_array", lambda values: ("types", values))
    monkeypatch.setattr(
        autocad_selection, "variant_array", lambda values: ("values", values)
    )

    assert autocad_selection.select_blocks_by_name(doc, "TITLE") == [7]

    sset = doc.selection_sets.added[0]
    assert sset.deleted is True
    assert sset.select_args == (5, ("types", [2, 0]), ("values", ["TITLE", "INSERT"]))
    assert sset.Name == "_CivilToolsPlot"


def test_select_by_filter_uses_shared_cleanup_even_when_select_fails():
    doc = _SelectionDoc(fail_select=True)
    with pytest.raises(RuntimeError, match="Select failed"):
        autocad_selection.select_by_filter(
            doc, [0], ["INSERT"], name="_F",
            int_array_builder=lambda v: v,
            variant_array_builder=lambda v: v,
        )
    assert doc.selection_sets.added[0].deleted is True


def test_read_pickfirst_collects_block_ids_and_curve_layers():
    doc = _SelectionDoc(
        pickfirst=[
            _Entity(1, "AcDbBlockReference"),
            _Entity(2, "AcDbLine", "REBAR"),
            _Entity(3, "AcDbPolyline", "REBAR2"),
            _Entity(4, "AcDbText", "TEXT"),
        ]
    )
    ids, layers = autocad_selection.read_pickfirst(doc)
    assert ids == {1}
    assert layers == {"REBAR", "REBAR2"}


def test_read_pickfirst_uses_dispatch_and_skips_bad_items():
    class _Broken:
        ObjectName = "AcDbBlockReference"

        @property
        def ObjectID(self):  # noqa: N802 - AutoCAD COM API
            raise RuntimeError("bad entity")

    class _Dynamic:
        def __init__(self, obj):
            self.obj = obj

        def __getattr__(self, name):
            return getattr(self.obj, name)

    doc = _SelectionDoc(pickfirst=[_Dynamic(_Entity(5, "AcDbBlockReference")), _Broken()])
    dispatched: list[object] = []

    def dispatch(obj):
        dispatched.append(obj)
        return obj

    ids, layers = autocad_selection.read_pickfirst(doc, dispatch=dispatch)
    assert ids == {5}
    assert layers == set()
    assert len(dispatched) == 2


def test_read_pickfirst_returns_empty_when_com_is_unavailable():
    class _Doc:
        @property
        def PickfirstSelectionSet(self):  # noqa: N802 - AutoCAD API
            raise RuntimeError("no pickfirst")

    assert autocad_selection.read_pickfirst(_Doc()) == (set(), set())


# ── extractor wrappers delegate to the shared helpers ───────────────────
def test_sheet_extractor_pick_point_uses_shared_com_picker(monkeypatch):
    from civiltools.building.longitudinal_rebar_sheet_listofer import (
        LongitudinalRebarExtractor,
    )

    doc = _SelectionDoc()
    doc.Utility = _Utility([(8.0, 9.0, 0.0)])
    extractor = LongitudinalRebarExtractor.__new__(LongitudinalRebarExtractor)
    extractor.doc = doc
    extractor.acad = None
    monkeypatch.setattr(extractor, "wait_for_document", lambda *a, **k: True)

    assert extractor.pick_point() == (8.0, 9.0)
    assert doc.Utility.prompts == ["\nSpecify insertion point of the listofer: "]


def test_v2_extractor_read_pickfirst_uses_shared_helper():
    from civiltools.building.longitudinal_rebar_v2 import (
        LongitudinalRebarExtractor,
    )

    doc = _SelectionDoc(
        pickfirst=[_Entity(3, "AcDbBlockReference"), _Entity(4, "AcDbLine", "AXIS")]
    )
    extractor = LongitudinalRebarExtractor.__new__(LongitudinalRebarExtractor)
    extractor.doc = doc

    assert extractor.read_pickfirst() == ({3}, {"AXIS"})


def test_from_dwg_extractor_select_blocks_returns_ids_and_deletes_set(monkeypatch):
    from civiltools.building.longitudinal_rebar_from_dwg import (
        LongitudinalRebarFromDwg,
    )

    doc = _SelectionDoc(
        on_screen=[_Entity(21, "AcDbBlockReference"), _Entity(22, "AcDbText")]
    )
    extractor = LongitudinalRebarFromDwg.__new__(LongitudinalRebarFromDwg)
    extractor.doc = doc
    extractor.acad = None
    monkeypatch.setattr(extractor, "wait_for_document", lambda *a, **k: True)

    assert extractor.select_blocks_on_screen() == {21, 22}
    assert doc.selection_sets.added[0].deleted is True
    assert doc.selection_sets.items == []


def test_from_dwg_extractor_select_blocks_returns_none_on_cancel(monkeypatch):
    from civiltools.building.longitudinal_rebar_from_dwg import (
        LongitudinalRebarFromDwg,
    )

    doc = _SelectionDoc()
    doc.fail_screen = True
    extractor = LongitudinalRebarFromDwg.__new__(LongitudinalRebarFromDwg)
    extractor.doc = doc
    extractor.acad = None
    monkeypatch.setattr(extractor, "wait_for_document", lambda *a, **k: True)

    assert extractor.select_blocks_on_screen() is None


# ── bringing AutoCAD to the foreground before a selection ───────────────
def _record_focuses(monkeypatch):
    calls: list[tuple[object, object]] = []

    def fake_focus(doc=None, acad=None):
        calls.append((doc, acad))

    monkeypatch.setattr(autocad_selection, "focus_autocad", fake_focus)
    return calls


def test_focus_autocad_reads_the_window_handle_from_doc_application(monkeypatch):
    foreground: list[object] = []
    monkeypatch.setattr(autocad_selection, "win32_foreground", foreground.append)

    class _App:
        HWND = 4321

    doc = _SelectionDoc()
    doc.Application = _App()
    autocad_selection.focus_autocad(doc)
    assert doc.activated == 1
    assert foreground == [4321]


def test_focus_autocad_survives_a_failing_application_lookup(monkeypatch):
    foreground: list[object] = []
    monkeypatch.setattr(autocad_selection, "win32_foreground", foreground.append)

    class _Doc(_SelectionDoc):
        @property
        def Application(self):  # noqa: N802 - AutoCAD COM API
            raise RuntimeError("AutoCAD is busy")

    doc = _Doc()
    autocad_selection.focus_autocad(doc)
    assert doc.activated == 1
    assert foreground == []


def test_select_on_screen_brings_autocad_to_front_by_default(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _SelectionDoc(on_screen=[_Entity(1, "AcDbBlockReference")])
    autocad_selection.select_on_screen(doc)
    assert calls == [(doc, None)]


def test_select_on_screen_can_skip_bringing_autocad_to_front(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _SelectionDoc(on_screen=[_Entity(1, "AcDbBlockReference")])
    autocad_selection.select_on_screen(doc, bring_to_front=False)
    assert calls == []
    assert doc.activated == 0


def test_prompt_selection_set_focuses_before_waiting_for_autocad(monkeypatch):
    calls: list[tuple[object, object]] = []

    def fake_focus(doc=None, acad=None):
        calls.append((doc, acad))

    monkeypatch.setattr(autocad_selection, "focus_autocad", fake_focus)
    doc = _SelectionDoc(on_screen=[_Entity(1, "AcDbBlockReference")])

    def not_ready():
        calls.append(("wait_ready", None))
        return False

    with pytest.raises(RuntimeError, match="not ready"):
        autocad_selection.prompt_selection_set(doc, wait_ready=not_ready)
    assert calls == [(doc, None), ("wait_ready", None)]


def test_lisp_selection_focuses_autocad_before_waiting(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _LispDoc("A1")
    assert autocad_selection.select_blocks_lisp(
        doc, timeout=0.05, poll=0.01, wait_ready=lambda: False
    ) is None
    assert calls == [(doc, None)]


def test_lisp_point_pick_brings_autocad_to_front_by_default(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _LispDoc("OK|1|2")
    assert autocad_selection.pick_point_lisp(
        doc, timeout=1.0, poll=0.01
    ) == (1.0, 2.0)
    assert calls == [(doc, None)]


def test_lisp_point_pick_can_skip_bringing_autocad_to_front(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _LispDoc("OK|1|2")
    assert autocad_selection.pick_point_lisp(
        doc, timeout=1.0, poll=0.01, bring_to_front=False
    ) == (1.0, 2.0)
    assert calls == []


def test_pick_point_com_brings_autocad_to_front_by_default(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _SelectionDoc()
    doc.Utility = _Utility([(1.0, 2.0, 0.0)])
    assert autocad_selection.pick_point_com(doc, "Pick") == (1.0, 2.0)
    assert calls == [(doc, None)]


def test_pick_point_com_can_skip_bringing_autocad_to_front(monkeypatch):
    calls = _record_focuses(monkeypatch)
    doc = _SelectionDoc()
    doc.Utility = _Utility([(1.0, 2.0, 0.0)])
    assert autocad_selection.pick_point_com(
        doc, "Pick", bring_to_front=False
    ) == (1.0, 2.0)
    assert calls == []


def test_extract_rebars_selection_brings_autocad_to_front(monkeypatch):
    from civiltools.building.rebar_from_dwg import RebarFromDwg

    calls = _record_focuses(monkeypatch)
    doc = _SelectionDoc(on_screen=[])
    engine = RebarFromDwg.__new__(RebarFromDwg)
    engine.doc = doc
    assert engine.get_text_objects_from_selection() == []
    assert calls == [(doc, None)]
