"""Shared, headless AutoCAD selection helpers.

Every user-facing AutoCAD selection in civilTools lives here so fixes are
made once and can be unit-tested with fake documents:

* picking a point with AutoLISP ``getpoint`` (:func:`pick_point_lisp`) or COM
  ``Utility.GetPoint`` (:func:`pick_point_com`);
* selecting blocks in a window / on screen with LISP ``ssget``
  (:func:`select_blocks_lisp`) or a COM selection set
  (:func:`select_on_screen`, :func:`prompt_selection_set`);
* selecting blocks by name (:func:`select_blocks_by_name`);
* reading AutoCAD's pick-first selection (:func:`read_pickfirst`);
* selection-set cleanup, COM busy/transient error checks and bringing the
  AutoCAD window to the foreground (:func:`focus_autocad`,
  :func:`win32_foreground`).

Every interactive selection and point pick brings AutoCAD to the foreground
before asking the user for input (``bring_to_front=True``, the default), so
the prompt is never behind the civilTools window.  Pass ``bring_to_front=False``
or an explicit ``focus`` callback to change that.

The module has no Qt imports and imports COM libraries lazily, so it can be
imported and tested without AutoCAD running.
"""

from __future__ import annotations

import functools
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: Seconds to wait for the insertion-point pick (the user may take a while).
PICK_TIMEOUT = 300.0
#: Polling interval while waiting for a LISP marker file.
LISP_POLL = 0.05

#: Default prompts used by the selection helpers.
SELECT_BLOCKS_PROMPT = "\nSelect the rebar blocks for the listofer (Enter to use all): "
PICK_POINT_PROMPT = "Specify insertion point of the listofer: "

#: Entity type names AutoCAD reports for line/polyline curves.
CURVE_TYPES = ("AcDbLine", "AcDbPolyline", "AcDb2dPolyline")

#: LISP that lets the user select rebar blocks in AutoCAD and writes their
#: handles (one per line).  Pressing Enter returns nil and writes an empty
#: file, which means "use every block of the chosen types".
SELECT_BLOCKS_LISP = (
    "(progn (vl-load-com)"
    " (vl-catch-all-apply '(lambda ()"
    "  (prompt {prompt})"
    "  (setq ss (ssget '((0 . \"INSERT\"))) f (open \"{path}\" \"w\") i 0)"
    "  (if ss (repeat (sslength ss)"
    "   (setq e (ssname ss i))"
    "   (write-line (cdr (assoc 5 (entget e))) f)"
    "   (setq i (1+ i))))"
    "  (if f (close f))))"
    ' (if f (close f)) (close (open "{marker}" "w")) (princ))'
)

#: LISP that asks for a point with AutoCAD's own getpoint prompt and writes
#: ``OK|x|y`` or ``CANCELLED`` before closing the marker file.
PICK_POINT_LISP = (
    "(progn (vl-load-com)"
    ' (setq p (getpoint {prompt}) f (open "{path}" "w"))'
    ' (if p'
    '  (write-line (strcat "OK|" (rtos (car p) 2 8) "|" (rtos (cadr p) 2 8)) f)'
    '  (write-line "CANCELLED" f))'
    ' (if f (close f))'
    ' (close (open "{marker}" "w"))'
    " (princ))"
)


# ═══════════════════════════════════════════════════════════════════════════
# LISP/file helpers
# ═══════════════════════════════════════════════════════════════════════════

def lisp_string(text: str) -> str:
    """Quote *text* as an AutoLISP string literal."""
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )
    return '"' + escaped + '"'


def fwd_path(path: Path | str) -> str:
    """AutoLISP reads a backslash inside a string as an escape."""
    return str(path).replace("\\", "/")


