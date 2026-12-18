"""
Plot AutoCAD model-space blocks to one merged PDF.

Ported from civilTools/functions/dwg_to_pdf.py. The addon picked a set of
title-block references, sorted them by position, plotted each block's
bounding box to its own PDF through AutoCAD's plot device, and merged the
pages in that order.

Differences from the original, all of them failure modes it hid:

* Every plot is verified. ``SendCommand`` is asynchronous, so the original
  merged the pages the moment the command was queued and a slow plot produced
  a truncated PDF with no error. ``wait_for_pdf`` polls until the file exists
  and pypdf can read it, then raises with the block name.
* The plot loop no longer swallows exceptions (``except Exception: pass``),
  so a failed sheet is reported instead of silently missing.
* ``sort_blocks`` returned an unbound name when nothing was selected; it now
  returns an empty list.
* ``FILEDIA`` is restored in a ``finally`` that covers the whole run.
* pyautocad is gone; the one call it served (``AddText``) goes through the
  document's ModelSpace, and point arrays use pywin32 directly.
* The block list comes from AutoCAD's LISP engine, not from walking
  ``Database.Blocks``. A drawing with 10,599 block definitions cost 70 seconds
  of COM round trips and froze the dialog before it appeared; the same census
  in LISP takes a fraction of a second.
"""

from __future__ import annotations

import math
import os
import re
import stat
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple

DEFAULT_CONFIG = "DWG To PDF.pc3"
DEFAULT_STYLE = "monochrome.ctb"
DEFAULT_PAPER = "ISO full bleed A3 (420.00 x 297.00 MM)"
DEFAULT_ORIENTATION = "Landscape"

#: Seconds to wait for one page before calling the plot failed.
PLOT_TIMEOUT = 30.0
POLL_INTERVAL = 0.15

#: Seconds to wait for AutoCAD to answer the block census.
CENSUS_TIMEOUT = 20.0

#: Seconds to wait for ``_-ATTSYNC`` to reach the block inserts.
ATTRIBUTE_SYNC_TIMEOUT = 10.0

#: Seconds to wait for a PDF viewer to release the output file after closing.
FILE_CLOSE_TIMEOUT = 3.0

#: Where the SHEET_NO attribute definition is placed in the block, measured
#: from the block base point (the original's offset).
DEFAULT_ATTRIBUTE_OFFSET = (5.0, 5.0)

#: HRESULTs AutoCAD returns while it is busy with a command (for example the
#: previous plot still finishing). The call never ran, so it is safe to retry.
RPC_E_CALL_REJECTED = -2147418111
RPC_E_SERVERCALL_RETRYLATER = -2147417846
#: Seconds to keep retrying a busy AutoCAD before giving up.
COM_RETRY_TIMEOUT = 60.0
#: Delay between two retries of a rejected COM call.
COM_RETRY_POLL = 0.15

#: LISP that writes one line per block reference:
#: ``name|has-attributes|width|height``.
#: ``ssget "_X"`` searches every space, so layout title blocks are included.
#: The marker file is written after the data file is closed, so the reader
#: never sees half a census.
#:
#: Every insert is handled inside ``vl-catch-all-apply``. A drawing can hold
#: selection-set entries that ``entget`` returns nothing for, and a block whose
#: bounding box cannot be read — either one used to abort the whole loop, so
#: the census came back empty and the reader waited out its timeout.
_CENSUS_LISP = (
    "(progn (vl-load-com)"
    ' (setq ss (ssget "_X" (list (cons 0 "INSERT")))'
    ' f (open "{path}" "w") i 0)'
    " (if ss (repeat (sslength ss)"
    "  (setq e (ssname ss i))"
    "  (vl-catch-all-apply '(lambda ()"
    "   (setq d (entget e) n (cdr (assoc 2 d)))"
    '   (if (and n (/= n ""))'
    "    (progn"
    "     (vla-getboundingbox (vlax-ename->vla-object e) 'mn 'mx)"
    "     (setq a (vlax-safearray->list mn) b (vlax-safearray->list mx))"
    '     (write-line (strcat n "|" (if (assoc 66 d) "1" "0") "|"'
    '      (vl-princ-to-string (float (abs (- (car b) (car a))))) "|"'
    '      (vl-princ-to-string (float (abs (- (cadr b) (cadr a)))))) f)))))'
    "  (setq i (1+ i))))"
    ' (if f (close f)) (close (open "{marker}" "w")) (princ))'
)


def _unlink_quietly(path: Path) -> None:
    """Delete *path*, tolerating a handle AutoCAD has not released yet.

    AutoCAD can still hold the census file after ``(close f)``; a stale file in
    the temp folder is harmless, while raising here would break numbering for
    a reason the user cannot act on.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


class PlotError(RuntimeError):
    """A sheet could not be plotted to PDF."""


def _com_hresult(exc: BaseException) -> int | None:
    """The HRESULT carried by a pywin32/comtypes COM error, if any."""
    value = getattr(exc, "hresult", None)
    if value is None and getattr(exc, "args", None) and isinstance(exc.args[0], int):
        value = exc.args[0]
    return int(value) if isinstance(value, int) else None


def is_com_busy_error(exc: BaseException) -> bool:
    """Whether *exc* is COM's "call rejected while busy" response."""
    hresult = _com_hresult(exc)
    if hresult is None:
        return False
    return (hresult & 0xFFFFFFFF) in (
        RPC_E_CALL_REJECTED & 0xFFFFFFFF,
        RPC_E_SERVERCALL_RETRYLATER & 0xFFFFFFFF,
    )


