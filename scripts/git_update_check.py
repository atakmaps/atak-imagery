"""
Optional update checks for ATAK Imagery Pipeline.

Two modes:
  run_startup_git_update_check   — git clone only; fetches origin/main and offers to pull + restart.
  run_startup_release_update_check — zip installs and frozen Windows EXEs; hits GitHub releases API
                                     and offers update (in-place script refresh or installer download).

Restart after git update uses os.execv with the same interpreter and argv.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

GITHUB_REPO = "atakmaps/atak-imagery"
_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"


def _center_window(win: object) -> None:
    """Center a Tk window on the screen."""
    try:
        win.update_idletasks()  # type: ignore[attr-defined]
        w = win.winfo_width()  # type: ignore[attr-defined]
        h = win.winfo_height()  # type: ignore[attr-defined]
        sw = win.winfo_screenwidth()  # type: ignore[attr-defined]
        sh = win.winfo_screenheight()  # type: ignore[attr-defined]
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        win.geometry(f"+{x}+{y}")  # type: ignore[attr-defined]
    except Exception:
        pass


def _map_offscreen_root(root: object) -> None:
    """Map a 1×1 off-screen root so child dialogs appear without a blank Tk window.

    Fully ``withdraw()``-n roots make ``Toplevel`` / messagebox children invisible on
    several Linux WMs (Cinnamon, Mutter). A normal ``deiconify()`` flashes an empty
    ``tk`` window. Off-screen + ``overrideredirect`` avoids both failure modes.
    """
    try:
        root.overrideredirect(True)  # type: ignore[attr-defined]
        root.geometry("1x1+-5000+-5000")  # type: ignore[attr-defined]
        root.deiconify()  # type: ignore[attr-defined]
        root.update_idletasks()  # type: ignore[attr-defined]
        try:
            root.attributes("-alpha", 0.0)  # type: ignore[attr-defined]
        except Exception:
            pass
        try:
            root.lower()  # type: ignore[attr-defined]
        except Exception:
            pass
    except Exception:
        try:
            root.withdraw()  # type: ignore[attr-defined]
        except Exception:
            pass


def install_tk_destroy_guard() -> None:
    """Make ``Misc.destroy`` tolerate Tcl commands that were already deleted.

    ``cancel_all_scheduled_after(root)`` cancels ``after`` timers that child widgets
    scheduled, which deletes their Tcl commands. The child's own ``destroy()`` then fails
    with ``TclError: can't delete Tcl command`` *before* Tk resets ``tkinter._default_root``.
    The closed window stays the default root, so every later dialog binds its
    ``StringVar``s to a dead interpreter: fields show text but read back empty (radius
    choice reads as "state", MGRS reads as blank). Skipping already-deleted commands
    keeps destroy complete.
    """
    import tkinter as tk

    if getattr(tk.Misc.destroy, "_atak_guarded", False):
        return

    def destroy(self) -> None:  # type: ignore[no-untyped-def]
        cmds = self._tclCommands
        if cmds is not None:
            for name in list(cmds):
                try:
                    self.tk.deletecommand(name)
                except tk.TclError:
                    pass
            self._tclCommands = None

    destroy._atak_guarded = True  # type: ignore[attr-defined]
    tk.Misc.destroy = destroy  # type: ignore[assignment]


install_tk_destroy_guard()


def _safe_destroy_tk(root: object) -> None:
    """Cancel pending after handlers before destroy (avoids Tcl_AsyncDelete on Linux)."""
    try:
        from tk_window_scaling import cancel_all_scheduled_after

        cancel_all_scheduled_after(root)  # type: ignore[arg-type]
    except Exception:
        pass
    try:
        root.destroy()  # type: ignore[union-attr]
    except Exception:
        pass


def _strip_md_inline(text: str) -> str:
    """Remove light markdown emphasis/code markers for plain UI text."""
    s = text.strip()
    s = s.replace("**", "").replace("__", "").replace("`", "")
    return " ".join(s.split())


def release_notes_bullets(release_body: str, *, max_items: int = 8) -> List[str]:
    """
    Turn a GitHub release body into a short bullet list for the update dialog.

    Drops install how-to sections (Linux / Windows) and markdown headings so the
    prompt stays compact on 3:2 and other small displays.
    """
    if not (release_body or "").strip():
        return []

    bullets: List[str] = []
    in_skip_section = False
    for raw in release_body.splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = ""
        if line.startswith("#"):
            heading = line.lstrip("#").strip().lower()
            if heading.startswith("linux install") or heading.startswith("windows install"):
                in_skip_section = True
                continue
            # Other headings (Highlights, etc.) — resume collecting, do not show heading text.
            in_skip_section = False
            continue
        if in_skip_section:
            continue
        if line.startswith(("- ", "* ", "• ")):
            item = _strip_md_inline(line[2:])
            if item:
                bullets.append(item)
            continue
        # Ignore non-bullet prose outside skipped sections (keeps dialog short).

    if not bullets:
        # Fallback: first non-empty, non-heading lines as plain bullets.
        for raw in release_body.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                heading = line.lstrip("#").strip().lower() if line.startswith("#") else ""
                if heading.startswith("linux install") or heading.startswith("windows install"):
                    break
                continue
            if line.startswith(("- ", "* ", "• ")):
                line = line[2:]
            item = _strip_md_inline(line)
            if item:
                bullets.append(item)
            if len(bullets) >= max_items:
                break

    return bullets[:max_items]


def ask_update_available(
    parent: object,
    *,
    app_title: str,
    local_version: str,
    remote_version: str,
    release_body: str,
    question: str,
) -> bool:
    """Landscape update prompt: normal font, bulleted changes, Yes/No. No install how-to."""
    import tkinter as tk

    from tk_window_scaling import apply_resizable_window, ensure_window_stacking, refit_toplevel_geometry

    result = {"ok": False}
    # Parent must be mapped (even off-screen) or this dialog never appears on Linux WMs.
    _map_offscreen_root(parent)
    dlg = tk.Toplevel(parent)  # type: ignore[arg-type]
    dlg.title(app_title)
    dlg.configure(cursor="arrow")
    try:
        if bool(parent.winfo_viewable()):  # type: ignore[attr-defined]
            dlg.transient(parent)  # type: ignore[arg-type]
    except Exception:
        pass

    outer = tk.Frame(dlg, padx=16, pady=14)
    outer.pack(fill="both", expand=True)

    tk.Label(
        outer,
        text=f"Version {remote_version} is available (you are running {local_version}).",
        justify="left",
        anchor="w",
        font=("TkDefaultFont", 10),
    ).pack(anchor="w", fill="x")

    bullets = release_notes_bullets(release_body)
    if bullets:
        tk.Label(
            outer,
            text="Changes:",
            justify="left",
            anchor="w",
            font=("TkDefaultFont", 10),
        ).pack(anchor="w", fill="x", pady=(10, 2))
        changes = "\n".join(f"• {b}" for b in bullets)
        changes_lbl = tk.Label(
            outer,
            text=changes,
            justify="left",
            anchor="nw",
            font=("TkDefaultFont", 10),
            wraplength=520,
        )
        changes_lbl.pack(anchor="w", fill="both", expand=True)

        def _sync_wrap(_evt: object = None) -> None:
            try:
                w = int(dlg.winfo_width())
            except tk.TclError:
                return
            if w > 80:
                changes_lbl.configure(wraplength=max(200, w - 48))

        dlg.bind("<Configure>", lambda e: _sync_wrap())
    else:
        tk.Label(outer, text="", font=("TkDefaultFont", 10)).pack()

    tk.Label(
        outer,
        text=question,
        justify="left",
        anchor="w",
        font=("TkDefaultFont", 10),
    ).pack(anchor="w", fill="x", pady=(12, 0))

    btns = tk.Frame(outer)
    btns.pack(fill="x", pady=(14, 0))

    def on_no() -> None:
        result["ok"] = False
        dlg.destroy()

    def on_yes() -> None:
        result["ok"] = True
        dlg.destroy()

    tk.Button(btns, text="No", width=10, command=on_no).pack(side="right", padx=(6, 0))
    tk.Button(btns, text="Yes", width=10, command=on_yes).pack(side="right")

    dlg.protocol("WM_DELETE_WINDOW", on_no)
    apply_resizable_window(dlg, 640, 320, (480, 220))
    refit_toplevel_geometry(dlg, 640, 320)
    ensure_window_stacking(dlg)
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    dlg.wait_window()
    return bool(result["ok"])


def show_notice(parent: object, app_title: str, message: str, *, error: bool = False) -> None:
    """OK-only notice in the same normal font and centered placement as the update prompt.

    Replaces ``messagebox.showinfo`` / ``showerror``, which Tk draws in a different font
    and (on Linux) at the top-left of the screen.
    """
    import tkinter as tk

    if parent is None:
        from tkinter import messagebox

        (messagebox.showerror if error else messagebox.showinfo)(app_title, message)
        return

    from tk_window_scaling import apply_resizable_window, ensure_window_stacking, refit_toplevel_geometry

    _map_offscreen_root(parent)
    dlg = tk.Toplevel(parent)  # type: ignore[arg-type]
    dlg.title(app_title)
    dlg.configure(cursor="arrow")
    try:
        if bool(parent.winfo_viewable()):  # type: ignore[attr-defined]
            dlg.transient(parent)  # type: ignore[arg-type]
    except Exception:
        pass

    outer = tk.Frame(dlg, padx=16, pady=14)
    outer.pack(fill="both", expand=True)
    msg_lbl = tk.Label(
        outer,
        text=message,
        justify="left",
        anchor="nw",
        font=("TkDefaultFont", 10),
        fg="#a00000" if error else "black",
        wraplength=520,
    )
    msg_lbl.pack(anchor="w", fill="both", expand=True)

    def _sync_wrap(_evt: object = None) -> None:
        try:
            w = int(dlg.winfo_width())
        except tk.TclError:
            return
        if w > 80:
            msg_lbl.configure(wraplength=max(200, w - 48))

    dlg.bind("<Configure>", lambda e: _sync_wrap())

    btns = tk.Frame(outer)
    btns.pack(fill="x", pady=(14, 0))
    ok_btn = tk.Button(btns, text="OK", width=10, command=dlg.destroy)
    ok_btn.pack(side="right")
    dlg.bind("<Return>", lambda e: dlg.destroy())
    dlg.bind("<Escape>", lambda e: dlg.destroy())
    dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)

    apply_resizable_window(dlg, 640, 150, (420, 120))
    refit_toplevel_geometry(dlg, 640, 150)
    ensure_window_stacking(dlg)
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    try:
        ok_btn.focus_set()
    except tk.TclError:
        pass
    dlg.wait_window()


_PLUGIN_ASSET_TAG_KEYS = (
    "ATAK_ADDON_PLUGIN_RELEASE_TAG",
    "ATAK_PROTECTED_IMPORT_RELEASE_TAG",
)


def sync_plugin_asset_tags(repo_root: Path) -> None:
    """Point deploy.env plugin-asset tags at this install's VERSION.

    install_linux.sh already rewrites these two keys to v<VERSION>-plugin-assets.
    The in-app updater replaces scripts and VERSION and used to leave deploy.env
    on the previous tag, which 404s after that plugin-assets release is renamed.
    """
    version = read_version_file(repo_root).strip().lstrip("v")
    if not version or version == "unknown":
        return
    tag = f"v{version}-plugin-assets"
    # The desktop launcher exports deploy.env before Python starts, and the
    # in-app update restarts with that same environment. Rewriting the file is
    # not enough: the process would keep the previous tag and the plugin list
    # would stay empty.
    for key in _PLUGIN_ASSET_TAG_KEYS:
        os.environ[key] = tag
    for name in ("deploy.env", "deploy.env.example"):
        path = repo_root / name
        if not path.is_file():
            continue
        try:
            original = path.read_text(encoding="utf-8")
        except OSError:
            continue
        lines = original.splitlines()
        seen = set()
        changed = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key = stripped.split("=", 1)[0].strip()
            if key not in _PLUGIN_ASSET_TAG_KEYS:
                continue
            seen.add(key)
            replacement = f"{key}={tag}"
            if line != replacement:
                lines[i] = replacement
                changed = True
        missing = [key for key in _PLUGIN_ASSET_TAG_KEYS if key not in seen]
        if missing and name == "deploy.env":
            if lines and lines[-1].strip():
                lines.append("")
            for key in missing:
                lines.append(f"{key}={tag}")
            changed = True
        if not changed:
            continue
        text = "\n".join(lines)
        if original.endswith("\n"):
            text += "\n"
        try:
            path.write_text(text, encoding="utf-8")
        except OSError:
            continue


def read_version_file(repo_root: Path) -> str:
    vf = repo_root / "VERSION"
    if vf.is_file():
        line = vf.read_text(encoding="utf-8").strip().splitlines()
        return (line[0] if line else "").strip() or "unknown"
    return "unknown"


def installed_app_root(*, script_path: Path, is_frozen: bool) -> Path:
    """Root directory that holds VERSION for this install (zip, git, or frozen EXE)."""
    if is_frozen:
        return Path(sys.executable).resolve().parent
    repo_root = find_repo_root(script_path.parent)
    if repo_root is not None:
        return repo_root
    return script_path.parent.parent


def read_installed_version(*, script_path: Path, is_frozen: bool) -> str:
    """Read VERSION from the installed app tree (EXE dir for PyInstaller one-file builds)."""
    version = read_version_file(installed_app_root(script_path=script_path, is_frozen=is_frozen))
    if version != "unknown":
        return version
    if is_frozen:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return read_version_file(Path(meipass))
    return "unknown"


def format_installed_version_label(*, script_path: Path) -> str:
    """Human-readable install version for welcome screens (empty when unknown)."""
    version = read_installed_version(
        script_path=script_path,
        is_frozen=bool(getattr(sys, "frozen", False)),
    )
    return f"Version {version}" if version != "unknown" else ""


def find_repo_root(start: Path) -> Optional[Path]:
    p = start.resolve()
    for _ in range(16):
        if (p / ".git").is_dir():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def _run_git(repo: Path, *args: str, timeout: float = 180) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", "git not found on PATH"
    except subprocess.TimeoutExpired:
        return 124, "", "git timed out"
    except OSError as e:
        return 1, "", str(e)


class _GitUpdateState:
    __slots__ = ("done", "error", "update_available", "remote_version", "changelog", "behind")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.error: Optional[str] = None
        self.update_available = False
        self.remote_version = ""
        self.changelog: List[str] = []
        self.behind = 0


def _worker_fetch_and_compare(repo_root: Path, state: _GitUpdateState) -> None:
    try:
        code, _, err = _run_git(repo_root, "fetch", "origin", "main", timeout=180)
        if code != 0:
            state.error = err or "git fetch failed"
            return

        code, behind_txt, err = _run_git(repo_root, "rev-list", "--count", "HEAD..origin/main")
        if code != 0:
            state.error = err or "could not compare to origin/main"
            return
        try:
            n = int(behind_txt.strip())
        except ValueError:
            state.error = "unexpected git rev-list output"
            return
        if n <= 0:
            return

        state.update_available = True
        state.behind = n

        code, rv, _ = _run_git(repo_root, "show", "origin/main:VERSION", timeout=30)
        if code == 0 and rv.strip():
            state.remote_version = rv.strip().splitlines()[0].strip()
        else:
            code, tag, _ = _run_git(repo_root, "describe", "origin/main", "--tags", "--always", timeout=30)
            state.remote_version = tag.strip() if code == 0 else read_version_file(repo_root)

        code, log_out, _ = _run_git(
            repo_root,
            "log",
            "HEAD..origin/main",
            "--pretty=format:%s",
            "--no-decorate",
            "-n",
            "25",
            timeout=30,
        )
        state.changelog = [ln.strip() for ln in (log_out or "").splitlines() if ln.strip()]
    finally:
        state.done.set()


def _git_status_dirty(repo: Path) -> bool:
    code, out, _ = _run_git(repo, "status", "--porcelain", timeout=30)
    return code == 0 and bool(out.strip())


def _perform_update_and_restart(repo_root: Path, app_title: str, parent: Optional[object] = None) -> None:
    from tkinter import messagebox

    from tk_window_scaling import ensure_window_stacking, cancel_all_scheduled_after

    def _prep() -> None:
        if parent is not None:
            ensure_window_stacking(parent)  # type: ignore[arg-type]
            try:
                parent.update_idletasks()  # type: ignore[attr-defined]
            except Exception:
                pass

    if _git_status_dirty(repo_root):
        code, _, err = _run_git(repo_root, "stash", "push", "-u", "-m", "atak-pipeline auto-update", timeout=120)
        if code != 0:
            _prep()
            show_notice(parent, app_title, f"Could not stash local changes:\n{err or 'git stash failed'}", error=True)
            return

    code, _, err = _run_git(repo_root, "checkout", "main", timeout=60)
    if code != 0:
        code, _, err2 = _run_git(repo_root, "checkout", "-b", "main", "origin/main", timeout=60)
        if code != 0:
            _prep()
            show_notice(parent, app_title, f"Could not checkout main:\n{err or err2 or 'git checkout failed'}", error=True)
            return

    code, _, err = _run_git(repo_root, "pull", "origin", "main", "--ff-only", timeout=180)
    if code != 0:
        _prep()
        show_notice(parent, app_title, f"Could not fast-forward main.\nResolve manually in:\n{repo_root}\n\n{err or 'git pull failed'}", error=True)
        return

    sync_plugin_asset_tags(repo_root)
    _prep()
    show_notice(parent, app_title, "Update complete. The application will restart.")
    os.execv(sys.executable, [sys.executable, *sys.argv])


def run_startup_git_update_check(*, app_title: str, script_path: Path) -> None:
    """
    Call from main() before showing primary UI. May never return if user updates (os.execv).
    """
    if getattr(sys, "frozen", False):
        return

    repo_root = find_repo_root(script_path.parent)
    if repo_root is None:
        return

    state = _GitUpdateState()
    threading.Thread(target=_worker_fetch_and_compare, args=(repo_root, state), daemon=True).start()

    import tkinter as tk
    from tkinter import messagebox, ttk

    from tk_window_scaling import ensure_window_stacking, cancel_all_scheduled_after

    root = tk.Tk()
    root.title(app_title)
    root.withdraw()

    progress: Optional[tk.Toplevel] = None
    progress_timer: Optional[str] = None

    def show_progress() -> None:
        nonlocal progress
        if state.done.is_set() or progress is not None:
            return
        progress = tk.Toplevel(root)
        progress.title(app_title)
        progress.resizable(False, False)
        progress.transient(root)
        frm = tk.Frame(progress, padx=16, pady=12)
        frm.pack()
        tk.Label(frm, text="Checking for updates…").pack(anchor="w")
        bar = ttk.Progressbar(frm, mode="indeterminate", length=280)
        bar.pack(pady=(8, 0))
        bar.start(12)
        progress.update_idletasks()
        _center_window(progress)
        ensure_window_stacking(progress)

    progress_timer = root.after(2000, show_progress)

    def finish() -> None:
        nonlocal progress
        if progress_timer is not None:
            try:
                root.after_cancel(progress_timer)
            except tk.TclError:
                pass
        if progress is not None:
            try:
                progress.destroy()
            except tk.TclError:
                pass
            progress = None

        if state.error:
            _safe_destroy_tk(root)
            return

        if not state.update_available:
            _safe_destroy_tk(root)
            return

        local_v = read_version_file(repo_root)
        lines = state.changelog[:18]
        body = (
            f"Version {state.remote_version} is now available on main "
            f"(you are at {local_v}, {state.behind} new commit(s)).\n\n"
            f"Changes include:\n\n"
            + "\n".join(f"• {c}" for c in lines)
        )
        if len(state.changelog) > 18:
            body += "\n• …"
        body += (
            "\n\nUpdate now? Your repo will switch to branch main, fast-forward pull, "
            "and uncommitted changes will be stashed automatically if needed."
        )
        _map_offscreen_root(root)
        if not messagebox.askyesno(app_title, body, parent=root):
            _safe_destroy_tk(root)
            return

        _perform_update_and_restart(repo_root, app_title, root)
        _safe_destroy_tk(root)

    def poll() -> None:
        if state.done.is_set():
            finish()
        else:
            root.after(100, poll)

    root.after(50, poll)
    root.mainloop()


# ---------------------------------------------------------------------------
# GitHub releases API update check (works from zip installs — no git needed)
# ---------------------------------------------------------------------------

_GH_RAW = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main"
_GH_CONTENTS_API = f"https://api.github.com/repos/{GITHUB_REPO}/contents"
_GH_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "atak-imagery-update-check/1.0",
}


def _parse_semver(v: str) -> Tuple[int, ...]:
    """Convert 'v1.3.1' or '1.3.1' to (1, 3, 1) for comparison."""
    parts = []
    for p in v.strip().lstrip("v").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _windows_setup_asset(remote_version: str, setup_name: str = "", setup_url: str = "") -> Tuple[str, str]:
    """
    Return (download_url, filename) for the Windows ATAKSetup installer.

    Uses the GitHub release asset URL when the API returned one; otherwise builds the
    standard releases/download URL so updates work even before assets are listed.
    """
    version = remote_version.lstrip("v")
    name = setup_name or f"ATAKSetup-v{version}.exe"
    if setup_url:
        return setup_url, name
    url = f"https://github.com/{GITHUB_REPO}/releases/download/v{version}/{name}"
    return url, name


def _gh_get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers=_GH_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class _ReleaseCheckState:
    __slots__ = (
        "done",
        "error",
        "update_available",
        "remote_version",
        "release_body",
        "release_url",
        "linux_zip_url",
        "linux_zip_name",
        "windows_setup_url",
        "windows_setup_name",
    )

    def __init__(self) -> None:
        self.done = threading.Event()
        self.error: Optional[str] = None
        self.update_available = False
        self.remote_version = ""
        self.release_body = ""
        self.release_url = ""
        self.linux_zip_url = ""
        self.linux_zip_name = ""
        self.windows_setup_url = ""
        self.windows_setup_name = ""


def _worker_check_github_release(local_version: str, state: _ReleaseCheckState) -> None:
    try:
        data = json.loads(_gh_get(_RELEASES_API, timeout=8))
        tag = (data.get("tag_name") or "").strip()
        if not tag:
            return
        state.remote_version = tag.lstrip("v")
        state.release_body = (data.get("body") or "").strip()
        state.release_url = str(data.get("html_url") or _RELEASES_PAGE)
        assets = data.get("assets") or []
        for asset in assets:
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if not url:
                continue
            lower = name.lower()
            if lower.endswith(".exe") and "ataksetup" in lower:
                state.windows_setup_name = name
                state.windows_setup_url = url
                continue
            if not name.endswith("-linux-install.zip"):
                continue
            state.linux_zip_name = name
            state.linux_zip_url = url
        if _parse_semver(tag) > _parse_semver(local_version):
            state.update_available = True
        if state.update_available and not state.windows_setup_url and state.remote_version:
            state.windows_setup_url, state.windows_setup_name = _windows_setup_asset(
                state.remote_version,
                state.windows_setup_name,
                "",
            )
    except Exception as exc:
        state.error = str(exc)
    finally:
        state.done.set()


class _DownloadState:
    __slots__ = ("done", "error", "current_file", "total", "completed", "bytes_mode")

    def __init__(self, total: int, *, bytes_mode: bool = False) -> None:
        self.done = threading.Event()
        self.error: Optional[str] = None
        self.current_file = ""
        self.total = total
        self.completed = 0
        self.bytes_mode = bytes_mode


def _extract_bundled_data_assets_from_linux_zip(zip_path: Path, repo_root: Path) -> int:
    """
    Refresh bundled downloader data assets from the Linux install zip into the installed tree:
    - tile plan caches (*.tiles.gz)
    - mobile xml/kmz/zip add-ons
    - bundled plugin APKs
    Returns number of extracted files.
    """
    scripts_data = repo_root / "scripts" / "data"
    scripts_data.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename
            if not name.startswith("atak-imagery/scripts/data/"):
                continue
            rel = name[len("atak-imagery/scripts/data/") :]
            if not rel or rel.endswith("/"):
                continue
            lower = rel.lower()
            allowed = (
                lower.startswith("tile_plans/v1/") and lower.endswith(".tiles.gz")
            ) or (
                lower.startswith("mobile_xml/") and lower.endswith((".xml", ".kmz", ".zip"))
            ) or (
                lower.startswith("bundled_plugins/") and lower.endswith(".apk")
            )
            if not allowed:
                continue
            out_path = scripts_data / rel
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, out_path.open("wb") as dst:
                dst.write(src.read())
            count += 1
    return count


def _worker_download_url_to_file(url: str, dest_path: Path, dl_state: _DownloadState) -> None:
    """Download a release asset to disk (Windows ATAKSetup.exe)."""
    try:
        req = urllib.request.Request(url, headers=_GH_HEADERS)
        with urllib.request.urlopen(req, timeout=600) as resp:
            cl = resp.headers.get("Content-Length", "").strip()
            total_bytes = int(cl) if cl.isdigit() else 0
            dl_state.bytes_mode = True
            dl_state.total = max(total_bytes, 1)
            dl_state.current_file = dest_path.name
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
            read = 0
            with tmp_path.open("wb") as out:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    read += len(chunk)
                    dl_state.completed = read
                    if total_bytes <= 0:
                        dl_state.total = max(read, 1)
            tmp_path.replace(dest_path)
    except Exception as exc:
        dl_state.error = str(exc)
    finally:
        dl_state.done.set()


def _launch_windows_installer(installer_path: Path) -> None:
    """Run the downloaded ATAKSetup.exe and exit so files are not locked."""
    if not installer_path.is_file():
        raise FileNotFoundError(f"Installer not found: {installer_path}")
    import subprocess

    subprocess.Popen(
        [str(installer_path)],
        cwd=str(installer_path.parent),
        shell=False,
        close_fds=False,
    )
    os._exit(0)


def _worker_download_and_apply(
    scripts_dir: Path,
    repo_root: Path,
    linux_zip_url: str,
    linux_zip_name: str,
    dl_state: _DownloadState,
) -> None:
    """Download all scripts/*.py files + VERSION from main branch and replace in place."""
    import shutil
    import tempfile

    try:
        # Get file list for scripts/
        entries = json.loads(_gh_get(f"{_GH_CONTENTS_API}/scripts", timeout=15))
        py_files = [e for e in entries if e.get("type") == "file" and e["name"].endswith(".py")]
        # +1 for VERSION, +1 optional linux zip tile-plan cache extraction step.
        dl_state.total = len(py_files) + 1 + (1 if linux_zip_url else 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # Download scripts
            for entry in py_files:
                name = entry["name"]
                dl_state.current_file = name
                url = entry.get("download_url") or f"{_GH_RAW}/scripts/{name}"
                content = _gh_get(url, timeout=30)
                (tmp / name).write_bytes(content)
                dl_state.completed += 1

            # Download VERSION
            dl_state.current_file = "VERSION"
            version_content = _gh_get(f"{_GH_RAW}/VERSION", timeout=15)
            (tmp / "VERSION").write_bytes(version_content)
            dl_state.completed += 1

            # Download latest release linux zip and refresh tile-plan caches if available.
            if linux_zip_url:
                dl_state.current_file = linux_zip_name or "linux-install.zip"
                zip_bytes = _gh_get(linux_zip_url, timeout=120)
                release_zip = tmp / "release_linux_install.zip"
                release_zip.write_bytes(zip_bytes)
                _extract_bundled_data_assets_from_linux_zip(release_zip, repo_root)
                dl_state.completed += 1

            # Apply — replace scripts in place
            for entry in py_files:
                name = entry["name"]
                src = tmp / name
                if src.exists():
                    shutil.copy2(src, scripts_dir / name)

            # Update VERSION at repo root
            shutil.copy2(tmp / "VERSION", repo_root / "VERSION")
            # Match install_linux.sh: plugin downloads follow the new VERSION.
            sync_plugin_asset_tags(repo_root)

    except Exception as exc:
        dl_state.error = str(exc)
    finally:
        dl_state.done.set()


def run_startup_release_update_check(*, app_title: str, script_path: Path) -> None:
    """Check GitHub releases API for a newer version.

    When a newer version is found, offers to download the updated scripts directly
    from the repository, replace them in the installed folder, and restart.

    Designed for zip installs (no .git folder). Skipped automatically for git
    clones (handled by run_startup_git_update_check).

    For PyInstaller/frozen builds, this checker prompts the user to download the
    latest installer from GitHub Releases instead of attempting in-place script replacement.
    """
    is_frozen = bool(getattr(sys, "frozen", False))

    # Git clones are handled by run_startup_git_update_check; avoid a double-dialog.
    if not is_frozen and find_repo_root(script_path.parent) is not None:
        return

    local_version = read_installed_version(script_path=script_path, is_frozen=is_frozen)
    if not local_version or local_version == "unknown":
        return

    if is_frozen:
        repo_root = installed_app_root(script_path=script_path, is_frozen=True)
        scripts_dir = repo_root
    else:
        scripts_dir = script_path.parent          # …/atak-imagery/scripts/
        repo_root = scripts_dir.parent            # …/atak-imagery/

    check_state = _ReleaseCheckState()
    threading.Thread(
        target=_worker_check_github_release,
        args=(local_version, check_state),
        daemon=True,
    ).start()

    import tkinter as tk
    from tkinter import messagebox, ttk

    from tk_window_scaling import ensure_window_stacking, cancel_all_scheduled_after

    root = tk.Tk()
    root.title(app_title)
    root.withdraw()

    def _lift() -> None:
        # Off-screen mapped root: children (update dialog, progress, messagebox)
        # become visible without flashing a blank "tk" window.
        _map_offscreen_root(root)

    # ---- download + progress phase ----------------------------------------
    def start_download() -> None:
        dl_state = _DownloadState(total=1)
        threading.Thread(
            target=_worker_download_and_apply,
            args=(
                scripts_dir,
                repo_root,
                check_state.linux_zip_url,
                check_state.linux_zip_name,
                dl_state,
            ),
            daemon=True,
        ).start()

        prog_win = tk.Toplevel(root)
        prog_win.title(app_title)
        prog_win.resizable(False, False)
        frm = tk.Frame(prog_win, padx=20, pady=16)
        frm.pack()
        tk.Label(frm, text="Downloading update…", font=("TkDefaultFont", 10)).pack(anchor="w")
        file_lbl = tk.Label(frm, text="", font=("TkDefaultFont", 10), fg="gray40", width=40, anchor="w")
        file_lbl.pack(anchor="w", pady=(4, 6))
        bar = ttk.Progressbar(frm, mode="determinate", length=320, maximum=100)
        bar.pack(fill="x")
        prog_win.update_idletasks()
        _center_window(prog_win)
        ensure_window_stacking(prog_win)

        def poll_dl() -> None:
            if dl_state.total > 0:
                bar["value"] = 100 * dl_state.completed / dl_state.total
            file_lbl.configure(text=dl_state.current_file)

            if dl_state.done.is_set():
                prog_win.destroy()
                if dl_state.error:
                    _lift()
                    show_notice(root, app_title, f"Update failed:\n{dl_state.error}", error=True)
                    _safe_destroy_tk(root)
                    return
                _lift()
                show_notice(root, app_title, "Update complete. The application will now restart.")
                _safe_destroy_tk(root)
                os.execv(sys.executable, [sys.executable, *sys.argv])
            else:
                root.after(150, poll_dl)

        root.after(150, poll_dl)

    def _poll_download_progress(dl_state: _DownloadState, prog_win: tk.Toplevel, bar: ttk.Progressbar, file_lbl: tk.Label, on_success) -> None:
        if dl_state.total > 0:
            bar["value"] = 100 * dl_state.completed / dl_state.total
        file_lbl.configure(text=dl_state.current_file)

        if dl_state.done.is_set():
            prog_win.destroy()
            if dl_state.error:
                _lift()
                show_notice(root, app_title, f"Update failed:\n{dl_state.error}", error=True)
                _safe_destroy_tk(root)
                return
            on_success()
            return
        root.after(150, lambda: _poll_download_progress(dl_state, prog_win, bar, file_lbl, on_success))

    def start_windows_setup_download(setup_url: str, setup_name: str) -> None:
        import tempfile

        update_dir = Path(tempfile.gettempdir()) / "atak-pipeline-update"
        dest_path = update_dir / setup_name
        dl_state = _DownloadState(total=1, bytes_mode=True)
        threading.Thread(
            target=_worker_download_url_to_file,
            args=(setup_url, dest_path, dl_state),
            daemon=True,
        ).start()

        prog_win = tk.Toplevel(root)
        prog_win.title(app_title)
        prog_win.resizable(False, False)
        frm = tk.Frame(prog_win, padx=20, pady=16)
        frm.pack()
        tk.Label(frm, text="Downloading update…", font=("TkDefaultFont", 10)).pack(anchor="w")
        file_lbl = tk.Label(frm, text="", font=("TkDefaultFont", 10), fg="gray40", width=48, anchor="w")
        file_lbl.pack(anchor="w", pady=(4, 6))
        bar = ttk.Progressbar(frm, mode="determinate", length=360, maximum=100)
        bar.pack(fill="x")
        prog_win.update_idletasks()
        _center_window(prog_win)
        ensure_window_stacking(prog_win)

        def on_success() -> None:
            _lift()
            show_notice(
                root,
                app_title,
                "Download complete. The ATAK Pipeline installer will now run.\n"
                "This app will close so the update can replace the programs.",
            )
            _safe_destroy_tk(root)
            _launch_windows_installer(dest_path)

        root.after(150, lambda: _poll_download_progress(dl_state, prog_win, bar, file_lbl, on_success))

    # ---- version-check phase -----------------------------------------------
    def finish() -> None:
        if check_state.error or not check_state.update_available:
            _safe_destroy_tk(root)
            return

        if is_frozen:
            if sys.platform.startswith("win"):
                setup_url, setup_name = _windows_setup_asset(
                    check_state.remote_version,
                    check_state.windows_setup_name,
                    check_state.windows_setup_url,
                )
                question = f"Update now? The latest installer will download and run:\n{setup_name}"
            else:
                question = "Update now? The browser will open the latest release page."

            _lift()
            if ask_update_available(
                root,
                app_title=app_title,
                local_version=local_version,
                remote_version=check_state.remote_version,
                release_body=check_state.release_body,
                question=question,
            ):
                if sys.platform.startswith("win"):
                    root.withdraw()
                    start_windows_setup_download(setup_url, setup_name)
                    return
                try:
                    webbrowser.open(check_state.release_url or _RELEASES_PAGE)
                except Exception:
                    pass
            _safe_destroy_tk(root)
            return

        question = "Update now? Scripts will be replaced and the app will restart."
        if check_state.linux_zip_url:
            question += " Bundled downloader data assets will also refresh."

        _lift()
        if not ask_update_available(
            root,
            app_title=app_title,
            local_version=local_version,
            remote_version=check_state.remote_version,
            release_body=check_state.release_body,
            question=question,
        ):
            _safe_destroy_tk(root)
            return

        root.withdraw()
        start_download()

    def poll() -> None:
        if check_state.done.is_set():
            finish()
        else:
            root.after(200, poll)

    root.after(50, poll)
    root.mainloop()
