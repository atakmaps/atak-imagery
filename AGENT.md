# AGENT.md — atak-imagery / pipeline

Updated: 2026-12-20

## Goal
Keep the Linux Device Installer and Imagery Downloader stable; Windows follows by sync.

## Done
- **Unreleased, branch `feature/plugin-tag-env`:** after an in-app update the launcher had already exported the previous plugin tag, so rewriting `deploy.env` was not enough. `sync_plugin_asset_tags()` now also sets those two tags in the running process.
- **v1.3.59** (Linux): in-app update rewrites plugin-asset tags in `deploy.env` to `v<VERSION>-plugin-assets`. That was not sufficient, because the restarted process kept the old exported tag and the Plugin add-ons list stayed blank.

## Last user commit
Last user commit (pipeline): c42ce03 — Dec 20 — "commit and push create release" (squash-merged to main as 4b371a8)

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
- Release: https://github.com/atakmaps/atak-imagery/releases/tag/v1.3.59
- Release flow: feature branch -> PR (main protected) -> `python3 scripts/build_release.py` -> `gh release create` + `v1.3.59-plugin-assets` (retag previous, do not re-upload).