def com_retry(
    call: Callable[[], Any],
    *,
    timeout: float = COM_RETRY_TIMEOUT,
    poll: float = COM_RETRY_POLL,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Any:
    """Run *call*, retrying while AutoCAD rejects it because it is busy.

    ``SendCommand`` is asynchronous: after a sheet is queued AutoCAD keeps
    running the ``-plot`` command, and the next COM call (reading the next
    block's bounding box, sending the next plot or reading a document
    variable) is answered with ``RPC_E_CALL_REJECTED``. The call was not
    executed, so pumping the message queue and trying again once AutoCAD is
    idle yields the result instead of aborting the whole export halfway.
    """
    deadline = clock() + float(timeout)
    while True:
        try:
            return call()
        except Exception as exc:
            if not is_com_busy_error(exc) or clock() >= deadline:
                raise
            try:
                import pythoncom

                pythoncom.PumpWaitingMessages()
            except Exception:
                pass
            sleep(poll)


class FileHolder(NamedTuple):
    """A process that has a file open, as Restart Manager reports it."""

    pid: int
    name: str


def _file_locked(path: Path | str) -> bool:
    """Whether another process holds *path* open without sharing delete."""
    path = Path(path)
    if os.name != "nt":
        try:
            with path.open("r+b"):
                return False
        except OSError:
            return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        ctypes.set_last_error(0)
        handle = create(
            str(path),
            0x00010000,  # DELETE
            0x00000001 | 0x00000002 | 0x00000004,  # share read/write/delete
            None,
            3,  # OPEN_EXISTING
            0,
            None,
        )
        invalid = wintypes.HANDLE(-1).value
        if handle in (invalid, 0, None):
            return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        return False
    except Exception:
        return False


def output_file_problem(path: Path | str) -> str | None:
    """Why *path* cannot be overwritten before plotting, or ``None`` if it can.

    Returns ``"locked"`` (open in another program), ``"readonly"`` (read-only
    attribute), ``"folder"`` (cannot create files in the folder), or ``None``.
    """
    path = Path(path)
    if path.exists():
        try:
            mode = path.stat().st_mode
        except OSError:
            return "folder"
        if not mode & stat.S_IWRITE:
            return "readonly"
        if _file_locked(path):
            return "locked"
        try:
            with path.open("r+b"):
                pass
        except OSError:
            return "locked"
        return None
    parent = path.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        return "folder"
    probe = parent / f".civiltools-write-{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp"
    try:
        probe.write_bytes(b"")
    except OSError:
        return "folder"
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return None


def file_holders(path: Path | str) -> list[FileHolder]:
    """Processes using *path*, via Windows Restart Manager (best effort)."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class _FileTime(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class _RmUniqueProcess(ctypes.Structure):
        _fields_ = [
            ("dwProcessId", wintypes.DWORD),
            ("ProcessStartTime", _FileTime),
        ]

    class _RmProcessInfo(ctypes.Structure):
        _fields_ = [
            ("Process", _RmUniqueProcess),
            ("strAppName", wintypes.WCHAR * 256),
            ("strServiceShortName", wintypes.WCHAR * 64),
            ("ApplicationType", wintypes.DWORD),
            ("AppStatus", wintypes.ULONG),
            ("TSSessionId", wintypes.DWORD),
            ("bRestartable", wintypes.BOOL),
        ]

    try:
        rm = ctypes.WinDLL("rstrtmgr", use_last_error=True)
        rm.RmStartSession.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
            wintypes.LPWSTR,
        ]
        rm.RmStartSession.restype = wintypes.DWORD
        rm.RmRegisterResources.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            ctypes.POINTER(wintypes.LPCWSTR),
            wintypes.UINT,
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.c_void_p,
        ]
        rm.RmRegisterResources.restype = wintypes.DWORD
        rm.RmGetList.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(_RmProcessInfo),
            ctypes.POINTER(wintypes.DWORD),
        ]
        rm.RmGetList.restype = wintypes.DWORD
        rm.RmEndSession.argtypes = [wintypes.DWORD]
        rm.RmEndSession.restype = wintypes.DWORD

        session = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key) != 0:
            return []
        try:
            resources = (wintypes.LPCWSTR * 1)(str(Path(path)))
            if (
                rm.RmRegisterResources(
                    session.value, 1, resources, 0, None, 0, None
                )
                != 0
            ):
                return []
            needed = wintypes.UINT(0)
            count = wintypes.UINT(0)
            reasons = wintypes.DWORD(0)
            result = rm.RmGetList(
                session.value,
                ctypes.byref(needed),
                ctypes.byref(count),
                None,
                ctypes.byref(reasons),
            )
            if result != 234:  # ERROR_MORE_DATA
                return []
            if not needed.value:
                return []
            infos = (_RmProcessInfo * needed.value)()
            count = wintypes.UINT(needed.value)
            if (
                rm.RmGetList(
                    session.value,
                    ctypes.byref(needed),
                    ctypes.byref(count),
                    infos,
                    ctypes.byref(reasons),
                )
                != 0
            ):
                return []
            holders: list[FileHolder] = []
            for index in range(count.value):
                info = infos[index]
                pid = int(info.Process.dwProcessId)
                if pid <= 0:
                    continue
                holders.append(
                    FileHolder(pid=pid, name=str(info.strAppName or ""))
                )
            return holders
        finally:
            rm.RmEndSession(session.value)
    except Exception:
        return []


def _post_close_to_pid(pid: int) -> None:
    """Ask the visible windows of *pid* to close (WM_CLOSE, no force kill)."""
    if os.name != "nt" or pid <= 0:
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )
        user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        window_pid = wintypes.DWORD(0)

        def callback(hwnd, _lparam):
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value == pid and user32.IsWindowVisible(hwnd):
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return True

        user32.EnumWindows(callback_type(callback), 0)
    except Exception:
        pass


def free_output_file(
    path: Path | str, *, timeout: float = FILE_CLOSE_TIMEOUT
) -> None:
    """Close the program holding *path* and make it writable, or raise PlotError."""
    path = Path(path)
    problem = output_file_problem(path)
    if problem is None:
        return
    if problem == "folder":
        raise PlotError(f"Cannot write to the folder: {path.parent}")
    if problem == "readonly":
        try:
            path.chmod(path.stat().st_mode | stat.S_IWRITE | stat.S_IREAD)
        except OSError as exc:
            raise PlotError(
                f"Cannot make {path.name} writable: {exc}"
            ) from exc
        if output_file_problem(path) is None:
            return
    if output_file_problem(path) == "locked":
        holders = file_holders(path)
        for holder in holders:
            _post_close_to_pid(holder.pid)
        if holders:
            deadline = time.monotonic() + float(timeout)
            while time.monotonic() < deadline:
                if output_file_problem(path) is None:
                    return
                time.sleep(0.1)
    if output_file_problem(path) is None:
        return
    try:
        path.unlink()
    except OSError:
        pass
    if not path.exists():
        return
    names = ", ".join(sorted({h.name for h in file_holders(path) if h.name}))
    by = names or "another program"
    raise PlotError(
        f"The PDF {path.name} is still in use by {by}. "
        "Close it and try again."
    )


# ═══════════════════════════════════════════════════════════════════════════
# Pure helpers
# ═══════════════════════════════════════════════════════════════════════════

def column_tolerance(boxes: dict[Any, tuple[float, float, float, float]]) -> float:
    """Half the median sheet width — the distance that still counts as one column.

    The original bucketed with ``int()``, so two sheets whose left edges were
    0.9 apart fell into different columns even though they line up on the
    drawing. A tolerance scaled to the sheets themselves follows the layout
    the drafter actually drew.
    """
    widths = sorted(max(0.0, box[2] - box[0]) for box in boxes.values())
    if not widths:
        return 0.0
    middle = widths[len(widths) // 2]
    return middle / 2


def _column_index(value: float, tolerance: float) -> int:
    if tolerance <= 0:
        return int(value)
    return int(value // tolerance)


def sort_blocks_by_position(
    boxes: dict[Any, tuple[float, float, float, float]],
    horizontal: str = "left",
    vertical: str = "up",
    prefer_dir: str = "vertical",
    tolerance: float | None = None,
) -> list[Any]:
    """Order block ids into reading order.

    *boxes* maps an id to ``(min_x, min_y, max_x, max_y)``. The leading axis is
    grouped by *tolerance* (see ``column_tolerance``) so sheets that line up
    share a column, then ordered by the exact coordinate of the other axis.

    The signs are the original's: ``horizontal="left"`` walks the columns from
    the right-hand one, and ``vertical="up"`` walks each column from the
    bottom. Changing them changes the page order of the merged PDF, so they
    stay as they were.
    """
    if not boxes:
        return []
    if tolerance is None:
        tolerance = column_tolerance(boxes)
    x_sign = 1 if horizontal == "right" else -1
    y_sign = -1 if vertical == "down" else 1
    if prefer_dir == "vertical":
        key = lambda k: (  # noqa: E731
            x_sign * _column_index(boxes[k][0], tolerance),
            y_sign * boxes[k][1],
        )
    else:
        key = lambda k: (  # noqa: E731
            y_sign * _column_index(boxes[k][1], tolerance),
            x_sign * boxes[k][0],
        )
    return sorted(boxes, key=key)


def sheet_label(
    number: int, total: int, reverse: bool = False, width: int | None = None
) -> str:
    """The text written into ``SHEET_NO``.

    The width follows the number of sheets, so every label in a set has the
    same digit count: 8 of 40 becomes ``08``, 8 of 400 becomes ``008``.
    *reverse* writes the digits backwards for right-to-left text styles, where
    the font would otherwise show ``12`` as ``21``.
    """
    if width is None:
        width = len(str(total))
    text = f"{number:0{width}d}"
    return text[::-1] if reverse else text


#: Placeholder the sheet pattern uses for the sheet's own number.
NUMBER_TOKEN = "$NUMBER"
#: Placeholder the sheet pattern uses for the number of sheets.
TOTAL_TOKEN = "$TOTALPAGE"
PATTERN_TOKENS = (NUMBER_TOKEN, TOTAL_TOKEN)
#: What a bare number used to write; keeps the old behaviour when untouched.
DEFAULT_PATTERN = NUMBER_TOKEN


def render_sheet_label(
    pattern: str,
    number: int,
    total: int,
    reverse: bool = False,
    width: int | None = None,
) -> str:
    """The text written into ``SHEET_NO`` for sheet *number* of *total*.

    The pattern carries the words and punctuation of the title block — for a
    sheet reading ``S-3/35`` it is ``S-$NUMBER/$TOTALPAGE``. Only the values
    substituted for the tokens are reversed for right-to-left text styles; the
    pattern itself stays as the user typed it.

    An empty pattern numbers the sheets exactly as before.
    """
    if not pattern:
        pattern = DEFAULT_PATTERN
    if width is None:
        width = len(str(total))
    return pattern.replace(
        TOTAL_TOKEN, sheet_label(total, total, reverse, width)
    ).replace(NUMBER_TOKEN, sheet_label(number, total, reverse, width))


def insert_token(
    text: str, cursor: int, token: str
) -> tuple[str, int]:
    """Put *token* where the cursor is; return the new text and cursor.

    The cursor is left after the inserted token so typing continues there,
    which is what the Insert button next to the pattern field does.
    """
    cursor = max(0, min(cursor, len(text)))
    return text[:cursor] + token + text[cursor:], cursor + len(token)


def token_span(
    text: str, cursor: int, tokens: Iterable[str] = PATTERN_TOKENS
) -> tuple[int, int] | None:
    """Where the token under the cursor starts and ends, or ``None``.

    A cursor just past a token still counts as being on it, so Remove works
    right after Insert without the user having to move the caret back.
    """
    best: tuple[int, int] | None = None
    for token in tokens:
        start = text.find(token)
        while start != -1:
            end = start + len(token)
            if start <= cursor <= end:
                # The token the cursor is furthest into wins when two overlap.
                if best is None or start > best[0]:
                    best = (start, end)
            start = text.find(token, start + 1)
    return best


def remove_token(
    text: str, cursor: int, tokens: Iterable[str] = PATTERN_TOKENS
) -> tuple[str, int]:
    """Delete the token under the cursor; return the new text and cursor.

    With no token there, the text is returned unchanged so the button is safe
    to press anywhere in the pattern.
    """
    span = token_span(text, cursor, tokens)
    if span is None:
        return text, cursor
    start, end = span
    return text[:start] + text[end:], start


#: Font-name markers that mean the glyphs run right to left.
_RTL_MARKERS = (
    "arabic",
    "farsi",
    "persian",
    "nazanin",
    "mitra",
    "tahoma",
    "iransans",
    "b lotus",
    "lotus",
    "yekan",
    "traffic",
    "trafic",
    "simplified arabic",
    # Persian SHX fonts: they carry Persian glyphs for ASCII codes and are
    # used with a Backwards text style so the string reads right to left.
    "naskh",
    "tahrir",
    "ziba",
    "zibba",
    "sade",
    "thulth",
    "chapi",
)


def looks_rtl(font_name: str) -> bool:
    """Whether a font file name points at a right-to-left font."""
    lowered = (font_name or "").lower()
    return any(marker in lowered for marker in _RTL_MARKERS)


def plot_command_lines(
    min_point: tuple[float, float],
    max_point: tuple[float, float],
    pdf_path: Path | str,
    config_name: str = DEFAULT_CONFIG,
    paper_size: str = DEFAULT_PAPER,
    orientation: str = DEFAULT_ORIENTATION,
    stylesheet: str = DEFAULT_STYLE,
) -> list[str]:
    """The ``-plot`` prompt answers, in order, for one window plot.

    AutoCAD's command-line plot asks a fixed sequence of questions; the
    leading ``-`` forces the command-line version so no dialog opens.
    """
    safe_path = str(pdf_path).replace("\\", "/")
    return [
        "-plot", "Y",
        "Model",
        config_name,
        paper_size,
        "Millimeters",
        orientation.upper(),
        "No",
        "Window",
        f"{min_point[0]},{min_point[1]}",
        f"{max_point[0]},{max_point[1]}",
        "Fit",
        "Center",
        "Y",
        stylesheet or "",
        "yes",
        "A",
        f'"{safe_path}"',
        "Y",
        "Y",
    ]


def plot_command(**kwargs) -> str:
    """The ``-plot`` answers as one newline-terminated string."""
    return "\n".join(plot_command_lines(**kwargs)) + "\n"


def numbered_pdf_paths(folder: Path | str, count: int) -> list[Path]:
    """``1.pdf`` .. ``count.pdf`` inside *folder*."""
    folder = Path(folder)
    return [folder / f"{index}.pdf" for index in range(1, count + 1)]


def merged_pdf_name(full_name: str | None, fallback_dir: Path | str) -> Path:
    """The drawing's own name with a ``.pdf`` suffix, else a file in *fallback_dir*."""
    if full_name:
        return Path(full_name).with_suffix(".pdf")
    return Path(fallback_dir) / "civiltools_plot_to_dwg.pdf"


def _decode_ansi(raw: bytes) -> str:
    """Decode a line AutoCAD wrote, which uses the Windows ANSI codepage."""
    try:
        return raw.decode("mbcs").strip()
    except (LookupError, UnicodeDecodeError):
        return raw.decode("utf-8", errors="replace").strip()


class BlockCensus(NamedTuple):
    """What the census learned about one block name."""

    name: str
    count: int
    has_attributes: bool
    width: float
    height: float

    @property
    def area(self) -> float:
        return self.width * self.height


def read_census(path: Path | str) -> dict[str, BlockCensus]:
    """Parse the ``name|has-attributes|width|height`` file AutoCAD wrote.

    The size of a name is the median over its inserts, so one scaled or
    rotated instance cannot decide the block's size.
    """
    counts: dict[str, int] = {}
    attributed: dict[str, bool] = {}
    sizes: dict[str, list[tuple[float, float]]] = {}
    for raw in Path(path).read_bytes().splitlines():
        line = _decode_ansi(raw)
        if not line:
            continue
        parts = line.split("|")
        if len(parts) != 4:
            continue
        name, flag, width, height = parts
        try:
            size = (float(width), float(height))
        except ValueError:
            continue
        counts[name] = counts.get(name, 0) + 1
        attributed[name] = attributed.get(name, False) or flag == "1"
        sizes.setdefault(name, []).append(size)

    census: dict[str, BlockCensus] = {}
    for name, count in counts.items():
        widths = sorted(size[0] for size in sizes[name])
        heights = sorted(size[1] for size in sizes[name])
        middle = len(widths) // 2
        census[name] = BlockCensus(
            name=name,
            count=count,
            has_attributes=attributed[name],
            width=widths[middle],
            height=heights[middle],
        )
    return census


def default_block_name(census: dict[str, BlockCensus]) -> str | None:
    """The block most likely to be the sheet title block.

    The title block is the biggest thing on a sheet, so the largest bounding
    box wins. Most-inserted is the wrong answer — rebar and bubble symbols
    repeat thousands of times — and "has attributes" is no better: on some
    drawings the title block carries none.

    A drawing also holds big one-off details whose box is larger than the
    title block's, so a block that repeats beats a one-off: a title block is
    inserted once per sheet, and a set has more than one sheet. Only when
    nothing repeats does the largest box win outright.

    Anonymous ``*`` blocks are skipped, as the original did; they are
    dynamic-block instances and hatches, not something anyone plots.
    """
    named = [info for info in census.values() if not info.name.startswith("*")]
    if not named:
        return None
    repeated = [info for info in named if info.count > 1]
    pool = repeated or named
    best = sorted(pool, key=lambda info: (-info.area, -info.count, info.name))
    return best[0].name


#: ``ISO_full_bleed_A3_(420.00_x_297.00_MM)`` -> 420.00, 297.00
#: AutoCAD encodes the spaces of the displayed name as underscores, so the
#: separator between the numbers is ``_x_`` and not `` x ``.
_MEDIA_SIZE_RE = re.compile(
    r"\(\s*([0-9.]+)[\s_x]+([0-9.]+)[\s_]*MM\s*\)", re.IGNORECASE
)

#: Drawing units per millimetre. INSUNITS cannot be trusted on its own — the
#: drawing measured here is in centimetres but declares inches — so every
#: plausible factor is tried and the one closest to 1:1 wins.
_UNIT_FACTORS = (1.0, 10.0, 25.4, 1000.0)


def media_key(name: str) -> str:
    """A media name with its spaces and underscores treated as the same.

    AutoCAD returns ``ISO_full_bleed_A3_(420.00_x_297.00_MM)`` where the
    displayed name reads ``ISO full bleed A3 (420.00 x 297.00 MM)``, so
    comparing the two as plain strings never matched.
    """
    return re.sub(r"[\s_]+", " ", name or "").strip().lower()


def find_media(names: Iterable[str], wanted: str) -> str | None:
    """The entry of *names* that means *wanted*, ignoring spaces/underscores."""
    target = media_key(wanted)
    for name in names:
        if media_key(name) == target:
            return name
    return None


def parse_media_size(name: str) -> tuple[float, float] | None:
    """The ``(width, height)`` in millimetres encoded in a media name.

    AutoCAD's canonical names carry the size: ``ISO_full_bleed_A3_(420.00_x_
    297.00_MM)``. Names without a size (``PostScript Custom Page Size``) give
    ``None``.
    """
    match = _MEDIA_SIZE_RE.search(name or "")
    if match is None:
        return None
    return float(match.group(1)), float(match.group(2))


def closest_paper(
    width: float, height: float, media: Iterable[str]
) -> str | None:
    """The media name whose paper best matches a sheet of *width* x *height*.

    *width* and *height* are drawing units, and which unit they are is not
    reliable, so the unit factors in ``_UNIT_FACTORS`` are all tried. For each
    the paper that ends up closest to 1:1 wins; on a tie the smaller paper
    wins, so an A1 sheet does not select A0 merely because A0 also contains
    it. Orientation needs no special handling: AutoCAD lists every paper in
    both orientations, and each name carries its own.

    Returns ``None`` when *width* or *height* is zero, or when no media name
    carries a size.
    """
    if not width or not height:
        return None
    best: tuple[tuple[float, float], str] | None = None
    for name in media:
        size = parse_media_size(name)
        if size is None:
            continue
        paper_w, paper_h = size
        for factor in _UNIT_FACTORS:
            scale = min(paper_w / (width * factor), paper_h / (height * factor))
            if scale <= 0:
                continue
            key = (abs(math.log(scale)), paper_w * paper_h)
            if best is None or key < best[0]:
                best = (key, name)
    return best[1] if best else None


def wait_for_pdf(
    path: Path | str,
    timeout: float = PLOT_TIMEOUT,
    poll: float = POLL_INTERVAL,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait until *path* exists, is non-empty and pypdf can open it."""
    path = Path(path)
    deadline = clock() + timeout
    while clock() < deadline:
        if _pdf_ready(path):
            return True
        sleep(poll)
    return _pdf_ready(path)


def _pdf_ready(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
    except OSError:
        return False
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(path)).pages) > 0
    except Exception:
        return False


def merge_pdfs(paths: Iterable[Path | str], output: Path | str) -> int:
    """Concatenate *paths* into *output*; return the page count."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for path in paths:
        reader = PdfReader(str(path))
        for page in reader.pages:
            writer.add_page(page)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "wb") as stream:
        writer.write(stream)
    return len(writer.pages)


# ═══════════════════════════════════════════════════════════════════════════
# Plot devices and styles — folder scans, no AutoCAD needed
# ═══════════════════════════════════════════════════════════════════════════

def default_plot_search_paths() -> list[Path]:
    """Where AutoCAD keeps ``.pc3`` plot devices and plot styles."""
    home = os.environ.get("USERPROFILE", "")
    program_files = os.environ.get("ProgramFiles", "")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", "")
    roots = [
        Path(home) / "AppData/Roaming/Autodesk",
        Path(program_files) / "Autodesk" if program_files else None,
        Path(program_files_x86) / "Autodesk" if program_files_x86 else None,
    ]
    paths: list[Path] = []
    for root in roots:
        if root is None:
            continue
        paths.append(root / "AutoCAD" / "Plotters")
        paths.append(root / "AutoCAD" / "Plot Styles")
    return [path for path in paths if path.exists()]


def collect_by_suffix(paths: Iterable[Path], suffixes: Iterable[str]) -> list[str]:
    """Every file under *paths* whose suffix is in *suffixes*, sorted, unique."""
    wanted = {suffix.lower() for suffix in suffixes}
    found: set[str] = set()
    for path in paths:
        try:
            for file in Path(path).iterdir():
                if file.suffix.lower() in wanted:
                    found.add(file.name)
        except OSError:
            continue
    return sorted(found)


def plot_devices(paths: Iterable[Path] | None = None) -> list[str]:
    """Available ``.pc3`` plot devices, with the PDF one as a fallback."""
    devices = collect_by_suffix(
        default_plot_search_paths() if paths is None else paths, [".pc3"]
    )
    return devices or [DEFAULT_CONFIG]


def plot_styles(paths: Iterable[Path] | None = None) -> list[str]:
    """Available ``.ctb`` / ``.stb`` plot styles, with the defaults as a fallback."""
    styles = collect_by_suffix(
        default_plot_search_paths() if paths is None else paths, [".ctb", ".stb"]
    )
    return styles or ["monochrome.ctb", "acad.ctb"]


def pdf_devices(devices: Iterable[str], windows_printers: Iterable[str] = ()) -> list[str]:
    """Keep only the devices that can write a PDF."""
    return [d for d in list(devices) + list(windows_printers) if "pdf" in d.lower()]


# ═══════════════════════════════════════════════════════════════════════════
# AutoCAD side
# ═══════════════════════════════════════════════════════════════════════════

def _point_variant(x: float, y: float):
    """A COM double array for ``SetWindowToPlot`` (pywin32, else comtypes)."""
    try:
        import pythoncom
        import win32com.client

        return win32com.client.VARIANT(
            pythoncom.VT_ARRAY | pythoncom.VT_R8, (x, y)
        )
    except ImportError:  # pragma: no cover - pywin32 ships with the app
        from comtypes.automation import VARIANT, VT_ARRAY, VT_R8

        return VARIANT(VT_ARRAY | VT_R8, (x, y))


def _double_array(values: Iterable[float]):
    """A comtypes VARIANT holding a SAFEARRAY of doubles (VT_ARRAY | VT_R8).

    ActiveX methods that take a point read the coordinates as a SAFEARRAY of
    doubles inside a VARIANT. A plain tuple becomes an array of VARIANTs,
    which AutoCAD rejects with "The parameter is incorrect", and a win32com
    VARIANT cannot be passed to a comtypes connection.
    """
    from array import array

    from comtypes.automation import VARIANT

    return VARIANT(array("d", values))


def _lisp_string(text: str) -> str:
    """Quote *text* as an AutoLISP string literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _enable_dispatch_arrays() -> None:
    """Let comtypes unpack a SAFEARRAY of IDispatch.

    ``block.GetAttributes()`` returns a VARIANT holding a SAFEARRAY of
    IDispatch. comtypes 1.4 has no entry for ``VT_DISPATCH`` in its
    ``_vartype_to_ctype`` table (the source marks it "not yet implemented"),
    so unpacking the attribute collection raised ``KeyError: 9`` — the bare
    "9" the Auto Numbering dialog reported. The table maps VARIANT type
    codes to ctypes types, so the missing one is supplied here.
    """
    from ctypes import POINTER

    import comtypes.automation as automation
    from comtypes.automation import IDispatch

    automation._vartype_to_ctype.setdefault(automation.VT_DISPATCH, POINTER(IDispatch))


class AutocadPlotter:
    """Plot the selected blocks of one AutoCAD drawing into a single PDF."""

    def __init__(self, acad: Any = None):
        from civiltools.dxf.autocad_reader import get_autocad_app

        _enable_dispatch_arrays()
        self.acad = acad if acad is not None else get_autocad_app()
        if self.acad is None:
            raise PlotError(
                "AutoCAD is not running. Open the drawing in AutoCAD first."
            )
        self.doc = com_retry(lambda: self.acad.ActiveDocument)
        self.block_ids: list[Any] = []
        #: How long one page may take before it counts as failed.
        self.plot_timeout = PLOT_TIMEOUT
        #: Block names this run gave a new attribute definition to.
        self._attributed_blocks: set[str] = set()

    # ── document and block discovery ────────────────────────────────────
    @property
    def drawing_name(self) -> str:
        return com_retry(lambda: self.doc.Name)

    @property
    def drawing_path(self) -> Path:
        return Path(com_retry(lambda: self.doc.Path or ""))

    def output_pdf_path(self) -> Path:
        """The merged PDF next to the drawing (same name as the drawing)."""
        full_name = com_retry(lambda: self.doc.FullName)
        return merged_pdf_name(full_name, self.drawing_path)

    def open_drawing_names(self) -> list[str]:
        return com_retry(lambda: [doc.Name for doc in self.acad.Documents])

    def activate_drawing(self, name: str) -> None:
        for doc in self.acad.Documents:
            if doc.Name == name:
                com_retry(doc.Activate)
                self.doc = doc
                return
        raise PlotError(f"Drawing {name!r} is not open in AutoCAD.")

    @contextmanager
    def on_this_thread(self) -> Iterator[AutocadPlotter]:
        """A plotter connected on the calling thread, with the same selection.

        AutoCAD is an apartment-threaded COM server: its objects belong to the
        thread that created them, and a call from any other thread fails with
        ``RPC_E_WRONG_THREAD``. Work handed to ``BusyDialog.run`` runs on a new
        thread, so it cannot use the plotter the dialog built; it opens its own
        connection to the same AutoCAD instead. The selected block ids are
        plain numbers, so they carry over.
        """
        import comtypes

        comtypes.CoInitialize()
        worker: AutocadPlotter | None = None
        try:
            worker = AutocadPlotter()
            worker.block_ids = list(self.block_ids)
            yield worker
        finally:
            worker = None  # release the proxies while COM is still initialised
            comtypes.CoUninitialize()

    def block_census(
        self,
        timeout: float = CENSUS_TIMEOUT,
        poll: float = POLL_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> dict[str, BlockCensus]:
        """What the drawing contains, per block name.

        The census comes from AutoCAD's LISP engine. Walking the block
        references over COM costs about 30 ms each — a few thousand inserts
        take minutes and freeze the dialog — while LISP answers in about a
        second because it never leaves the AutoCAD process.

        Returns an empty mapping if AutoCAD does not answer in *timeout*.
        """
        if self.doc is None:
            raise PlotError("No AutoCAD drawing is open.")
        self.doc.Activate()  # SendCommand only reaches the active document
        # A fresh name per call: AutoCAD can still hold the file from an earlier
        # run, and reusing the name made deleting it fail with WinError 32.
        stem = f"civiltools_blocks_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        folder = Path(tempfile.gettempdir())
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        # LISP reads a backslash inside a string as an escape, so hand it a
        # forward-slash path.
        lisp = _CENSUS_LISP.format(
            path=str(target).replace("\\", "/"),
            marker=str(marker).replace("\\", "/"),
        )
        self.doc.SendCommand(lisp + "\n")

        deadline = clock() + timeout
        while clock() < deadline and not marker.exists():
            sleep(poll)
        if not marker.exists():
            _unlink_quietly(target)
            return {}
        try:
            return read_census(target)
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def block_names_by_frequency(self) -> list[BlockCensus]:
        """The census, most-inserted first."""
        census = self.block_census()
        return sorted(census.values(), key=lambda info: (-info.count, info.name.lower()))

    def select_blocks_by_name(self, block_name: str) -> list[Any]:
        """Every insert of *block_name* in the current space."""
        sset = self._new_selection_set()
        try:
            filter_types = self._int_array([2, 0])
            filter_values = self._variant_array([block_name, "INSERT"])
            sset.Select(5, None, None, filter_types, filter_values)
            self.block_ids = [sset.Item(i).ObjectID for i in range(sset.Count)]
        finally:
            self._delete_selection_set(sset)
        return self.block_ids

    def select_blocks_on_screen(self) -> list[Any]:
        """Ask the user to pick blocks in AutoCAD."""
        from civiltools.dxf.autocad_reader import prompt_selection

        sset = prompt_selection(self.doc)
        try:
            self.block_ids = [
                sset.Item(i).ObjectID
                for i in range(sset.Count)
                if sset.Item(i).ObjectName == "AcDbBlockReference"
            ]
        finally:
            self._delete_selection_set(sset)
        return self.block_ids

    # ── plotting ────────────────────────────────────────────────────────
    def _block_bounds(self, block_id: Any) -> tuple[Any, Any]:
        """The block's two bounding-box corners, retrying a busy AutoCAD."""

        def read():
            block = self.doc.ObjectIdToObject(block_id)
            return block.GetBoundingBox()

        return com_retry(read)

    def bounding_boxes(self) -> dict[Any, tuple[float, float, float, float]]:
        boxes = {}
        for block_id in self.block_ids:
            min_point, max_point = self._block_bounds(block_id)
            boxes[block_id] = (
                float(min_point[0]),
                float(min_point[1]),
                float(max_point[0]),
                float(max_point[1]),
            )
        return boxes

    def plot_block(
        self,
        block_id: Any,
        pdf_path: Path,
        *,
        way: int = 2,
        config_name: str = DEFAULT_CONFIG,
        paper_size: str = DEFAULT_PAPER,
        orientation: str = DEFAULT_ORIENTATION,
        stylesheet: str = DEFAULT_STYLE,
        fallback: bool = True,
    ) -> int:
        """Plot one block's bounding box to *pdf_path* and wait for the file.

        Returns the plot method that actually produced the page. With
        *fallback*, a method that produces no page is retried with the other
        one before giving up — AutoCAD versions differ in which one works.
        """
        block = com_retry(lambda: self.doc.ObjectIdToObject(block_id))
        min_point, max_point = com_retry(block.GetBoundingBox)
        methods = [way, 2 if way == 1 else 1] if fallback else [way]
        errors: list[str] = []
        for method in methods:
            pdf_path = Path(pdf_path)
            if pdf_path.exists():
                pdf_path.unlink()
            try:
                self._send_plot(
                    method, min_point, max_point, pdf_path,
                    config_name, paper_size, orientation, stylesheet,
                )
            except Exception as exc:  # noqa: BLE001 - the next method may work
                errors.append(f"method {method}: {exc}")
                continue
            if wait_for_pdf(pdf_path, timeout=self.plot_timeout):
                return method
            errors.append(f"method {method}: no file was written")
        raise PlotError(
            f"AutoCAD did not write {Path(pdf_path).name} for block {block_id} "
            f"({'; '.join(errors)})."
        )

    def _send_plot(
        self, method, min_point, max_point, pdf_path,
        config_name, paper_size, orientation, stylesheet,
    ) -> None:
        if method == 1:
            self._plot_with_api(
                min_point, max_point, pdf_path,
                config_name, paper_size, orientation, stylesheet,
            )
            return
        com_retry(
            lambda: self.doc.SendCommand(
                plot_command(
                    min_point=(min_point[0], min_point[1]),
                    max_point=(max_point[0], max_point[1]),
                    pdf_path=pdf_path,
                    config_name=config_name,
                    paper_size=paper_size,
                    orientation=orientation,
                    stylesheet=stylesheet,
                )
            )
        )

    def _plot_with_api(
        self, min_point, max_point, pdf_path, config_name, paper_size,
        orientation, stylesheet,
    ) -> None:
        def apply():
            layout = self.doc.ActiveLayout
            layout.ConfigName = config_name
            layout.CanonicalMediaName = paper_size
            layout.PaperUnits = 1
            layout.UseStandardScale = False
            layout.SetCustomScale(1, 1)
            layout.CenterPlot = True
            layout.PlotRotation = 0 if orientation == "Landscape" else 1
            layout.StyleSheet = stylesheet
            layout.PlotType = 4
            layout.StandardScale = 0
            layout.SetWindowToPlot(
                _point_variant(min_point[0], min_point[1]),
                _point_variant(max_point[0], max_point[1]),
            )
            self.doc.Plot.PlotToFile(str(pdf_path))

        com_retry(apply)

    # ── the whole run ───────────────────────────────────────────────────
    def export(
        self,
        *,
        horizontal: str = "left",
        vertical: str = "up",
        prefer_dir: str = "vertical",
        remove_pdfs: bool = True,
        way: int = 2,
        config_name: str = DEFAULT_CONFIG,
        stylesheet: str = DEFAULT_STYLE,
        paper_size: str = DEFAULT_PAPER,
        orientation: str = DEFAULT_ORIENTATION,
        fallback: bool = True,
        progress: Callable[[int, int], None] | None = None,
    ) -> Path | None:
        """Plot every selected block in order and merge the pages.

        *progress* is called as ``progress(index, total)`` just before each
        sheet is plotted, so the caller can show which page is being produced.
        """
        if not self.block_ids:
            return None
        order = sort_blocks_by_position(
            self.bounding_boxes(), horizontal, vertical, prefer_dir
        )
        folder = self.drawing_path
        pages = numbered_pdf_paths(folder, len(order))

        previous_filedia = None
        try:
            try:
                previous_filedia = com_retry(lambda: self.doc.GetVariable("FILEDIA"))
            except Exception:
                previous_filedia = None
            com_retry(lambda: self.doc.SetVariable("FILEDIA", 0))
            for index, (block_id, page) in enumerate(zip(order, pages), start=1):
                if progress is not None:
                    progress(index, len(order))
                self.plot_block(
                    block_id, page,
                    way=way,
                    config_name=config_name,
                    paper_size=paper_size,
                    orientation=orientation,
                    stylesheet=stylesheet,
                    fallback=fallback,
                )
        finally:
            if previous_filedia is not None:
                try:
                    com_retry(lambda: self.doc.SetVariable("FILEDIA", previous_filedia))
                except Exception:
                    pass
            elif previous_filedia is None:
                try:
                    com_retry(lambda: self.doc.SetVariable("FILEDIA", 1))
                except Exception:
                    pass

        output = self.output_pdf_path()
        if output.exists():
            output.unlink()
        merge_pdfs(pages, output)
        if remove_pdfs:
            for page in pages:
                try:
                    page.unlink()
                except OSError:
                    continue
        return output

    # ── sheet numbering ─────────────────────────────────────────────────
    def block_containing(self, point: tuple[float, float]) -> Any | None:
        """The selected block whose bounding box contains *point*.

        When boxes overlap the smallest wins — a sheet inside a larger frame
        is the sheet the user meant. ``None`` means no selected block holds it.
        """
        x, y = float(point[0]), float(point[1])
        hits = [
            (block_id, box)
            for block_id, box in self.bounding_boxes().items()
            if box[0] <= x <= box[2] and box[1] <= y <= box[3]
        ]
        if not hits:
            return None
        block_id, _ = min(
            hits,
            key=lambda item: (item[1][2] - item[1][0]) * (item[1][3] - item[1][1]),
        )
        return block_id

    def attribute_offset_at(self, point: tuple[float, float]) -> tuple[float, float] | None:
        """*point* in the coordinates of the block that contains it.

        The attribute definition lives in the block definition, where a point
        is measured from the block base point: subtract the insert's base
        point, undo its rotation and divide out its scale. ``None`` when no
        selected block contains the point.
        """
        block_id = self.block_containing(point)
        if block_id is None:
            return None
        block = self.doc.ObjectIdToObject(block_id)
        origin = block.InsertionPoint
        rotation = float(getattr(block, "Rotation", 0.0) or 0.0)
        x_scale = float(getattr(block, "XScaleFactor", 1.0) or 1.0)
        y_scale = float(getattr(block, "YScaleFactor", 1.0) or 1.0)
        dx = float(point[0]) - float(origin[0])
        dy = float(point[1]) - float(origin[1])
        cos_r, sin_r = math.cos(rotation), math.sin(rotation)
        return (
            (dx * cos_r + dy * sin_r) / x_scale,
            (-dx * sin_r + dy * cos_r) / y_scale,
        )

    def pick_attribute_offset(
        self, prompt: str = "\nPick the sheet-number position: "
    ) -> tuple[float, float] | None:
        """Let the user click a point in AutoCAD; return it in block coordinates.

        The point is asked for in the drawing itself, so the user clicks where
        the number should appear on one of the selected sheets. Returns
        ``None`` if the pick is cancelled and raises :class:`PlotError` when
        the point falls outside every selected block.
        """
        self.doc.Activate()
        try:
            import ctypes

            ctypes.windll.user32.SetForegroundWindow(self.acad.HWND)
        except Exception:
            pass
        try:
            self.doc.Utility.Prompt(prompt)
            point = self.doc.Utility.GetPoint()
        except Exception:
            return None  # Enter or Esc cancels the pick
        if point is None:
            return None
        offset = self.attribute_offset_at((float(point[0]), float(point[1])))
        if offset is None:
            raise PlotError(
                "The picked point is not inside any of the selected blocks."
            )
        return offset

    def number_blocks(
        self,
        *,
        horizontal: str = "left",
        vertical: str = "up",
        prefer_dir: str = "vertical",
        attribute_tag: str = "SHEET_NO",
        reverse_digits: bool | None = None,
        pattern: str = DEFAULT_PATTERN,
        attribute_offset: tuple[float, float] | None = None,
    ) -> int:
        """Number every block 1..n in plot order, clearing the old numbers first.

        *pattern* is the text written into each block, with ``$NUMBER`` and
        ``$TOTALPAGE`` standing for the sheet's number and the sheet count; see
        ``render_sheet_label``. *reverse_digits* writes the digits backwards for
        text styles whose font renders right-to-left, where ``12`` would
        otherwise read as ``21``. ``None`` detects that per block from the
        attribute's text style.

        *attribute_offset* is the attribute definition's point in the block's
        own coordinates (measured from the block base point). ``None`` keeps
        the old behaviour: a new attribute goes to :data:`DEFAULT_ATTRIBUTE_OFFSET`
        and an attribute the block already has keeps its place. An explicit
        offset also moves an existing attribute definition there, so a point
        picked with :meth:`pick_attribute_offset` takes effect even when the
        attribute was created by an earlier run.

        Every selected block is cleared before numbering, so running the
        command twice cannot leave a stale number behind.

        A title block that has no *attribute_tag* gets one: the attribute
        definition is added to the block definition and ``ATTSYNC`` pushes it
        to the inserts, as the original did. The definition is touched once per
        block name and the value is written per insert, so sheets sharing a
        title block do not all end up with the same number.
        """
        offset = (
            DEFAULT_ATTRIBUTE_OFFSET if attribute_offset is None else attribute_offset
        )
        order = sort_blocks_by_position(
            self.bounding_boxes(), horizontal, vertical, prefer_dir
        )
        width = len(str(len(order)))
        positioned: set[str] = set()
        for index, block_id in enumerate(order, start=1):
            block = self.doc.ObjectIdToObject(block_id)
            attribute = self._find_attribute(block, attribute_tag)
            created = attribute is None
            if created:
                attribute = self._add_attribute(block, attribute_tag, offset)
                # The new definition is already at the requested point.
                positioned.add(block.Name)
            if attribute is None:
                raise PlotError(
                    f"Block {block.Name!r} has no {attribute_tag!r} attribute and "
                    "AutoCAD did not accept a new one. Add it in the block "
                    "editor first."
                )
            if attribute_offset is not None and block.Name not in positioned:
                positioned.add(block.Name)
                if self._move_attribute_definition(block.Name, attribute_tag, offset):
                    attribute = (
                        self._wait_for_attribute_at(block, attribute_tag, offset)
                        or attribute
                    )
            reverse = (
                self._is_rtl(attribute) if reverse_digits is None else reverse_digits
            )
            attribute.TextString = render_sheet_label(
                pattern, index, len(order), reverse, width
            )
            attribute.Update()
        return len(order)

    def _add_attribute(
        self,
        block: Any,
        attribute_tag: str,
        offset: tuple[float, float] = DEFAULT_ATTRIBUTE_OFFSET,
    ) -> Any:
        """Give *block* an *attribute_tag* attribute, then return it.

        The definition is edited once per block name: adding it per insert
        would add a definition for every sheet, and ``ATTSYNC`` resets the
        values of every insert of that block.
        """
        name = block.Name
        if name not in self._attributed_blocks:
            definition = self.doc.Blocks.Item(name)
            definition.AddAttribute(
                self._attribute_height(),
                0,  # acAttributeModeNormal: visible and editable
                f"{attribute_tag}:",
                _double_array((float(offset[0]), float(offset[1]), 0.0)),
                attribute_tag,
                "",
            )
            # _N keeps the values already written into the other inserts.
            self._attsync(name)
            self._attributed_blocks.add(name)
        return self._wait_for_attribute(block, attribute_tag)

    def _attsync(self, block_name: str) -> None:
        """Push the block's attribute definitions to all of its inserts.

        ``_N`` keeps the values already written into the other inserts.
        AutoLISP passes the name as one argument, so a block name with a space
        is not split across two prompts the way SendCommand text is, and
        ``_-ATTSYNC`` as a command string did not run at all.
        """
        self.doc.SendCommand(
            '(progn (command "_.ATTSYNC" "_N" '
            f"{_lisp_string(block_name)}) (princ))\n"
        )

    def _find_attribute_definition(self, block_name: str, attribute_tag: str) -> Any:
        """The ``AcDbAttributeDefinition`` *attribute_tag* inside the block definition."""
        from comtypes.client.dynamic import Dispatch

        definition = self.doc.Blocks.Item(block_name)
        count = int(getattr(definition, "Count", 0) or 0)
        for index in range(count):
            entity = Dispatch(definition.Item(index))
            if (
                getattr(entity, "EntityName", "") == "AcDbAttributeDefinition"
                and entity.TagString == attribute_tag
            ):
                return entity
        return None

    def _move_attribute_definition(
        self, block_name: str, attribute_tag: str, offset: tuple[float, float]
    ) -> bool:
        """Move the block's attribute definition to *offset* in block coordinates."""
        try:
            definition_attribute = self._find_attribute_definition(
                block_name, attribute_tag
            )
        except Exception:
            return False
        if definition_attribute is None:
            return False
        definition_attribute.InsertionPoint = _double_array(
            (float(offset[0]), float(offset[1]), 0.0)
        )
        self._attsync(block_name)
        return True

    @staticmethod
    def _offset_to_point(block, offset: tuple[float, float]) -> tuple[float, float]:
        """Where a block-coordinate *offset* lands in the drawing, for *block*."""
        origin = block.InsertionPoint
        rotation = float(getattr(block, "Rotation", 0.0) or 0.0)
        x_scale = float(getattr(block, "XScaleFactor", 1.0) or 1.0)
        y_scale = float(getattr(block, "YScaleFactor", 1.0) or 1.0)
        dx = float(offset[0]) * x_scale
        dy = float(offset[1]) * y_scale
        cos_r, sin_r = math.cos(rotation), math.sin(rotation)
        return (
            float(origin[0]) + dx * cos_r - dy * sin_r,
            float(origin[1]) + dx * sin_r + dy * cos_r,
        )

    def _wait_for_attribute_at(
        self,
        block: Any,
        attribute_tag: str,
        offset: tuple[float, float],
        timeout: float = ATTRIBUTE_SYNC_TIMEOUT,
        poll: float = POLL_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Any:
        """Wait for ``ATTSYNC`` to move the insert's attribute to *offset*."""
        expected = self._offset_to_point(block, offset)
        deadline = clock() + timeout
        attribute = None
        while True:
            attribute = self._find_attribute(block, attribute_tag)
            if attribute is not None:
                try:
                    point = attribute.InsertionPoint
                    if (
                        abs(float(point[0]) - expected[0]) <= 1e-3
                        and abs(float(point[1]) - expected[1]) <= 1e-3
                    ):
                        return attribute
                except Exception:
                    return attribute  # nothing to measure; keep this reference
            if clock() >= deadline:
                return attribute
            sleep(poll)

    def _attribute_height(self) -> float:
        """The drawing's own text height, so the new attribute looks native."""
        try:
            height = float(self.doc.GetVariable("TEXTSIZE"))
        except Exception:
            return 2.5
        return height if height > 0 else 2.5

    def _wait_for_attribute(
        self,
        block: Any,
        attribute_tag: str,
        timeout: float = ATTRIBUTE_SYNC_TIMEOUT,
        poll: float = POLL_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Any:
        """Wait for ``_-ATTSYNC`` to reach the insert, which it does asynchronously."""
        deadline = clock() + timeout
        while True:
            attribute = self._find_attribute(block, attribute_tag)
            if attribute is not None or clock() >= deadline:
                return attribute
            sleep(poll)

    def clear_numbers(self, *, attribute_tag: str = "SHEET_NO") -> int:
        """Blank *attribute_tag* on every selected block; return how many."""
        cleared = 0
        for block_id in self.block_ids:
            block = self.doc.ObjectIdToObject(block_id)
            if not block.HasAttributes:
                continue
            attribute = self._find_attribute(block, attribute_tag)
            if attribute is None:
                continue
            attribute.TextString = ""
            attribute.Update()
            cleared += 1
        return cleared

    @staticmethod
    def _attributes(block) -> list[Any]:
        """The attribute references of *block*, ready for property access.

        AutoCAD returns them as a SAFEARRAY of IDispatch, which comtypes
        unpacks into raw IDispatch pointers — no TagString, no TextString.
        The dynamic dispatcher wraps each pointer so it exposes properties;
        the test fakes are plain objects and pass through untouched.
        """
        if not getattr(block, "HasAttributes", True):
            return []
        from comtypes.client.dynamic import Dispatch

        return [Dispatch(attribute) for attribute in block.GetAttributes()]

    @staticmethod
    def _find_attribute(block, tag: str):
        for attribute in AutocadPlotter._attributes(block):
            if attribute.TagString == tag:
                return attribute
        return None

    def _is_rtl(self, attribute) -> bool:
        """Whether the attribute's text style draws its string right to left.

        A style with the Backwards generation flag set (``acTextFlagBackward``,
        bit 2) makes AutoCAD draw the whole string in reverse character order;
        that is how Persian SHX fonts such as ``naskhd.shx`` are normally used.
        A right-to-left font without the flag (TrueType Persian fonts) is
        recognised by its file name.
        """
        try:
            style = self.doc.TextStyles.Item(attribute.StyleName)
            flags = int(getattr(style, "GenerationFlags", 0) or 0)
            if flags & 2:
                return True
            font = str(style.FontFile or "")
        except Exception:
            return False
        return looks_rtl(font)

    # ── selection-set plumbing ──────────────────────────────────────────
    def _new_selection_set(self):
        name = "_CivilToolsPlot"
        self._delete_named(name)
        return self.doc.SelectionSets.Add(name)

    def _delete_selection_set(self, sset) -> None:
        try:
            sset.Delete()
        except Exception:
            pass

    def _delete_named(self, name: str) -> None:
        sets = self.doc.SelectionSets
        for index in range(sets.Count):
            if sets.Item(index).Name == name:
                sets.Item(index).Delete()
                return

    @staticmethod
    def _int_array(values: list[int]):
        """A ``SAFEARRAY`` of ``short`` — the type an AutoCAD filter expects.

        Built with comtypes, the library ``get_autocad_app`` connects with. A
        win32com ``VARIANT`` cannot be passed to a comtypes object at all
        ("Cannot put win32com.client.VARIANT ... in VARIANT").
        """
        from ctypes import c_short

        from comtypes.safearray import _midlSAFEARRAY

        return _midlSAFEARRAY(c_short).create(list(values))

    @staticmethod
    def _variant_array(values: list[str]):
        """A ``SAFEARRAY`` of ``VARIANT`` holding strings.

        The values must be plain ``str``: comtypes wraps them itself. Passing
        ready-made ``VARIANT(VT_BSTR, ...)`` objects produces empty variants,
        and AutoCAD then matches nothing while reporting no error.
        """
        from comtypes.automation import VARIANT
        from comtypes.safearray import _midlSAFEARRAY

        return _midlSAFEARRAY(VARIANT).create(list(values))
