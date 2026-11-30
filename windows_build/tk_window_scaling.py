"""Scale Tk window sizes to the user's display (small laptops → shrink, large monitors → grow).

Call sites pass "design" pixel sizes intended for a 1920×1080-class monitor. This module
scales proportionally to the available screen, clamps so the window fits within a margin
(taskbars / chrome), and centers the window.
"""
from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, List, Optional, Tuple

# Layout baseline matching typical design assumptions in this repo.
REF_SCREEN_W = 1920
REF_SCREEN_H = 1080
# Leave a margin so controls stay on-screen (title bar, panels, taskbars).
MARGIN_FRAC = 0.06
# Readability floor / cap so scaling stays reasonable on extremes.
MIN_SCALE = 0.52
MAX_SCALE = 1.35


def usable_screen_bounds(widget: tk.Misc) -> Tuple[int, int]:
    top = widget.winfo_toplevel()
    top.update_idletasks()
    sw = max(int(top.winfo_screenwidth()), 640)
    sh = max(int(top.winfo_screenheight()), 480)
    mx = max(320, int(sw * (1.0 - MARGIN_FRAC)))
    my = max(240, int(sh * (1.0 - MARGIN_FRAC)))
    return mx, my


def scale_factor(widget: tk.Misc) -> float:
    mx, my = usable_screen_bounds(widget)
    raw = min(mx / REF_SCREEN_W, my / REF_SCREEN_H)
    return max(MIN_SCALE, min(MAX_SCALE, raw))


def scaled_dimensions(widget: tk.Misc, base_w: int, base_h: int) -> Tuple[int, int, float]:
    """Scale width and height independently against usable screen.

    Using a single ``min(w_scale, h_scale)`` for both axes over-shrinks height on
    taller aspect ratios (e.g. 3:2 laptops / HiDPI logical sizes) and clips fixed
    dialogs. Width and height each track their own axis; ``s`` remains the
    conservative min for wraplength callers.
    """
    mx, my = usable_screen_bounds(widget)
    sx = max(MIN_SCALE, min(MAX_SCALE, mx / REF_SCREEN_W))
    sy = max(MIN_SCALE, min(MAX_SCALE, my / REF_SCREEN_H))
    w = int(round(base_w * sx))
    h = int(round(base_h * sy))
    w = max(320, min(w, mx))
    h = max(240, min(h, my))
    return w, h, min(sx, sy)


def _place_center(widget: tk.Misc, w: int, h: int) -> None:
    top = widget.winfo_toplevel()
    sw = max(int(top.winfo_screenwidth()), w)
    sh = max(int(top.winfo_screenheight()), h)
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2)
    widget.geometry(f"{w}x{h}+{x}+{y}")


def apply_fixed_size_window(win: tk.Wm, base_w: int, base_h: int) -> float:
    """Fixed-size dialogs (resizable False). Returns scale for wraplength etc."""
    win.update_idletasks()
    w, h, s = scaled_dimensions(win, base_w, base_h)
    _place_center(win, w, h)
    try:
        win.minsize(w, h)
        win.maxsize(w, h)
    except tk.TclError:
        pass
    ensure_window_stacking(win)
    return s


def apply_resizable_window(win: tk.Wm, base_w: int, base_h: int, base_minsize: Tuple[int, int]) -> float:
    """Resizable main windows; initial geometry scaled; minsize scaled (clamped)."""
    win.update_idletasks()
    w, h, s = scaled_dimensions(win, base_w, base_h)
    _place_center(win, w, h)
    mw = int(round(base_minsize[0] * s))
    mh = int(round(base_minsize[1] * s))
    mw = max(280, min(mw, w))
    mh = max(200, min(mh, h))
    try:
        win.minsize(mw, mh)
    except tk.TclError:
        pass
    ensure_window_stacking(win)
    return s


def refit_toplevel_geometry(win: tk.Wm, base_w: int, base_h: int) -> float:
    """
    After children are packed: set size to max(design-at-scale, Tk's requested size),
    capped to usable screen, then re-center. Use so text wraps and lists lay out before
    the first paint at a resolution-aware size.
    """
    win.update_idletasks()
    mx, my = usable_screen_bounds(win)
    sx = max(MIN_SCALE, min(MAX_SCALE, mx / REF_SCREEN_W))
    sy = max(MIN_SCALE, min(MAX_SCALE, my / REF_SCREEN_H))
    w_ds = max(320, min(int(round(base_w * sx)), mx))
    h_ds = max(240, min(int(round(base_h * sy)), my))
    try:
        reqw = int(win.winfo_reqwidth())
        reqh = int(win.winfo_reqheight())
    except tk.TclError:
        reqw, reqh = w_ds, h_ds
    w = min(max(reqw, w_ds), mx)
    h = min(max(reqh, h_ds), my)
    _place_center(win, w, h)
    return min(sx, sy)


