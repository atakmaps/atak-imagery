# AGENT.md — atak-imagery / pipeline

Updated: 2026-12-20

## Goal
Keep the Linux Device Installer and Imagery Downloader stable; Windows follows by sync.

## Done
- **v1.3.59 bump, not released:** VERSION, installer, README, and both `deploy.env.example` files now say 1.3.59 / `v1.3.59-plugin-assets`. The plugin-tag fix is on `feature/plugin-tag-sync`. Version bump is not committed yet.
- **Plugin add-ons blank list:** in-app update left `deploy.env` on `v1.3.57-plugin-assets` after that release was renamed to `v1.3.58-plugin-assets`. `sync_plugin_asset_tags()` rewrites both plugin-asset tags to `v<VERSION>-plugin-assets` on startup, after the zip updater, and after a git update. Installed `~/.local/share/atak-imagery/deploy.env` was pointed at `v1.3.58-plugin-assets`. Full `sync_windows_build.py` was not run because it deletes `windows_build/data/bundled_plugins/`.

## Last user commit
Last user commit (pipeline): pending — Dec 20 — "commit and push create release"
- **v1.3.58** (Linux): `./install_linux.sh --quiet|-q` unattended install (no dialogs/hints, never deletes the setup folder; unknown options rejected). Apps unchanged from 1.3.57.
- **v1.3.57** (Linux): fixed Tk default-root bug after the add-ons step (radius/MGRS fields read empty) via `install_tk_destroy_guard()` in `git_update_check.py`; protected-import password prompt shown on main thread; add-ons refresh runs once (preflight only); TAK-UV-CORE excluded from add-ons by package id.
- v1.3.56: update notices use app font and are centered (`show_notice`). Windows `ATAKSetup-v1.3.56.exe` was published by the Windows session.
- v1.3.55: TAK-MESHCORE removed from the Device Installer; TAK-UV-PRO renamed TAK-UV-CORE (package id `com.uvpro.plugin` unchanged).
- **No Windows EXE built** for 1.3.59.

## Next
- Windows VM: after 1.3.59 is released, `git pull origin main`, run `windows_build\build_windows_exe.ps1`, upload `ATAKSetup-v1.3.59.exe` to the v1.3.59 release.
- Retest Device Installer plugin load: press Continue only after accepting the plugin prompt on the phone.
- Optional: investigate "messed up tiles" report from a radius run (log not yet reviewed).

## Pointers
- Published release is still v1.3.58: https://github.com/atakmaps/atak-imagery/releases/tag/v1.3.58
- Release flow: feature branch -> PR (main protected) -> `python3 scripts/build_release.py` -> `gh release create` + `v1.3.59-plugin-assets` (retag previous, do not re-upload).