def unlink_quietly(path: Path | str) -> None:
    """Delete a temporary file, ignoring a missing or still-locked file."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def parse_float(text: str) -> float:
    """Parse a LISP-written number, accepting a decimal comma."""
    return float(str(text).strip().replace(",", "."))


def parse_pick_result(text: str) -> tuple[float, float] | None:
    """Parse ``OK|x|y`` written by :data:`PICK_POINT_LISP`."""
    text = text.strip()
    if not text.startswith("OK|"):
        return None
    parts = text.split("|")
    if len(parts) < 3:
        return None
    try:
        return parse_float(parts[1]), parse_float(parts[2])
    except ValueError:
        return None


def read_pick_result(path: Path | str) -> tuple[float, float] | None:
    """Read the point written by :data:`PICK_POINT_LISP`, if any."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return parse_pick_result(text)


def wait_for_marker(
    marker: Path,
    timeout: float,
    poll: float,
    *,
    pump: Callable[[], None] | None = None,
) -> bool:
    """Wait until AutoCAD's LISP writes *marker*, pumping the COM queue."""
    deadline = time.monotonic() + max(float(timeout), 0.0)
    while time.monotonic() < deadline and not marker.exists():
        if pump is not None:
            pump()
        else:
            try:
                import pythoncom

                pythoncom.PumpWaitingMessages()
            except Exception:
                pass
        time.sleep(poll)
    return marker.exists()


def _run_lisp_with_output(
    doc: Any,
    *,
    stem_prefix: str,
    lisp_for: Callable[[Path, Path], str],
    timeout: float,
    poll: float,
    wait_ready: Callable[..., Any] | None = None,
) -> str | None:
    """Send LISP that writes a result file and a marker; return the text.

    The result/marker files are always cleaned up.  ``None`` means the
    command was not accepted or AutoCAD did not answer in time.
    """
    send = getattr(doc, "SendCommand", None)
    if send is None:
        return None
    folder = Path(tempfile.gettempdir())
    stem = f"{stem_prefix}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    target = folder / f"{stem}.txt"
    marker = folder / f"{stem}.done"
    lisp = lisp_for(target, marker)
    sent = False
    for attempt in range(2):
        try:
            send(lisp + "\n")
            sent = True
            break
        except Exception:
            if attempt == 0 and wait_ready is not None:
                wait_ready(tries=4, delay=0.1)
    if not sent:
        unlink_quietly(target)
        unlink_quietly(marker)
        return None
    try:
        if not wait_for_marker(marker, timeout, poll):
            return None
        try:
            return target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    finally:
        unlink_quietly(target)
        unlink_quietly(marker)