def scaled_int(base_px: int, scale: float) -> int:
    return max(80, int(round(base_px * scale)))


def scaled_gap_px(base_px: int, scale: float, *, lo: int = 4, hi: int = 48) -> int:
    """Scale margins and small vertical gaps. ``scaled_int`` floors at 80px for readability on
    wrap widths; do not use that floor between UI sections or indents look absurd."""
    return max(lo, min(hi, int(round(base_px * scale))))


def pack_vertical_scroll_area(parent: tk.Misc) -> tk.Frame:
    """
    Pack a ``Canvas`` + vertical ``Scrollbar`` into ``parent`` (fills ``parent``),
    and return an ``inner`` ``Frame`` to hold scrollable children. Width tracks the canvas.

    Use on small displays (e.g. 1024×768) so long checkbox lists stay reachable.
    """
    holder = tk.Frame(parent)
    holder.pack(fill=tk.BOTH, expand=True)
    canvas = tk.Canvas(holder, highlightthickness=0)
    vsb = tk.Scrollbar(holder, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas)
    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

    def _on_inner_configure(_event: object) -> None:
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _on_canvas_configure(event: tk.Event) -> None:
        try:
            canvas.itemconfigure(win_id, width=event.width)
        except tk.TclError:
            pass

    inner.bind("<Configure>", _on_inner_configure)
    canvas.bind("<Configure>", _on_canvas_configure)
    canvas.configure(yscrollcommand=vsb.set)

    def _wheel_mousewheel(event: tk.Event) -> str | None:
        if getattr(event, "num", None) == 5:
            canvas.yview_scroll(1, "units")
        elif getattr(event, "num", None) == 4:
            canvas.yview_scroll(-1, "units")
        elif getattr(event, "delta", 0):
            canvas.yview_scroll(int(-1 * event.delta / 120), "units")
        return "break"

    for w in (canvas, inner):
        w.bind("<MouseWheel>", _wheel_mousewheel)
        w.bind("<Button-4>", _wheel_mousewheel)
        w.bind("<Button-5>", _wheel_mousewheel)

    vsb.pack(side=tk.RIGHT, fill=tk.Y)
    canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    return inner


def pack_vertical_scroll_area_when_needed(
    parent: tk.Misc,
    *,
    on_inner_layout: Optional[Callable[[], None]] = None,
) -> tk.Frame:
    """
    Like ``pack_vertical_scroll_area``, but the vertical scrollbar is only gridded when
    the inner content is taller than the canvas. When everything fits, no scrollbar is shown.

    The ``<Configure>`` handlers here must never call ``update_idletasks()``. That flushes Tk's
    geometry queue synchronously and re-delivers the very ``<Configure>`` being handled, so an
    ``on_inner_layout`` callback that resizes widgets (re-wrapping labels, say) recurses without
    bound — the window paints black and stops responding. Measure from current geometry instead
    and coalesce all follow-up work onto a single idle callback.
    """
    holder = tk.Frame(parent)
    holder.pack(fill=tk.BOTH, expand=True)
    holder.grid_columnconfigure(0, weight=1)
    holder.grid_rowconfigure(0, weight=1)

    canvas = tk.Canvas(holder, highlightthickness=0)
    vsb = tk.Scrollbar(holder, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas)
    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
    scroll_active: List[bool] = [False]
    sync_pending: List[bool] = [False]
    in_layout: List[bool] = [False]

    def _schedule_sync(delay_ms: int = 0) -> None:
        """Queue one _sync_vsb pass; extra requests while it is pending are dropped."""
        if sync_pending[0]:
            return
        sync_pending[0] = True
        try:
            if delay_ms > 0:
                canvas.after(delay_ms, _sync_vsb)
            else:
                canvas.after_idle(_sync_vsb)
        except tk.TclError:
            sync_pending[0] = False

    def _sync_vsb() -> None:
        sync_pending[0] = False
        try:
            ch = int(canvas.winfo_height())
        except tk.TclError:
            return
        if ch <= 1:
            # Canvas not mapped yet. Retry on a timer, not after_idle: an idle callback that
            # re-arms itself starves the event loop while the window is still coming up.
            _schedule_sync(50)
            return
        try:
            ih = int(inner.winfo_reqheight())
        except tk.TclError:
            ih = 0
        bbox = canvas.bbox("all")
        if bbox is not None:
            y1, y2 = int(bbox[1]), int(bbox[3])
            ih = max(ih, y2 - y1)
        canvas.configure(scrollregion=bbox if bbox else (0, 0, 0, 0))
        content_h = ih
        # Hysteresis: gridding the scrollbar narrows the canvas, which re-wraps text and changes
        # the content height. Without a dead band the bar can flap on and off indefinitely.
        need = content_h > (ch - 8) if scroll_active[0] else content_h > (ch + 2)
        scroll_active[0] = need
        if need:
            vsb.grid(row=0, column=1, sticky="ns")
        else:
            vsb.grid_remove()
            canvas.yview_moveto(0)
        canvas.configure(yscrollcommand=vsb.set)

    def _on_inner_configure(_event: object) -> None:
        # on_inner_layout resizes children, which re-fires this event; ignore the nested pass.
        if in_layout[0]:
            return
        in_layout[0] = True
        try:
            if on_inner_layout is not None:
                on_inner_layout()
        finally:
            in_layout[0] = False
        _schedule_sync()

    def _on_canvas_configure(event: tk.Event) -> None:
        try:
            w = int(event.width)
            if w > 8:
                canvas.itemconfigure(win_id, width=w)
        except tk.TclError:
            pass
        _schedule_sync()

    inner.bind("<Configure>", _on_inner_configure)
    canvas.bind("<Configure>", _on_canvas_configure)
    canvas.configure(yscrollcommand=vsb.set)

    def _wheel_mousewheel(event: tk.Event) -> str | None:
        if scroll_active[0]:
            if getattr(event, "num", None) == 5:
                canvas.yview_scroll(1, "units")
            elif getattr(event, "num", None) == 4:
                canvas.yview_scroll(-1, "units")
            elif getattr(event, "delta", 0):
                canvas.yview_scroll(int(-1 * event.delta / 120), "units")
        return "break"

    for wdg in (canvas, inner):
        wdg.bind("<MouseWheel>", _wheel_mousewheel)
        wdg.bind("<Button-4>", _wheel_mousewheel)
        wdg.bind("<Button-5>", _wheel_mousewheel)

    canvas.grid(row=0, column=0, sticky="nsew")
    try:
        vsb.grid_remove()
    except tk.TclError:
        pass

    _schedule_sync()
    return inner


