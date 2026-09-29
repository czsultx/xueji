# 学迹 Implementation Plan

> Inline execution in the current session using executing-plans. User approved implementation and offline archive behavior; no additional approval checkpoints are needed.

**Goal:** Deliver a runnable Windows EXE for offline video catalogs, tags and learning collections.

**Architecture:** SQLite is the authoritative catalog; source disks are accessed only during explicit scanning and launching. Scanning runs in a worker, with results applied on the UI thread in one transaction. UI refresh and search query only the local database.

**Tech Stack:** Python 3.12, tkinter/ttk, sqlite3, unittest, PyInstaller.

## Tasks
- [x] 1. Write domain tests in `tests/test_library.py`. Exercise a temporary source with nested `.mp4`/`.mkv` files; expect persisted relative paths, no duplicate records, retained metadata, missing marking only after successful scan, and rejection of unavailable roots. Run `python -m unittest discover -s tests -v` and observe missing feature failures.
- [x] 2. Implement `xueji/paths.py`, `xueji/scanner.py`, `xueji/store.py`. Normalize and bound relative paths; scan without following directory links; use all-or-nothing SQLite transactions; implement sources, video edits/filtering, tags, collections and order. Repeat domain tests until passing.
- [x] 3. Add backup tests: export, edit, restore, preserve previous database, reject wrong version or orphan references before changing data. Implement backup/restore using SQLite backup and validation. Run the full domain suite.
- [x] 4. Implement `xueji/dialogs.py`, `xueji/app.py`, `xueji/actions.py`, `main.py`. Build three-pane Chinese desktop interface with source/folder/topic/tag navigation, multi-select video list, debounced search, detail editor, manual threaded scan, offline messaging and explicit destructive-catalog confirmations. Add integrated `--smoke-test` using a temporary data directory to verify widgets/search/edit/navigation.
- [x] 5. Add `build.ps1`, `run.cmd`, `.gitignore`, `README.md`. Build executable using `python -m PyInstaller --clean --noconfirm --onefile --windowed --name XueJi main.py`. Keep build dependencies local to the workspace.
- [x] 6. Run `python -m unittest discover -s tests -v`, `python main.py --smoke-test`, and packaged executable `--smoke-test` with report output. Inspect final code and test edge cases. Document results and deliver EXE path.

## Acceptance checklist
- Browsing and startup never scan source roots.
- Unplugged source remains browsable/editable.
- Failed/cancelled scan does not mark records missing.
- Search, bulk tags, status and cross-source ordered collections work.
- Playback/explorer launch checks paths only on explicit action.
- Source root remapping and per-video relinking preserve metadata.
- Backup/restore round-trips and validates before modifying local data.
- Native desktop executable starts independently of installed Python.