def _focuses_autocad(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a selection/pick helper so AutoCAD comes forward before it runs.

    The wrapped helper keeps its ``focus`` and ``bring_to_front`` parameters:
    an explicit ``focus`` callback wins, otherwise AutoCAD is activated and
    raised before the helper waits for it or sends the prompt.  Pass
    ``bring_to_front=False`` to skip the automatic focus.
    """
    @functools.wraps(fn)
    def wrapper(doc: Any, *args: Any, **kwargs: Any) -> Any:
        focus_fn = _resolve_focus(
            doc, kwargs.get("focus"), kwargs.get("bring_to_front", True)
        )
        if focus_fn is not None:
            focus_fn()
        return fn(doc, *args, **kwargs)

    return wrapper


@_focuses_autocad
def select_blocks_lisp(
    doc: Any,
    *,
    prompt: str = SELECT_BLOCKS_PROMPT,
    timeout: float = PICK_TIMEOUT,
    poll: float = LISP_POLL,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    wait_ready: Callable[..., Any] | None = None,
) -> set[str] | None:
    """Let the user select rebar blocks in AutoCAD with LISP ``ssget``.

    Returns the selected block handles, an empty set when the user just
    presses Enter (use every block of the chosen types), or ``set()`` when
    the document has no ``SendCommand`` (caller falls back to COM).  ``None``
    means the selection could not be completed (AutoCAD not ready, cancelled
    command or timeout).  With ``bring_to_front`` (default) AutoCAD is shown
    before waiting for it or sending the prompt.
    """
    if wait_ready is not None and not wait_ready():
        return None
    if getattr(doc, "SendCommand", None) is None:
        return set()
    text = _run_lisp_with_output(
        doc,
        stem_prefix="civiltools_sel",
        lisp_for=lambda target, marker: SELECT_BLOCKS_LISP.format(
            prompt=lisp_string(prompt),
            path=fwd_path(target),
            marker=fwd_path(marker),
        ),
        timeout=timeout,
        poll=poll,
        wait_ready=wait_ready,
    )
    if text is None:
        return None
    return {
        line.strip().upper()
        for line in text.splitlines()
        if line.strip()
    }


@_focuses_autocad
def pick_point_lisp(
    doc: Any,
    *,
    prompt: str = PICK_POINT_PROMPT,
    timeout: float = PICK_TIMEOUT,
    poll: float = LISP_POLL,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    wait_ready: Callable[..., Any] | None = None,
) -> tuple[float, float] | None:
    """Ask for a point using AutoCAD's own LISP ``getpoint``.

    ``getpoint`` runs inside AutoCAD's command loop, so it does not fight
    with COM input state and cancels immediately on Enter/Esc (returning
    ``None``) instead of leaving the caller waiting on a rejected COM call.
    """
    if wait_ready is not None and not wait_ready():
        return None
    if getattr(doc, "SendCommand", None) is None:
        return None
    text = _run_lisp_with_output(
        doc,
        stem_prefix="civiltools_pick",
        lisp_for=lambda target, marker: PICK_POINT_LISP.format(
            prompt=lisp_string(prompt),
            path=fwd_path(target),
            marker=fwd_path(marker),
        ),
        timeout=timeout,
        poll=poll,
        wait_ready=wait_ready,
    )
    if text is None:
        return None
    return parse_pick_result(text)


# ═══════════════════════════════════════════════════════════════════════════
# COM selection helpers
# ═══════════════════════════════════════════════════════════════════════════

def is_transient_com_error(exc: BaseException) -> bool:
    """Whether COM rejected the call merely because AutoCAD is busy.

    ``AttributeError`` covers the ``<unknown>.ModelSpace`` wrapper error
    AutoCAD raises while loading a drawing; the busy HRESULTs are delegated
    to the shared retry helper in :mod:`civiltools.dxf.autocad_plot`.
    """
    if isinstance(exc, AttributeError):
        return True
    try:
        from civiltools.dxf.autocad_plot import is_com_busy_error
    except Exception:
        return False
    return is_com_busy_error(exc)


def win32_foreground(hwnd: Any) -> None:
    """Bring *hwnd* to the foreground from a background process.

    ``SetForegroundWindow`` alone is often refused when another process owns
    the foreground, which left the AutoCAD prompt behind our window.  Attach
    to the current foreground thread for the switch, then detach.
    """
    if not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        current = user32.GetForegroundWindow()
        if current == hwnd:
            return
        fg_thread = user32.GetWindowThreadProcessId(current, None) if current else 0
        my_thread = kernel32.GetCurrentThreadId()
        attached = False
        if fg_thread and fg_thread != my_thread:
            attached = bool(user32.AttachThreadInput(my_thread, fg_thread, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(my_thread, fg_thread, False)
    except Exception:
        pass


def focus_autocad(doc: Any = None, acad: Any = None) -> None:
    """Activate the AutoCAD document and bring its window to the foreground.

    When *acad* is omitted it is taken from ``doc.Application``, so a helper
    that only holds the document can still raise the AutoCAD window.
    """
    if acad is None and doc is not None:
        try:
            acad = doc.Application
        except Exception:
            acad = None
    try:
        if doc is not None:
            doc.Activate()
    except Exception:
        pass
    try:
        hwnd = getattr(acad, "HWND", None) if acad is not None else None
    except Exception:
        hwnd = None
    if hwnd:
        win32_foreground(hwnd)


def _resolve_focus(
    doc: Any,
    focus: Callable[[], None] | None,
    bring_to_front: bool,
) -> Callable[[], None] | None:
    """Callback that brings AutoCAD forward for a selection or point pick.

    An explicit *focus* callback wins; otherwise, with *bring_to_front* true
    (the default), :func:`focus_autocad` activates the document and raises
    its window so the user sees the prompt.
    """
    if focus is not None:
        return focus
    if not bring_to_front:
        return None
    return lambda: focus_autocad(doc)


@_focuses_autocad
def pick_point_com(
    doc: Any,
    prompt: str = PICK_POINT_PROMPT,
    *,
    activate: bool = False,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    wait_ready: Callable[..., Any] | None = None,
    attempts: int = 1,
    retry_delay: float = 0.2,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[float, float] | None:
    """Ask for a point through AutoCAD's COM ``Utility.GetPoint``.

    Returns ``None`` on Enter/Esc (or any non-retryable COM failure).  A
    busy-AutoCAD rejection is retried up to *attempts* times.  AutoCAD is
    brought to the foreground before waiting or prompting unless
    ``bring_to_front=False`` (and no explicit *focus* callback is given).
    """
    if wait_ready is not None and not wait_ready():
        return None
    tries = max(1, int(attempts))
    for attempt in range(tries):
        if activate:
            try:
                doc.Activate()
            except Exception:
                pass
        try:
            doc.Utility.Prompt(prompt)
            point = doc.Utility.GetPoint()
        except Exception as exc:
            if attempt + 1 < tries and is_transient_com_error(exc):
                sleep(retry_delay)
                continue
            return None
        if point is None:
            return None
        try:
            return float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            return None
    return None


def delete_selection_set(sset: Any) -> None:
    """Delete a selection set without raising."""
    try:
        sset.Delete()
    except Exception:
        pass


def delete_named_selection_set(doc: Any, name: str) -> None:
    """Delete an existing selection set named *name*, if any."""
    try:
        sets = doc.SelectionSets
        count = int(sets.Count)
    except Exception:
        return
    for index in range(count):
        try:
            item = sets.Item(index)
            if item.Name == name:
                delete_selection_set(item)
                return
        except Exception:
            continue


def new_selection_set(doc: Any, name: str) -> Any:
    """Create a fresh selection set, replacing an old one with the same name."""
    delete_named_selection_set(doc, name)
    return doc.SelectionSets.Add(name)


@_focuses_autocad
def prompt_selection_set(
    doc: Any,
    *,
    name: str = "_CivilToolsSel",
    prompt: str | None = None,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    activate: bool = False,
    wait_ready: Callable[..., Any] | None = None,
) -> Any:
    """Create a temporary selection set and let the user pick objects.

    The returned SelectionSet is *not* deleted; the caller owns it and must
    call :func:`delete_selection_set`.  Raises on creation failure or when
    the on-screen selection is cancelled/fails.  An empty selection returns an
    empty set (``Count == 0``).  AutoCAD is brought to the foreground before
    waiting or prompting unless ``bring_to_front=False`` (and no explicit
    *focus* callback is given).
    """
    if activate and focus is None and not bring_to_front:
        try:
            doc.Activate()
        except Exception:
            pass
    if wait_ready is not None and not wait_ready():
        raise RuntimeError("AutoCAD is not ready for a selection.")
    sset = new_selection_set(doc, name)
    try:
        if prompt is not None:
            try:
                doc.Utility.Prompt(prompt)
            except Exception:
                pass
        sset.SelectOnScreen()
    except Exception:
        delete_selection_set(sset)
        raise
    return sset


def select_on_screen(
    doc: Any,
    *,
    name: str = "_CivilToolsSel",
    prompt: str | None = None,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    activate: bool = False,
    wait_ready: Callable[..., Any] | None = None,
    filter_fn: Callable[[Any], bool] | None = None,
) -> list[Any]:
    """Prompt the user to select objects on screen; return the objects.

    The temporary selection set is deleted before returning.  *filter_fn*, if
    given, keeps only the entities for which it returns true.
    """
    sset = prompt_selection_set(
        doc,
        name=name,
        prompt=prompt,
        focus=focus,
        bring_to_front=bring_to_front,
        activate=activate,
        wait_ready=wait_ready,
    )
    try:
        items: list[Any] = []
        for index in range(int(sset.Count)):
            try:
                item = sset.Item(index)
            except Exception:
                continue
            if filter_fn is not None:
                try:
                    if not filter_fn(item):
                        continue
                except Exception:
                    continue
            items.append(item)
        return items
    finally:
        delete_selection_set(sset)


def int_array(values: list[int]):
    """A ``SAFEARRAY`` of ``short`` for an AutoCAD selection filter."""
    from ctypes import c_short

    from comtypes.safearray import _midlSAFEARRAY

    return _midlSAFEARRAY(c_short).create(list(values))


def variant_array(values: list[str]):
    """A ``SAFEARRAY`` of ``VARIANT`` holding strings.

    The values must be plain ``str``: comtypes wraps them itself.  Passing
    ready-made ``VARIANT(VT_BSTR, ...)`` objects produces empty variants, and
    AutoCAD then matches nothing while reporting no error.
    """
    from comtypes.automation import VARIANT
    from comtypes.safearray import _midlSAFEARRAY

    return _midlSAFEARRAY(VARIANT).create(list(values))


def win32_int_array(values: list[int]):
    """A ``win32com`` VARIANT array of shorts for an AutoCAD selection filter."""
    import pythoncom
    import win32com.client

    return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_I2, tuple(values))


def win32_variant_array(values: list[Any]):
    """A ``win32com`` VARIANT array for AutoCAD selection-filter values."""
    import pythoncom
    import win32com.client

    return win32com.client.VARIANT(
        pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, tuple(values)
    )


def select_by_filter(
    doc: Any,
    filter_types: list[int],
    filter_values: list[Any],
    *,
    name: str = "_CivilToolsSel",
    int_array_builder: Callable[[list[int]], Any] | None = None,
    variant_array_builder: Callable[[list[Any]], Any] | None = None,
) -> list[Any]:
    """Select everything in the current space matching an AutoCAD filter.

    ``filter_types``/``filter_values`` are parallel lists such as
    ``[2, 0]`` / ``[block_name, "INSERT"]``.  The selection set is always
    deleted afterwards.
    """
    build_int = int_array_builder or int_array
    build_variant = variant_array_builder or variant_array
    sset = new_selection_set(doc, name)
    try:
        sset.Select(5, None, None, build_int(filter_types), build_variant(filter_values))
        return [sset.Item(index) for index in range(int(sset.Count))]
    finally:
        delete_selection_set(sset)


def select_blocks_by_name(
    doc: Any,
    block_name: str,
    *,
    name: str = "_CivilToolsPlot",
) -> list[Any]:
    """Every insert of *block_name* in the current space (ObjectIDs)."""
    objects = select_by_filter(
        doc,
        [2, 0],
        [block_name, "INSERT"],
        name=name,
    )
    return [obj.ObjectID for obj in objects]


def select_blocks_on_screen(
    doc: Any,
    *,
    name: str = "_CivilToolsSel",
    prompt: str | None = None,
    focus: Callable[[], None] | None = None,
    bring_to_front: bool = True,
    activate: bool = False,
    wait_ready: Callable[..., Any] | None = None,
) -> list[Any]:
    """Prompt the user to select block references on screen (ObjectIDs)."""
    objects = select_on_screen(
        doc,
        name=name,
        prompt=prompt,
        focus=focus,
        bring_to_front=bring_to_front,
        activate=activate,
        wait_ready=wait_ready,
        filter_fn=lambda obj: str(getattr(obj, "ObjectName", "")) == "AcDbBlockReference",
    )
    return [obj.ObjectID for obj in objects]


def read_pickfirst(
    doc: Any,
    *,
    dispatch: Callable[[Any], Any] | None = None,
    curve_types: tuple[str, ...] = CURVE_TYPES,
) -> tuple[set[int], set[str]]:
    """Return (selected block ObjectIDs, layers of selected lines/polylines)."""
    ids: set[int] = set()
    layers: set[str] = set()
    try:
        ss = doc.PickfirstSelectionSet
        count = int(ss.Count)
    except Exception:
        return ids, layers
    for index in range(count):
        try:
            obj = ss.Item(index)
            if dispatch is not None:
                obj = dispatch(obj)
            oname = obj.ObjectName
            if oname == "AcDbBlockReference":
                ids.add(obj.ObjectID)
            elif oname in curve_types:
                layers.add(str(obj.Layer))
        except Exception:
            continue
    return ids, layers