def ensure_window_stacking(
    win: tk.Misc,
    *,
    above: Optional[tk.Misc] = None,
    persistent_topmost: bool = False,
) -> None:
    """Keep a window reliably in front on Linux/X11 WMs.

    Many compositors (GNOME/Mutter, KDE/KWin) honor ``-topmost`` only after the window
    is fully mapped, which can take several frames.  We pulse ``-topmost True`` + ``lift``
    every 100 ms for 3 seconds so the window lands in front regardless of WM timing.
    After the pulse period the flag is cleared (unless ``persistent_topmost=True``).
    """
    try:
        top = win.winfo_toplevel()
    except tk.TclError:
        return

    if sys.platform == "win32":
        # Linux-style topmost/focus_force pulses flash windows and can require
        # multiple clicks to dismiss modal dialogs on Windows.
        try:
            if above is not None:
                top.lift(above)
            else:
                top.lift()
        except tk.TclError:
            pass
        return

    # Track pulse timers per toplevel so stale callbacks do not survive teardown.
    registry = getattr(top, "_atak_nudge_after_ids", None)
    if registry is None:
        registry = []
        setattr(top, "_atak_nudge_after_ids", registry)

        def _clear_nudges_on_destroy(_evt: object = None) -> None:
            ids = getattr(top, "_atak_nudge_after_ids", [])
            for aid in list(ids):
                try:
                    top.after_cancel(aid)
                except (tk.TclError, ValueError):
                    pass
            ids.clear()

        try:
            top.bind("<Destroy>", _clear_nudges_on_destroy, add="+")
        except tk.TclError:
            pass
    else:
        for aid in list(registry):
            try:
                top.after_cancel(aid)
            except (tk.TclError, ValueError):
                pass
        registry.clear()

    _PULSE_INTERVAL_MS = 100
    _PULSE_DURATION_MS = 3000
    _pulses = [0]

    def _pulse() -> None:
        try:
            if above is not None:
                try:
                    top.lift(above)
                except tk.TclError:
                    top.lift()
            else:
                top.lift()
            top.attributes("-topmost", True)
            top.focus_force()
        except tk.TclError:
            return

        _pulses[0] += _PULSE_INTERVAL_MS
        if persistent_topmost or _pulses[0] < _PULSE_DURATION_MS:
            aid = top.after(_PULSE_INTERVAL_MS, _pulse)
            registry.append(aid)
        else:
            try:
                top.attributes("-topmost", False)
            except tk.TclError:
                pass

    _pulse()


def cancel_all_scheduled_after(w: tk.Misc) -> None:
    """Cancel every pending ``after`` timer on this Tk interpreter.

    Windows :func:`ensure_window_stacking` schedules many short ``after`` pulses; destroying
    the parent window while those are still pending can trigger
    ``Tcl_AsyncDelete: async handler deleted by the wrong thread``.
    """
    try:
        raw = w.tk.call("after", "info")
    except tk.TclError:
        return
    if not raw:
        return
    for aid in w.tk.splitlist(raw):
        try:
            w.after_cancel(aid)
        except (tk.TclError, ValueError):
            pass
