# ALAS on this Mac

## Upstream update 53172f7a (2026-12-24)

Installed at 17:26 with the scheduler already stopped (merge 7c15abc5, 39 upstream commits: Event Shop rewrite, OpSi globe
detection rewrite, combat UI refactor, island fixes, OpSi storage logger wait, login gift popup, PQ Yorktown, WebUI
overview redraw guard). Clean merge; 953aeaaa adapts the overview memory tests to the redraw guard. Tests 1440 passed;
131 failures match pristine upstream. One more, `test_live_ship_name_is_read`, already failed before the update: the
ANE OCR backend misreads 福煦, ONNX reads it. Upstream migrates the Event Shop custom filter in `config/alas.json`.
Server restarted with the Rust launcher on port 22269 (PID 72562), scheduler left stopped. Backup and rollback in
`.local/update-backups/2026-12-24-53172f7a/`. Gameplay unverified until the next live task.

## Upstream update ee8ef035 (2026-12-16)

Installed automatically at 09:10 while the scheduler waited for Commission (merge 99a16582, 19 upstream commits:
event_20261216_cn with A-D/SP and siren GIFs, per-axis map swipe distance, os_mission_enter purple-coin fix, META
beacon/TW asset, Coalition task order, Emulator i18n). Clean merge with the Event Gacha config entries. Tests
2375 passed; the 131 failures match pristine upstream (130 ScreenshotNotFound, 1 dev-tool GIF writer on Pillow
9.5.0). Server restarted (PID 25934), scheduler resumed. Backup and rollback in
`.local/update-backups/2026-12-16-ee8ef035/`. Gameplay unverified until the next live task.

## Event Gacha task (2026-12-15)

New scheduler task **Event Gacha** (Daily Mission menu, below Gacha), built on the Gacha task. It builds in the
event pool (or the wishing well) until every rate-up ship on the event pool page is obtained or the budget is
spent, then turns itself off.

- Settings (`EventGacha` group): Pool (event / wishing_well), Budget (`Amount`, the most build orders in total;
  0 only reads the rate-up ships and builds nothing), Batch Size (1/2/5/10 orders per submission, results are
  checked after each batch), Use Build Ticket(s), Use Drill(s) (default on; off means one batch per run, read on
  the next run), and the record: Rate-up Ships, Obtained Ships, Spent. The record is saved after every batch and
  every match, so a restart continues. It starts over by itself when the event pool page shows different ships
  than at the last reading (hidden `DetectedShips`); Rate-up Ships can be corrected by hand and is kept for the
  same event. Clearing it makes the task read the page again.
- Rate-up ships (`module/gacha/pickup.py`): the blue name labels on the banner are found by color and shape,
  because they move with every event, and read with the general Chinese OCR model. The orange line under the
  banner (`...等角色 建造概率UP!`) is read too and wins where both name the same ship. The wishing well page is
  not read; type the wished ships there, or leave the list empty to build to the budget.
- Results (`module/gacha/event_gacha.py`): the ship on the ship obtained screen is read (name line on the dark
  panel, found by color at y 548-592), then SKIP is clicked as Gacha does. The result page `获得角色`, which lists
  every ship of the batch, is then read card by card (`find_result_names`, rows placed relative to the title)
  once the green `获得…` notices that cover the upper row are gone. Names are compared with the rate-up ships
  with punctuation ignored; 1 wrong character is allowed in names of 4-6 characters, 2 in longer ones, none in
  shorter ones.
- If the event pool is closed or tickets/cubes/coins run out, nothing more is built and the task waits for the
  next server update. If no rate-up ship can be read and none is typed, nothing is built and the task turns off.
- Upstream files touched: `gacha_reward.py` (the ship obtained branch of `gacha_flush_queue` is now the method
  `gacha_handle_get_ship`, and the BUILD_FINISH_ORDERS click moved below it), `alas.py` (`event_gacha`),
  `argument.yaml`, `task.yaml`, `override.yaml`, `config_manual.py` (priority after Gacha), regenerated config
  files and hand-filled i18n. Re-apply on upstream updates.
- First live run, 2026-12-16 (CN event with 卡萨尔, 诺曼底, 乔治·莱格 and a 克莱蒙梭·META on the banner). The first
  version clicked through the ships one by one and failed: the next ship replaces the current one without a frame
  in between, so repeated clicks closed ships unread (4 to 8 of 10 were read per batch) and ended in
  GameTooManyClickError three times, which stopped the scheduler. Fixed the same night by reading the result
  page instead. Also fixed: the 卡萨尔 label was missed because it touches the big `UP!` letters (labels are now
  cut out as solid boxes), and labels without a red PICKUP stamp or with META in the name are left out.
  The orange line in that event was about the 200-build reward and names no ship, which is handled.
- Each run saves `log/event_gacha/event_pool.png`, `get_ship_N.png` and `results_N.png` (first three of each,
  overwritten every run); compare with the log lines `PickupLabels`, `ShipObtained` and `BatchResult`.
  Not yet seen live: the result page of a batch of fewer than 6 ships (one row), and the wishing well.
- A nearly full dock makes every batch stop for retirement or enhancement, which is slow and is the Retirement
  settings at work, not this task.
- Tests: `.local/run-tests.sh tests/gacha` (39 tests, fixtures in `tests/gacha/fixtures`, three of them live screenshots).

## 2026-12-12 upstream update (8125e6f1)

Merged official upstream 8125e6f1 (5 commits: combat_appear, map entry, enemy searching, auto search and OpSi combat now treat `is_combat_executing` as entered when combat loads too fast; TEMPLATE_SIREN_Akashi.gif reverted for en/jp/tw and updated for CN). Merge 27727132, clean (auto_search_combat.py auto-merged with the local CN defeat-prompt handler). Supersedes the staged 2026-12-11 (9e384638) candidate. No dependency/device/webui changes. Installed with the scheduler stopped by the user; server restarted (PID 54340), scheduler left stopped. Tests: 2316 passed, 130 ScreenshotNotFound (same as upstream), 79 Mac unittests OK, storage_enter 5 passed. Backup: `.local/update-backups/2026-12-12-8125e6f1/`. Gameplay unverified.

## Automatic update by Claude when idle (2026-12-06)

The web server now starts the `alas-upstream-update` skill by itself. Every 30
minutes `module/webui/claude_auto_update.py` (registered in `startup()` in
`module/webui/app.py`) checks that the scheduler is idle (stopped, or the newest
scheduler line in `log/<date>_<config>.txt` is `Wait until ... for task` at least
45 minutes away), then fetches `origin/master`. If upstream has commits HEAD lacks,
it runs `claude -p "<run the skill>" --permission-mode auto` detached from the
ALAS process tree, so the skill's own Stop/Start of ALAS does not kill it.
It skips while an earlier run is alive and does not hand the same upstream commit
to Claude again within 12 hours (for example after a run that staged the update
because a task started). Run logs: `/Volumes/untitled/Claude_auto_update_log/`
(falls back to `.local/claude-auto-update/` if that disk is not mounted);
`state.json` stays in `.local/claude-auto-update/`.
Settings (optional) in `.local/claude-auto-update.json`: `enabled`,
`check_interval_minutes`, `min_idle_minutes`, `retry_hours`, `permission_mode`, `log_dir`,
`claude` (path). Set `"enabled": false` and restart ALAS to turn it off.
Tests: `tests/webui/test_claude_auto_update.py`.

## 2026-12-10 upstream update (1be8b436)

Merged official upstream 1be8b436 (4 commits: JP research detection now steps through projects with the right arrow, [JP] research S1 blueprint assets, TEMPLATE_SIREN_Akashi.gif). Merge eb846fb1, clean, no dependency/device/webui changes. Installed with the scheduler stopped; server restarted (PID 41376), scheduler left stopped. Tests: 2316 passed, 130 ScreenshotNotFound (same as upstream), 79 Mac unittests OK. Backup: `.local/update-backups/2026-12-10-1be8b436/`. Gameplay unverified.

## 2026-12-06 upstream update (4c00b7db)

Merged official upstream 4c00b7db (6 commits: OpenGL warning popup handling, guild logistics skips insufficient coolant, TW USE_DATA_KEY / OS boss assets, opsi shop counter OCR fix). Installed while the scheduler was waiting for Commission at 15:31; restarted with reloadalas, PID 14170, scheduler resumed. Tests: 2297 passed, 130 ScreenshotNotFound (same set as upstream), 60 Mac unittests OK. Backup: `.local/update-backups/2026-12-06-4c00b7db/`. Gameplay unverified.

## 2026-12-04 upstream update (c9d88ab1)

Merged 15 upstream commits (capsule event rerun, event_20261008/20261203 entrances, UI coalition link refactor, asset/i18n tweaks). Conflict in `module/campaign/run.py` resolved by keeping upstream's refactor plus our `event_20261022_cn` ex/extra alias. `tests/event/test_event_20261022.py` no longer requires the ended event in the rotating Event option list. Installed with the scheduler stopped; PID 34886. Backup: `.local/update-backups/2026-12-04-c9d88ab/`. Gameplay unverified.

## 2026-12-04 upstream update (ce4cb93e)

Merged official upstream ce4cb93e (8 commits: TW coalition VERITAS assets, JP auto-search title, EN OpSi archive font, i18n). Installed with the scheduler stopped by the user; server restarted (PID 44295), scheduler left stopped. Tests: 2253 passed, 130 ScreenshotNotFound (same as upstream), 60 Mac unittests OK. Backup: `.local/update-backups/2026-12-03-ce4cb93e/`. Gameplay unverified.

## 2026-12-03 upstream update (f42bef72)

- Merged official upstream f42bef72 (12 commits: island production/restaurant fixes, OpSi storage/mission button waits, port shop item postprocess, JP LOGIN_RETURN_SIGN, login rerun event). Merge commit efc58342.
- Conflict in `module/os_handler/storage.py` resolved keeping the Mac stable-click `storage_enter`.
- Tests: pytest 2253 passed; 130 failures identical to pristine upstream (ScreenshotNotFound only). Mac unittests 60 OK.
- Installed and activated (scheduler was stopped; server restarted, PID 28097). Gameplay unverified until the next live task.
- Backup: `.local/update-backups/2026-12-03-f42bef72/`.

## 2026-11-30 upstream update (34f3e231)

Installed official upstream 34f3e231 (1 commit: island BUSINESS_NAME_AREA EN fix) as merge 55f17314. Scheduler was stopped; server restarted (PID 44824). Mac tests 60 OK; local fixes intact; gameplay unverified. Backup: `.local/update-backups/2026-11-30-34f3e231/`.

## 2026-11-29 upstream update (26ac6513)

Merged official upstream 26ac6513 (13 commits: island restaurant/dock/recipe fixes, UI measurement cache, OpSi `_zone_select_offset` 350) into mac-local as 3c11d9ba. Installed and activated while the scheduler idled before Reward; web UI PID 9655. 2248 tests passed, 116 failed identically to pristine upstream (missing screenshot fixtures). Mac unittests OK. Gameplay unverified until the next live task. Details: `.local/update-backups/2026-11-29-26ac6513/`.

## 2026-11-26: Upstream update to 46c82db5 (installed)
Merged 9 upstream commits (official VERITAS event story in `module/eventstory/eventstory_base.py` + `eventstory_20261124.py`, [JP] VERITAS coalition assets, faster `get_bbox`, stalled-OpSi walk-counter detection, continuous story skip). The local uncommitted VERITAS event-story stopgap in `eventstory.py`/`assets.py` was superseded by upstream and dropped (patch kept in the backup, `git stash list` entry "pre-update local work 2026-11-26"); the untracked `TEMPLATE_VERITAS_*.png` moved into the backup. Other local edits re-applied. Scheduler was stopped, so only the server was restarted (PID 36714). Tests 2151 passed / 105 ScreenshotNotFound; Mac unittests 60 OK. Gameplay unverified until the next live task. Backup: `.local/update-backups/2026-11-26-46c82db5/`.

## 2026-11-24: Upstream update to a868d2ab (installed)
Merged 4 upstream commits (VERITAS coalition event: `module/coalition` assets/ui, `page_coalition` now checks `VERITAS_COALITION_CHECK`, config/i18n regeneration). HEAD `81839c8e`, clean merge, no device/dependency changes; uncommitted local work applied unchanged. Scheduler was idle (Reward due 00:00:12); Stop/Start ALAS with `reloadalas` (PID 10059, web UI 200, scheduler resumed). Tests: 2136 passed / 105 failed, all `ScreenshotNotFound`. Mac unittests 60 OK, smoke and pip check clean. Backup and rollback: `.local/update-backups/2026-11-24-a868d2ab/`. Gameplay unverified until the next live task.

## 2026-11-22: Upstream update to 96a96dfd (installed)
Merged 9 upstream commits ([TW] STRATEGIC_SEARCH_DEVICE_* and MISSION_CHECKOUT assets, ja-JP translations, LuaLoader server alias fix, pytest `pyproject.toml` and `tests/conftest.py`). HEAD `2db87b02`. One conflict, `module/config/i18n/ja-JP.json` (`Optimization.WhenTaskQueueEmpty`), resolved by keeping upstream's Japanese name/options plus the Mac emulator help text and `close_emulator`. The server was running and the scheduler stopped; restarted with `Stop/Start ALAS (Rust).command` (supervisor PID 15336, gui.py 15337, web UI 200), scheduler left stopped. Tests: 2136 passed / 105 failed, all 105 `ScreenshotNotFound`. Mac unittests 60 OK, smoke and pip check clean, settings unchanged, all local fixes present. Backup and rollback: `.local/update-backups/2026-11-22-96a96dfd/`. Gameplay unverified until the next live task.

## 2026-11-20: Upstream update to cc0ed606 (installed)
Merged 10 upstream commits ([JP] guild logistics mission fix with new GUILD_MISSION_* assets, island production tick matching by shape, TW island extractor season data, manjuu gif handling in `Fleet._goto()`, OpSi stalled auto-search detection in `os/camera.py` and `os/map.py`, TW `STRATEGIC_SEARCH_DEVICE_CHECK` asset, config regeneration). HEAD `c76ca755`, clean merge, no new dependencies, no `alas.py`/`gui.py`/`module/device` changes. Upstream edited one line of `module/os_handler/assets.py`; the hand-added `OPERATION_INFO_CHECK` line is still there. The uncommitted local work (Gacha amount 0-100 in steps of 5 with batches of 10 in `gacha_reward.py` and the regenerated config/i18n files, plus the MuMu start-button state message) applied on top without conflicts and the installed diff equals the tested one. Tests: 2136 passed / 107 failed, the same 107 as pristine upstream (screenshot fixtures missing, the APFS-case extractor test, `test_old_worker_setting_values_are_migrated`). Mac unittests 60 OK, smoke and pip check clean, settings unchanged apart from the tracked `config/template.json`.

The scheduler was running but idle (waiting for Commission at 15:00:39, emulator closed). The server was restarted with the Rust launchers and `config/reloadalas`; the scheduler resumed its wait (supervisor PID 37290, gui.py 37291, web UI 200). Backup and rollback: `.local/update-backups/2026-11-20-cc0ed606/`. Gameplay unverified until the next live task.

## 2026-11-18: Upstream update to d01f18b0 (installed)
Merged 13 upstream commits (island dock/shop/restaurant/production fixes with the new `business_grade` waitress option and a lower production schedule priority, [JP] OpSi adaptability assets, Battle UI Angel assets, duplicate-tap fix after mob move confirmation, camera offset fix, plate shop T1 template, `EmulatorInstanceBase` equality fix, psutil/websockets imports made lazy). HEAD `7aae65ce`, clean merge, no new dependencies. Upstream edited `module/os_handler/assets.py` (JP adaptability lines only); the hand-added `OPERATION_INFO_CHECK` line is still there. Tests: 2124 passed / 106 failed, the same 106 as pristine upstream (104 `ScreenshotNotFound`, the APFS-case extractor test, and `test_old_worker_setting_values_are_migrated`, which fails upstream because upstream commented out that redirect). Mac unittests 60 OK, smoke and pip check clean, settings unchanged, all local fixes present.

The scheduler was stopped (the web log shows the worker exiting at 12:09:31); the server was restarted with the Rust launchers (supervisor PID 9318, gui.py 9319, web UI 200) and the scheduler left stopped. The MuMu instance that was running was not touched. Backup and rollback: `.local/update-backups/2026-11-18-d01f18b0/`. Gameplay unverified until the next live task.

## 2026-11-15: MXNet OCR removed from the code (ONNX OCR, Phase 5)
Log check for the ONNX week: in the ALAS logs from the switch (2026-11-07 04:15 log time) to 2026-11-15, 25 worker starts all show `OCR backend: onnx via Mac hook`, with 387 `Loading OCR model (ONNX)` lines, 0 `falling back to MXNet`, no MXNet model load and no error in `onnx_ocr.py` or `ocr_backend.py` (also none under `log/error/`). The only `falling back to MXNet` lines are from the fallback unit test (`log/2026-11-07_-c.txt`).

Changed (no upstream file is edited):
- `module/ocr/ocr_backend.py`: the `mxnet` and `shadow` backends and the per-model MXNet fallback are gone. `AlOcr` is now a thin subclass of `OnnxOcr` (it only adds capture). `ALAS_OCR_BACKEND` stays, with `onnx` as the default and only value; any other value logs a warning and uses onnx. A model ONNX cannot load now logs `OCR model ... cannot load in ONNX` and raises instead of falling back.
- `.local/ocr_hook/sitecustomize.py`: the hook is always on when `.local/ocr_hook` is on PYTHONPATH (it used to do nothing for `mxnet` or an unset backend).
- `module/ocr/onnx_ocr.py`: the multi-line `ocr()` (only the OCR server uses it) has its own copy of cnocr's `line_split` (checked identical to cnocr's on 4,116 generated pages), so nothing in the Mac OCR path imports cnocr or mxnet.
- `MXNET_CPU_WORKER_NTHREADS` removed from `.local/alas-env.json` and from the built-in defaults in `.local/alas_env.py` and `.local/supervisor/src/env.rs`. The installed `.local/bin/alas-supervisor` still has the old default list, which is only used if the JSON file is unreadable and only adds that unused variable.
- `tests/ocr/`: the MXNet end-to-end, fallback and shadow tests are replaced by ONNX ones (hook always active, capture through the hook, retired backend names warn and use onnx, a missing model fails without importing MXNet, `line_split`). Two tests compare against cnocr and skip once it is uninstalled.

Not changed: mxnet, cnocr and gluoncv are still installed in `.local/env` (unused, never imported by ALAS), and `bin/cnocr_models/` must stay: the ONNX engine reads `label_cn.txt` there and checks the `.params` hash against `bin/onnx_models/manifest.json`. `dev_tools/ocr_onnx/convert.py` and `compare.py` still need MXNet, but they run in a separate Linux venv, only when upstream changes the cnocr weights.

Takes effect for each ALAS process started after this change (the daily worker restart, or Stop ALAS and Start ALAS); behaviour is the same as the past week on onnx. Rollback: `git revert` this commit, or, while mxnet and cnocr are still installed, remove `{LOCAL}/ocr_hook` from PYTHONPATH in `.local/alas-env.json` to run upstream's MXNet OCR; then restart ALAS.

## 2026-11-14: Upstream update to 1ed81bac (installed)
Merged 8 upstream commits (island order click mechanism, island production/exchange/dock/recipe fixes, TW island season i18n, war_archives auto-search menu close). HEAD `12350926`, clean merge, no new dependencies, `module/os_handler/assets.py` untouched. Tests: 2092 passed / 105 failed, identical failing set to pristine upstream (104 `ScreenshotNotFound`, 1 APFS-case extractor test). Mac unittest set 60 OK, smoke OK, pip check clean. Scheduler was stopped and stays stopped; the server was restarted with the Rust launchers (`Stop/Start ALAS (Rust).command`) so the watchdog stays in place; plain `Start ALAS.command` starts gui.py without it.

Backup and rollback: `.local/update-backups/2026-11-14-1ed81bac/`. Gameplay unverified until the next live task.

## 2026-11-11 (2): Upstream update to 65ab6107 (installed)
Merged 5 upstream commits (island season namespaces and config migration, island seasonal data split into `module/island/season_data.py`, island recipe position refresh fix, island i18n/help). HEAD `3c7da4a4`, clean merge, no new dependencies, `module/os_handler/assets.py` untouched. The scheduler was already stopped (no `config/runningalas`, no worker process); ALAS was restarted at 22:04 with `Stop/Start ALAS (Rust).command` (supervisor PID 36782, gui.py 36783, web UI 200) and the scheduler left stopped. Tests: 2078 passed / 102 failed, the same 102 as pristine upstream (101 missing screenshots, 1 APFS-case extractor test); the 3 transport-optimizer failures from earlier updates are fixed upstream. Mac unittests 60 OK, smoke and pip check clean, settings unchanged (tracked `config/template.json` updated by upstream), all local fixes present.

Backup and rollback: `.local/update-backups/2026-11-11-65ab6107/`. Gameplay unverified until the next live task.

## 2026-11-11: Upstream update to c3bebbe6 (installed)
Merged 2 upstream commits ([EN] OpSi `SELECT_DANGEROUS` / `SELECT_STRONGHOLD` font assets and their areas in `module/os/assets.py`). HEAD `4fde1bad`, clean merge, no new dependencies, `module/os_handler/assets.py` untouched. Yu stopped the scheduler at 12:29 and asked for the update; ALAS was restarted at 12:31 under the Rust watchdog (`Stop/Start ALAS (Rust).command`, supervisor PID 28863, gui.py 28864, web UI 200) and the scheduler left stopped. Tests: 2051 passed / 105 failed, the same 105 as pristine upstream and the previous two updates. Mac unittests 60 OK, smoke and pip check clean, settings unchanged, all local fixes present.

Backup and rollback: `.local/update-backups/2026-11-11-c3bebbe6/`. Gameplay unverified until the next live task.

## 2026-11-11: gui.py scans for worker processes every 30 s instead of every second
An efficiency review (raw data in `.local/profile/out/efficiency-snapshot-2026-11-11.txt` and `efficiency-snapshot-active-2026-11-11.txt`) found the `gui.py` launcher using 1.5-1.7% of a core around the clock, more than the scheduler worker's average. Its watch loop (`run_with_reload`, added 2026-10-21 in `fcc84923`) listed every process on the Mac once a second with psutil (about 14 ms each time, about 790 processes) to remember the web server's children.

- `gui.py`: the scan now runs on the first loop and then every `DESCENDANT_SCAN_INTERVAL` (30) loops, about one loop per second.
- So that a scheduler worker started between two scans is still stopped when the web server dies, `get_group_orphans()` runs once at that moment: it returns processes in gui.py's process group that started after the web server and are neither below nor above gui.py. Both launchers start gui.py in its own session, so that group holds only gui.py and what it started. On Windows (no process groups) it returns nothing and the 30 s scan is all there is.
- `tests/device/test_gui_watchdog.py`: 3 new tests (scan count, orphans found between scans are killed once each, real process-group sweep).

Takes effect after Stop ALAS and Start ALAS; until then the running gui.py keeps the old loop. To undo: `git revert` this commit and restart ALAS. Expected: gui.py's CPU time grows by about 1 minute a day instead of about 24.

Other findings of the review (nothing changed for these): the MuMu VM used 143% of a core, 5.7 GB and 28-48% GPU during Main2; Android's display mode was 200 fps although MuMu's `vm.json` says 60 and the game is set to 60; the emulator starts 13-34 times a day, mostly for visits of about 80 s.

## 2026-11-09: Upstream update to 5cd3db7f (installed)
Merged 6 upstream commits (device text-input backends: adb input, adb clipboard, FastInputIME, with equipment codes moved onto them; [EN] font asset updates; `war_archives_20230817_cn`; GUI whitespace). HEAD `145d4c09`, clean merge, no new dependencies. Installed at 13:07 while the scheduler was waiting for `Reward` (13:36:51) with the emulator closed; restarted with `Stop/Start ALAS (Rust).command` plus `config/reloadalas`, scheduler `alas` resumed under the watchdog (gui.py PID 22702, watchdog 22701, web UI 200). Tests: 2046 passed / 105 failed, the same 105 as pristine upstream and as the 2026-11-08 update (101 missing screenshots, 1 APFS-case extractor test, 3 transport-optimizer tests; Island is off here). Mac unittests 58 OK, smoke and pip check clean, settings unchanged, all local fixes present.

Backup and rollback: `.local/update-backups/2026-11-09-5cd3db7f/`. Gameplay unverified until the next live task.

## 2026-11-08: Upstream update to 32812193 (installed)
Merged 14 upstream commits (event shop duplicate-ship/unknown-item fixes, island shop amount, island order speedup click, island season 5 data and templates, [EN] Auto-Search fonts, [JP] OpSi strategic search). HEAD `e606322b`. Yu stopped the scheduler at 00:46 and asked for the update; ALAS was restarted with `Stop/Start ALAS (Rust).command` (watchdog trial kept), scheduler left stopped. Tests: 105 failures, same set as pristine upstream: 101 missing screenshots, 1 new extractor test that fails on case-insensitive APFS (dev tool only), 3 transport-optimizer tests broken by upstream's season 5 data refresh (Island tasks are off here). Mac unittests 58 OK, smoke and pip check clean, settings unchanged.

Also fixed: `Recover ALAS.command` had lost its exec bit in the Phase 4 trial commit, so ALAS could not have opened it after a WindowServer crash; restored (`e5413ce5`).

Backup and rollback: `.local/update-backups/2026-11-08-32812193/`. Gameplay unverified until the next live task.

## 2026-11-07 (9): Rust supervisor, Phase 4 trial (live ALAS under the Rust watchdog)
Yu approved a 7-day trial. New: `Start ALAS (Rust).command` (`alas-supervisor start --supervised`) and `Stop ALAS (Rust).command`; both fall back to the Python launcher if `.local/bin/alas-supervisor` is missing. `Recover ALAS.command` (opened by ALAS after a WindowServer crash) now uses `alas-supervisor recover` when the watchdog is running, so ALAS comes back watched; otherwise it does exactly what it did before (backup in `.local/update-backups/2026-11-07-supervisor-trial/`). The Python Start/Stop ALAS commands still work on a watched ALAS.

`.local/supervisor-trial-switch.command` (one-off) built and installed `.local/bin/alas-supervisor` (not in git), stopped the Python-launched ALAS and started it under the watchdog, carrying the running schedulers; if the supervised start fails it falls back to the Python launcher. A review before the switch fixed: no fallback on a failed start, schedulers not queued when stop fails, a pipe in Recover's check, and `status` used as a variable name (read-only in zsh).

Ran 2026-11-07 06:13 local: gui.py PID 60975 under watchdog PID 60974, scheduler `alas` resumed, web UI 200, Recover takes the Rust branch. 14:09 local: still the same PIDs, no watchdog restarts, tasks running, 0 MXNet fallbacks. Log: `.local/profile/out/supervisor-trial.log`; restarts in `.local/alas-supervisor.log`.

To go back: `Stop ALAS (Rust).command`, then `Start ALAS.command`. Review ~2026-11-14; then point the main Start/Stop at the binary with the Python fallback.

## 2026-11-07 (8): Rust supervisor, Phase 3 (watchdog; ALAS still uses the Python launcher)
`alas-supervisor start --supervised` starts `alas-supervisor supervise <root>/gui.py` in its own session, which starts gui.py as its child. When gui.py exits on its own with a failure (crash, kill, non-zero exit), the watchdog, under the launcher lock: stops gui.py's leftover workers (its descendants and process group, each checked by start time), waits gui.py's back-off (10/30/60/120/300 s, gives up at 5 restarts in an hour), queues the schedulers listed in `config/runningalas` into `config/reloadalas`, and starts gui.py again. A clean exit (gui.py stopped, or its own watchdog gave up) is not restarted. While it waits, the pidfile names the watchdog (its command line contains gui.py), so Stop ALAS from either launcher stops it; a Stop that lands while gui.py has just died also stops it. `status` shows the watchdog PID; `stale`/`recover` count a watchdog from an ended login session as stale and recover in the same mode. Log: `.local/alas-supervisor.log` (rotated at 1 MB).

An independent review found 9 real issues before the Mac run, e.g. Recover or a quick Stop then supervised Start left ALAS stopped (old watchdog still alive), a Stop right after a crash could be undone, Start during the back-off blocked the restart, schedulers could be lost, gui.py's own give-up was overridden. All fixed, each with a test.

2026-11-07 on the Mac: 43 tests pass, 5 repeated runs with no failure (an earlier one-off failure was a test picking a port another app was listening on; tests now skip such ports). Cases: crash -> restart -> orphan worker gone -> schedulers resumed; Stop while running and while waiting; Python Stop ALAS on a supervised ALAS (both moments); give up after the limit; clean exit; SIGTERM to the watchdog; Recover from an ended session; Stop then Start x3. The real ALAS was not touched.

Next: Phase 4, trial `Start/Stop ALAS (Rust).command` shims on the real ALAS (needs a restart of ALAS, so only with Yu's go).

## 2026-11-07 (7): Rust supervisor, Phase 2 (launcher commands; ALAS still uses the Python launcher)
`alas-supervisor start [--no-browser] | stop | stale | recover | status | env` now behaves like `alas-background.py` and `Recover ALAS.command`: same lock, pidfile, messages, 35 s readiness wait for HTTP 200, stop by SIGTERM then SIGKILL after 30 s (gui.py and all its descendants, each checked by start time so a reused PID is never signalled), new session, inherited descriptors closed to gui.py (like `close_fds=True`), environment inherited byte for byte plus `.local/alas-env.json`, and `{HOME}` from the passwd entry when HOME is unset. An independent review found 6 real issues before the Mac run (descriptor leak, panic on a non-UTF-8 environment, unnamed gui.py left on a pidfile error, HOME fallback, loose option parsing, test python wrapper); all fixed, each with a test.

2026-11-07 on the Mac (`.local/supervisor-test.command`): 32 tests pass, including start/stop against a fake gui.py on a spare port, a server that ignores SIGTERM, a server that dies at start, a foreign process on the port, and Rust start -> Python stop and Python start -> Rust stop on the same folder. The real ALAS was not touched. Binary 539 KB.

Not used yet: the .command files still call the Python launcher. Next: Phase 3 (supervise mode).

## 2026-11-07 (6): Rust supervisor, Phase 1 (crate and pure logic; ALAS unchanged)
`.local/supervisor/` (Rust, depends only on `libc` and `serde_json`): gui.py's restart back-off (10/30/60/120/300 s, give up at 5 in an hour), the pidfile format and identity check of `alas-background.py`, the same `flock` on `.local/alas-background.lock` (with a timeout), `.local/alas-env.json` loading with `alas_env.py`'s defaults and PYTHONPATH merge, and the `runningalas` -> `reloadalas` carry-over. Commands so far: `status`, `env`.

`.local/supervisor-test.command` builds it with `cargo` and runs the tests (log `.local/profile/out/supervisor-test.log`). 2026-11-07 on the Mac: 15 unit tests and 4 checks against the live Python side (env equals `alas_env.py --print`, defaults equal, same live ALAS PID as `running_process()`, same command line as psutil) all pass; `status` found ALAS PID 56545. Binary 437 KB.

## 2026-11-07 (5): Rust supervisor, Phase 0 (spike; ALAS unchanged)
Started in parallel with the ONNX week. `.local/supervisor-phase0.command` backed up the launcher files to `.local/update-backups/2026-11-07-supervisor/`, installed Rust 1.99.1 with rustup (minimal profile, `~/.cargo` and `~/.rustup` only, PATH not modified) and ran `.local/supervisor-spike` (log: `.local/profile/out/supervisor-phase0.log`).
- Accessibility: the System Events query worked from a Rust parent, from a Rust parent in a new session, and through Rust -> new session -> Python -> osascript (the ALAS shape), with no permission prompt. So a Rust launcher started from Terminal keeps MuMu window control.
- Start time: Rust's `proc_pidinfo` value was bit-identical to `psutil.Process.create_time()` for three live processes, and Python accepted a pidfile written by Rust. The reverse check used pid 1 (launchd), which a normal user cannot query, so it failed for that reason only; the spike now uses an own-user process for it.

Next: Phase 1, the `.local/supervisor` crate with pure logic and tests.

## 2026-11-07 (4): ALAS switched to ONNX OCR (Phase 4 starts)
Shadow review (Yu chose to switch after about 3.5 h instead of 3-5 days): shadow mode ran from 00:21 to 03:41 local (ALAS log), 174 OCR batches (111 azur_lane, 63 cnocr) compared between MXNet and ONNX, 0 differences, no shadow errors (`log/ocr_shadow/` was never created; it only appears on a difference, or after 200 batches of one model for `stats.csv`). Together with the 867-batch offline check, ONNX has matched Mac MXNet on every captured batch.

`.local/alas-env.json` now has `ALAS_OCR_BACKEND=onnx` and `ALAS_OCR_CAPTURE=0` (captures would now record ONNX answers, so they no longer serve as an MXNet reference; existing ones stay in `log/ocr_capture`). Takes effect after Stop ALAS and Start ALAS; the log then shows `OCR backend: onnx via Mac hook` and `Loading OCR model (ONNX)` without the MXNet `Loading OCR model` line. MXNet stays installed: any model ONNX cannot load falls back to MXNet with `falling back to MXNet` in the log. Plan: one week on onnx, then Phase 5 (remove MXNet).

Rollback: set `ALAS_OCR_BACKEND` to `shadow` or `mxnet` and restart ALAS.

## 2026-11-07 (3): Core ML / Neural Engine tried for OCR, not adopted
`.local/ocr-coreml-bench.command` (`dev_tools/ocr_onnx/bench_coreml.py`, log in `.local/profile/out/ocr-coreml-bench.log`) ran all 867 captured batches on the M5 Pro with ONNX Runtime CPU and with the Core ML provider (all units, Neural Engine only, CPU+GPU, ML Program). Text was identical everywhere, but Core ML was slower: median 3.7-3.9 ms per batch vs 2.5 ms on CPU, with 300-450 MB more peak memory and 100-185 ms extra load per model. It saved about 2 ms CPU per batch. Core ML took 46 of 51 nodes in 4 separate pieces, so data goes back and forth to the CPU on every call (the GRU layers stay on CPU), and the image width changes each call. OCR stays on CPU (2 threads).

## 2026-11-07 (2): ONNX OCR, Phase 2 (ONNX engine and shadow mode, still MXNet)
ALAS still answers with MXNet; in shadow mode ONNX only runs alongside it for comparison.

- `module/ocr/onnx_ocr.py` (new): `OnnxOcr`, same constructor and OCR methods as `AlOcr`, same resize, padding, alphabet mask and CTC decoding, with the network run by ONNX Runtime from `bin/onnx_models/`. It refuses a model whose `.params` epoch or SHA-256 does not match `manifest.json`. No mxnet/cnocr import (only the multi-line `ocr()` used by the OCR server needs cnocr's line splitter). `ALAS_OCR_ORT_THREADS` (default 2) and `ALAS_OCR_ORT_ARENA` (default 1) tune it.
- `module/ocr/ocr_backend.py` gains two values for `ALAS_OCR_BACKEND` in `.local/alas-env.json`:
  - `shadow`: MXNet answers; ONNX also reads the same images (1 in `ALAS_OCR_SHADOW_SAMPLE`, default every batch). A difference is logged (`OCR shadow ... differs`) and saved to `log/ocr_shadow/<model>/` (100 MB cap); every 200 comparisons a line goes to the ALAS log and `log/ocr_shadow/stats.csv` (batches, differences, ms per batch for each engine). Shadow errors never reach ALAS.
  - `onnx`: ONNX answers and MXNet is not loaded. If onnxruntime is missing or a model fails the manifest check, that model falls back to MXNet with a warning.
- `tests/ocr/corpus/`: 197 captured batches with the MXNet answers (see its README). `tests/ocr/test_onnx_ocr.py` checks ONNX gives the same answer for every one, and tests the onnx, fallback and shadow modes. They skip until onnxruntime is installed.
- `dev_tools/ocr_onnx/bench.py [folder]`: checks and times ONNX on a capture folder for threads 1/2 and arena on/off.

Checked in a Linux copy (MXNet 1.9.1, onnxruntime 1.19.2): all 865 captured batches identical except the known "′"/"，" tie; about 3.7 ms per batch with 2 threads; 16/16 OCR tests pass.

On the Mac (2026-11-07, `.local/ocr-onnx-check.command`, log in `.local/profile/out/ocr-onnx-check.log`): onnxruntime 1.19.2 installed into `.local/env` with protobuf 5.29.6, sympy 1.13.3, mpmath, flatbuffers, coloredlogs, humanfriendly; `pip check` clean. ONNX gave the same text as Mac MXNet on all 867 captured batches (including the near-tie that differed on Linux). 2 threads with the arena on: 4.1 ms per batch, 137 MB peak for the test process; arena off used about 70 MB more, 1 thread was about 75% slower. The first test run had 3 failures that were only the tests reading the wrong output stream (ALAS logs to stdout); fixed.

`ALAS_OCR_BACKEND` is now `shadow` in `.local/alas-env.json` (takes effect after Stop ALAS and Start ALAS; the log then shows `OCR backend: shadow via Mac hook`). Plan: 3-5 days of shadow, check `log/ocr_shadow/`, then `onnx` for a week.

Rollback: `ALAS_OCR_BACKEND=mxnet` (the default) and restart ALAS, or `git revert` this commit. `pip uninstall onnxruntime` removes the package.

## 2026-11-07: ONNX OCR, Phase 1 (models converted, not used yet)
All five cnocr models are converted to ONNX in `bin/onnx_models/` with `manifest.json` (source `.params` and `.onnx` SHA-256). ALAS still uses MXNet; nothing changes at runtime.

How: `dev_tools/ocr_onnx/convert.py` translates the saved MXNet graph node by node (Conv, BatchNorm, ReLU, Concat, MaxPool, reshape, bidirectional GRU with gates reordered r,z,n to z,r,n and `linear_before_reset=1`, Gemm, Softmax), opset 13. It ran in a Linux venv with MXNet 1.9.1, onnx 1.17.0 and onnxruntime 1.19.2, so no torch was needed.

Check with `dev_tools/ocr_onnx/compare.py` on the OCR batches captured 2026-11-06/07 (Mac MXNet 1.5.1 results):
- azur_lane: 545 batches, 633 lines; 633 identical to the Mac result; largest probability difference vs MXNet 8.8e-6.
- cnocr: 335 batches, 341 lines; 340 identical. The one difference is a low-confidence leading punctuation mark (max prob 0.52, "′" vs "，" before "支援玛丽岛") where MXNet 1.9.1 and ONNX agree with each other but not with Mac MXNet 1.5.1, so it is version-level float noise, not the conversion.
- azur_lane_jp, jp, tw (not used on CN): the same inputs plus random strips; strings identical to MXNet, largest probability difference 9e-6 / 2.6e-3 / 1.8e-4.
- Crops narrower than 4 px after resizing fail in both MXNet and ONNX Runtime, so behaviour matches.

Next: Phase 2 adds the OnnxOcr class and onnxruntime to `.local/env`, then shadow mode.

## 2026-11-06 (2): ONNX OCR, Phase 0 (hook and capture, still MXNet)
OCR results are unchanged; MXNet still does all recognition.

- `.local/ocr_hook/sitecustomize.py` is on PYTHONPATH via `.local/alas-env.json`. When `ALAS_OCR_BACKEND` is not `mxnet`, or `ALAS_OCR_CAPTURE=1`, it makes `import module.ocr.al_ocr` load `module/ocr/ocr_backend.py`, which wraps the original AlOcr. With both unset (or backend `mxnet` and capture `0`) it does nothing. No upstream file is edited; `module/ocr/ocr_backend.py` is a new file.
- Capture is on (`ALAS_OCR_CAPTURE=1`): each OCR batch is saved to `log/ocr_capture/<model>/*.npz` (input images, alphabet, result), capped at 500 MB and 5,000 files per model. These become the golden corpus for checking the ONNX models. Run it for 2-3 days, then set it to `0`.
- `.local/run-tests.sh` forces capture off. New tests: `tests/ocr/test_ocr_backend.py` (includes a real MXNet OCR through the hook in a fresh process).
- Takes effect after Stop ALAS and Start ALAS. The ALAS log then shows `OCR backend: mxnet via Mac hook, capture on` at the first OCR.

Rollback: set `ALAS_OCR_CAPTURE` to `0` in `.local/alas-env.json` and restart ALAS (hook becomes inert), or `git revert` this commit.

## 2026-11-06: 24 h CPU/memory baseline (MXNet OCR)
Recorded 2026-11-05 02:24 to 2026-11-06 02:22 local by `.local/profile/start-baseline.command`; data in `.local/profile/out/*-20261105-022305.csv`. CPU % is of one core, sampled each minute.

| Process | CPU mean | CPU p95 | RSS median | RSS max |
|---|---|---|---|---|
| ALAS scheduler worker | 2.0% | 7.4% | 911 MB | 1,090 MB |
| All ALAS processes | 3.9% | 9.3% | 1,046 MB | 1,232 MB |
| MuMu | 18.2% | 59.9% | 163 MB (closed when idle) | 7,001 MB |

122 tasks ran for 7.6 h of wall time and used 1,465 worker CPU-seconds: OpsiHazard1Leveling 39%, Main2 28%, Commission 9%, Restart 4%, everything else under 4% each. The 04:30 worker restart worked (two worker PIDs).

PyO3 plan Phase 0.5 (upper bound for the DroidCast RGB565 decode): 7.6 h of tasks x at most 3.3 frames/s (ScreenshotInterval 0.3) x 2.7 ms (droidcast.py comment, unmeasured) = at most about 243 CPU-seconds, i.e. up to about 17% of task CPU. That does not rule the decode out against the 5% bar, but in absolute terms it is at most about 0.3% of one core averaged over the day, against MuMu's 18%.

## 2026-11-05 (2): shared launcher environment, test runner, baseline recorder
Groundwork for the ONNX OCR / Rust supervisor / PyO3 plan; ALAS behaviour is unchanged.

- `.local/alas-env.json` now holds the environment ALAS runs with (PATH, `OMP_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `MXNET_CPU_WORKER_NTHREADS=1`, ...). `.local/alas_env.py` loads it for `.local/alas-background.py` and the test runner, and falls back to identical built-in values if the file is missing or broken (with a note in `.local/alas-background.log`). Edit the JSON, then Stop ALAS and Start ALAS, to change a variable.
- `.local/run-tests.sh [pytest args]` runs the suite with that environment. pytest is installed on first use into `.local/test-deps` (ignored by git), so the runtime env is untouched. Baseline from 2026-11-03: 1833 passed, 99 ScreenshotNotFound-only failures.
- `.local/profile/start-baseline.command [hours]` starts a background recorder (default 24 h) that writes per-minute CPU/RSS of the ALAS worker, the whole ALAS process tree and MuMu, plus per-task worker CPU-seconds, to `.local/profile/out/`. It only reads process stats and logs. Stop early with `pkill -f task-cpu-sidecar.py`.

Rollback: `git revert` this commit; the launcher returns to its hard-coded environment.

## 2026-11-05: local Mac fixes committed
The previously uncommitted local work was committed on `mac-local` as four commits, with no code changes: `6f9675a2` WindowServer-crash recovery (launcher `stale`, fresh-process display probe, Recover ALAS.command), `39369b34` MuMu Pro reconnection wait and the Minimize Emulator Window setting, `0bce0cba` restart the game on an unknown page, `749cfe4f` OpSi storage-enter fix (touches upstream `storage.py`, `globe_operation.py`, `os_handler/assets.py`; drop it if upstream ships its own fix). Pre-commit state: tag `mac-before-commit-local-fixes-2026-11-05`. Any one group can be undone with `git revert <sha>`. Future upstream merges no longer need to carry uncommitted work.

## 2026-11-03 (2): upstream d75701b0 installed
Merged 5 upstream commits (island recipe/production/exchange fixes, OpSi shifted fog buttons, EXP retry throttle) as 35144f99. Tests 1833 passed / 99 ScreenshotNotFound-only failures (identical to pristine upstream); Mac unittest set 58 OK. Local fixes re-verified. Server restarted idle (PID 10126), scheduler left stopped. Gameplay unverified. Rollback: .local/update-backups/2026-11-03-d75701b0/ROLLBACK.txt.

## 2026-11-03: upstream acbeec33 installed
Merged 3 upstream commits ([JP] storage logger use, remove month-end Abyssal cooldown, island dock anchor) as f7ef9600. Tests 1820 passed / 94 ScreenshotNotFound-only failures (identical to pristine upstream); Mac unittest set 58 OK. Local fixes (incl. OpsiVoucher storage fix) re-verified. Server restarted idle (PID 4687), scheduler left stopped. Gameplay unverified. Rollback: .local/update-backups/2026-11-03-acbeec33/ROLLBACK.txt.

## 2026-11-01 (2): upstream bc4fa3fd installed
Merged 4 island commits (dock green anchor, recipe grid anchor, [TW] transport assets). Tests 1810 passed / 90 ScreenshotNotFound-only failures (same as upstream). Server restarted idle (PID 1153), scheduler left stopped. Gameplay unverified. Rollback: .local/update-backups/2026-11-01-bc4fa3fd/ROLLBACK.txt.

## 2026-11-01 upstream cdd4a737 installed

Merged official upstream cdd4a737 (island recipe/dock/exchange, TW island transport, EventShop EN, push-notify fix) as 4e08b311. Offline tests match pristine upstream (only ScreenshotNotFound failures). Server restarted (PID 80016); scheduler was stopped and left stopped. Rollback: see `.local/update-backups/2026-11-01-cdd4a737/ROLLBACK.txt`. Gameplay unverified.

## Upstream update (2026-10-30)

Merged 7 official commits through `163887a8` in merge `a20d6c97`: island dock
refactor, high-emotion characters allowed for island production, redundant
production empty-slot check removed, island exchange ends after get-items,
IslandProductionPlanner inherits ModuleBase, the [TW] Tempesta and the Corridor
of Fog event, and `Manjuu.png` renamed `Workerjuu.png`. No dependency, deploy,
device, webui, `alas.py` or `gui.py` changes upstream, and no macOS fixes were
needed. Uncommitted local work (`alas.py`, background launcher, MuMu/awake
changes and tests) was kept unchanged.

Validation: 1,730 tests passed. 70 screenshot-golden tests fail with
ScreenshotNotFound because upstream keeps `collection/` out of git; the same 70
fail on pristine upstream. Imports, changed Python files, asset references,
XML/EXSLT, Impact OCR 12345 and pip check passed. Gameplay with the new code is
not verified offline.

Staged at 18:41 while OpsiDaily was running; installed and activated
2026-10-30 18:58 local time with Stop/Start after the scheduler was stopped
manually. The scheduler was left stopped. Pre-update tag:
`mac-before-update-2026-10-30-163887a8` (`14948c54`). Backups and logs:
`.local/update-backups/2026-10-30-163887a8/`.
Rollback: Stop ALAS, run `git revert -m 1 a20d6c97`, then Start ALAS.

## Upstream update (2026-10-28)

Merged 5 official commits through `672aeed1` in merge `54afe526`: island
transport templates and `_2` icon matching, island collect waits for dock
loading, dock Manjuu scan retries, supply pack swipe search, and the minigame
skip reverted. No dependency, deploy, device, webui, `alas.py` or `gui.py`
changes upstream, and no macOS fixes were needed. The uncommitted MuMu recovery
change in `alas.py` was kept as local work.

Validation: 1,585 tests passed. 69 screenshot-golden tests fail with
ScreenshotNotFound because upstream keeps `collection/` out of git; the same 69
fail on pristine upstream. Imports, changed Python files, asset references,
XML/EXSLT, Impact OCR 12345 and pip check passed. Gameplay with the new code is
not verified offline.

Staged at 20:11 while tasks were running; installed and activated 2026-10-28
20:15 local time with Stop/Start while the scheduler was stopped. The scheduler
was left stopped. Pre-update tag: `mac-before-update-2026-10-28-672aeed1`
(`02cc5394`). Backups and logs: `.local/update-backups/2026-10-28-672aeed1/`.
Rollback: Stop ALAS, run `git revert -m 1 54afe526`, then Start ALAS.

## Update by Claude button (2026-10-27)

Commit `3e0fcf94` adds an **Update by Claude** button next to Check update on
the Updater page (macOS, only when `/Applications/Claude.app` exists). It opens
`claude://code/new` in the Claude app with this checkout as the folder and the
prompt "Run the alas-upstream-update skill for this ALAS checkout." Press
Return in Claude to start it. The skill lives in
`~/.claude/skills/alas-upstream-update/SKILL.md` (outside git) and follows the
same checks, backups, idle-only install and rollback records as the update
below. Keep the Worktree toggle off; the skill always targets this folder.
Code is in `module/webui/claude_update.py`; the web page shows it after Stop
ALAS and Start ALAS. To remove it: `git revert 3e0fcf94`.

## Upstream update (2026-10-27)

Merged 20 official commits through `02f8265e` in merge `9118a816`. Adds island transport (CN/EN/JP), a pure-Python backport of
SciPy `milp` for the island production planner, STRATEGY_OPENED and
RESET_AVAILABLE fixes, and info-bar handling in the shop. The backport also runs
on this Mac's SciPy 1.10.1 and matched SciPy's own HiGHS on a smoke problem.
No dependency or macOS adapter changes were needed; the uncommitted MuMu
recovery change in `alas.py` was kept as local work.

Validation: 1,581 tests passed. 67 screenshot-golden tests fail with
ScreenshotNotFound because upstream keeps `collection/` out of git; the same 67
fail on pristine upstream. Imports, 52 changed Python files, 4,503 asset
references, XML/EXSLT, Impact OCR 12345 and pip check passed. Gameplay with the
new code is not verified offline.

Installed and activated 2026-10-26 21:47 local time during an idle wait using
Stop/Start; the running `alas` scheduler was resumed through `config/reloadalas`.
Pre-update tag: `mac-before-update-2026-10-27-02f8265e` (`627c09d4`).
Backups and logs: `.local/update-backups/2026-10-27-02f8265e/`.
Rollback: Stop ALAS, run `git revert -m 1 9118a816`, then Start ALAS and start
the scheduler. Keep the Mac environment and local lifecycle/awake changes.

## Memory and reliability changes (2026-10-21)

Three commits on `mac-local` after `c1332642`:

- `46efeda8` The scheduler worker restarts itself once a day. When it has
  lived past 04:30 and is waiting with the emulator closed, it exits with code
  75 and the web process starts a fresh worker, which returns allocator and
  MXNet/OpenCV memory to macOS. The separate `multiprocessing.Manager` process
  is gone; log queues are plain multiprocessing queues, one per worker start.
  Running schedulers are listed in `config/runningalas`.
- `fcc84923` `gui.py` restarts the web server if it exits unexpectedly
  (10 s, 30 s, 60 s, 120 s, 300 s back-off, at most 5 times per hour), stops
  orphaned workers first, and resumes the schedulers in `config/runningalas`.
  Stop still stops everything; a fresh Start clears `config/runningalas`.
- `4fee3843` The web log stops rendering while its browser tab is hidden and
  redraws in full when the tab is shown again.

`TaskHoardingDuration` in `config/alas.json` was raised from 5 to 15 minutes
(settings file, not tracked by git). A luma pre-check for `Button.match` was
tried and not kept: on 60 saved screenshots it changed 16 of about 3 million
match results. Button images were already cropped on load, so no asset cache
change was needed.

Validation: 1,449 tests passed (1,426 before, plus new tests for worker
restart, watchdog and hidden-tab log). The running server picks these up only
after Stop ALAS and Start ALAS. To undo one change, stop ALAS and
`git revert <commit>`.

## Upstream update (2026-10-20)

Current checkout: `/Users/yuhua/Downloads/alas2/alas`, branch `mac-local`.
Merged three official commits through `2fc8c1ca` in merge `6c8467f`.
The update cleans island-shop product-name OCR noise and retries only when
no products are recognized, retaining slot positions for unrecognized items.
No dependency or macOS adapter changes were required.

Validation: baseline 1,413 tests; merged 1,426 tests passed, including 13 new
upstream OCR cases. Native imports, XML and numeric OCR passed, all 7,192
generated asset references exist, changed Python compiles, and pip check passes.
The existing runtime/model warning remains; offline checks do not prove gameplay.

Pre-update tag: `mac-before-update-2026-10-20` (`6394a75b`).
Settings backup and validation: `.local/update-backups/2026-10-20/`.
Rollback this update: stop ALAS, run `git revert -m 1 6c8467f`, then start ALAS.
Keep the Mac environment and local lifecycle/awake changes intact.

## Upstream update (2026-10-19)

Current checkout: `/Users/yuhua/Downloads/alas2/alas`, branch `mac-local`.
Merged 13 official commits through `44f8f44a` in merge commit `0136dda`.
Updates cover fleet selection under info bars, shop amount controls, war archive
scrolling, island loading/OCR, combat UI detection, and Taiwan private quarters.
No dependency or macOS adapter changes were needed. Existing MuMu/BlueStacks
lifecycle, awake/desktop waiting, native ARM environment, and CPU limits remain.

Validation: 1,413 tests passed before and after the merge; all 7,192 generated
asset references exist; changed Python compiles, device/web and updated-module
imports, native XML and numeric OCR passed; pip reports no broken requirements.
Full gameplay remains separate from these offline checks.

Pre-update source tag: `mac-before-update-2026-10-19` (476e0bf3).
Settings backup and validation logs: `.local/update-backups/2026-10-19/`.
To undo only this update, stop ALAS, run `git revert -m 1 0136dda`, and start
ALAS again. Keep the bundled Mac dependencies and automatic installer settings.

## Upstream update (2026-10-15)

Current checkout: `/Users/yuhua/Downloads/alas2/alas`, branch `mac-local`.
Official upstream changes through `56e6ce0b` are merged in `f8ca212`.
This includes the temporary minigame skip for the October 15 game-client bug,
the English research reward fix, and shared asset cleanup. No dependency or
additional macOS adapter changes were needed. Existing MuMu/BlueStacks lifecycle,
Mac awake/desktop waiting, CPU limits, native ARM environment, and settings
are retained. Earlier paths and installed revisions below are historical.

Offline validation: 1,413 tests passed before and after the merge; all 7,184
generated button file references exist; native device/web imports, XML, numeric
OCR using the model's documented Impact font, and dependency consistency passed.
The generated OpenCV Hershey-font OCR probe read 12345 as 12545; that probe is
outside the model's documented fonts. Full gameplay is not established by these
checks. The existing MXNet model-version and SciPy deprecation warnings remain.

Tag `mac-before-update-2026-10-15` preserves the pre-update source including
previously uncommitted awake/desktop changes. The update backup under
`.local/update-backups/2026-10-15/` contains settings, original source changes,
and verification results; the runtime environment was not replaced.
To undo only this upstream merge, stop ALAS, run `git revert -m 1 f8ca212`,
then run `Start ALAS.command`. Keep automatic dependency replacement disabled.

## Experimental MuMu Pro 1.4.11 lifecycle (2026-10-10)

Select emulator type `MuMuPlayer` and idle action `Quit Emulator` for a
single MuMu Pro Android instance on macOS. The existing BlueStacks support
remains available when MuMuPlayer is not selected. ALAS stays running, closes
the MuMu Android instance during idle time, then opens the manager and presses
its Start Android Device control before a task becomes due. The lightweight
MuMu manager may remain open; the Android instance is the part shut down.

This requires an awake, unlocked graphical session and Accessibility permission
for the launcher/script runner. macOS may also require Automation permission
for System Events and MuMu. A launch from Terminal can have different permission
attribution from a launch through ChatGPT. Unexpected dialogs, a changed UI,
multiple instances, or missing permission stop startup with an error. Android
and the configured game package must become ready within 180 seconds; quitting
has a 30-second limit and never force-kills processes. Stop cancels polling;
an already executing UI/ADB command finishes within its command timeout.

The current adapter recognizes the single `0` instance in MuMu host settings
and local ADB ports. Because MuMu can change ports on every launch, ALAS reads
the current port from MuMu host settings, waits on that address, and saves it
to the profile before initializing the device. It uses the installed `/Applications/MuMuPlayer.app`.
To disable it, select `Close Game` as the idle action and start MuMu manually.

## Preserving Mac fixes when updating (2026-10-09)

The active installation is `/Users/yuhua/Downloads/alas` on local branch
`mac-local`. Official changes through `7d6a415e` have been merged into this
branch. Earlier installation-path notes below are historical.

Local fixes, launchers, Mac dependency manifests, and regression tests are
saved in commit `0757d274a`. Tag `mac-before-update-2026-10-09` marks that
pre-update source state. The bundled environment and personal settings remain
local files; retain the full-folder backup for those.

Automatic installation and dependency replacement remain disabled in
`config/deploy.yaml`. Do not enable AutoUpdate or use the built-in installer
for this custom branch: its hard reset can erase local commits. The GUI also
skips version comparisons when it sees a local custom commit, so its
“up-to-date” status is not authoritative for this branch.

For future updates, stop ALAS, confirm the branch is `mac-local`, and commit
any new source customizations. Then use system Git from this folder:

```sh
/usr/bin/git fetch origin master
/usr/bin/git log --oneline HEAD..origin/master
/usr/bin/git merge --no-ff --no-commit origin/master
```

Review and resolve any conflicts; never resolve them wholesale by discarding
the Mac side. Check upstream dependency changes against the Mac environment.
Run the tests under `tests/device`, `tests/performance`, and `tests/combat`
with pytest, then commit the merge and run `Start ALAS.command`. The test
runner can live in a temporary external directory; it need not alter the
runtime environment. If an uncommitted merge cannot be resolved safely,
`/usr/bin/git merge --abort` returns to the pre-merge source state.

Verification for this update: all 106 local regression tests pass, pip reports
no broken requirements, and native OCR correctly recognizes a generated
12345 image. Game interaction is not part of these offline tests.

## Automatic emulator lifecycle (2026-10-03)

Choose **Optimization → When Task Queue is Empty → Quit Emulator** to let the
ALAS scheduler manage BlueStacks Air. This option is enabled for the `alas`
profile. Restart the ALAS server and start the scheduler to load the new code.

When a task becomes due, ALAS opens BlueStacks Air if it is closed, waits for
Android and the configured game package to become available, then schedules
game login before the task. An already running emulator is reused. When no
tasks are due, ALAS quits BlueStacks Air and keeps waiting in the background.
The existing task-hoarding interval still applies. If every task is disabled,
ALAS keeps the emulator closed and watches for configuration changes.

This mode supports the default BlueStacks Air instance on macOS, identified by
the configured localhost serial and its port in BlueStacks' host configuration.
The Windows emulator instance name/path fields do not control this mode. It
does not require error handling to be enabled for normal scheduled startup;
the existing error-recovery behavior remains available separately.

Startup is limited to 180 seconds. Quit first requests normal shutdown and
waits up to 30 seconds; an exit confirmation or unresponsive application uses
the existing verified BlueStacks process shutdown fallback. Failures are
reported rather than running tasks against an unavailable emulator. ALAS
itself must remain running, and the Mac must remain awake, to launch future work.

If macOS fails to resolve the application-ID status query, ALAS checks the
running application list through AppKit before deciding whether to launch or
quit BlueStacks. Both checks share the existing timeout, and startup remains
cancellable. Failed commands now include their macOS/ADB diagnostic output in
the log so a future failure reports its cause, rather than only an exit code.

Select **Close Game**, **Goto Main Page**, or **Stay There** to return to the
previous idle policies. Verification uses simulated application and Android
commands; the live emulator is not interrupted by the tests.

Installed at `/Volumes/new volume/alas` for Apple silicon.

## Open and stop

Double-click `Start ALAS.command` in Finder. It starts ALAS as a detached background process and opens http://127.0.0.1:22267/ in your browser. Once it reports that ALAS is running, you can close Terminal, Codex, and the browser. Reopening Start opens the same running server without creating another instance.

Click Start inside the ALAS web interface to run the scheduler. Closing the browser leaves that scheduler running. Double-click `Stop ALAS.command` to stop the server and its ALAS workers. The emulator remains open.

To launch without opening a browser, run `./"Start ALAS.command" --no-browser` from this folder. Reopen the web address whenever you need the controls.

After logging out or restarting your Mac, run Start again and start the scheduler in the web interface. Keep the Mac awake and the emulator running for automation to continue.

The launcher helper, process identity file, and lock live in `.local`; no service or login item is installed. The launcher starts a new process session with redirected input/output, so closing its parent app does not stop ALAS. Normal ALAS logs remain in `log/`, with startup errors in `.local/alas-background.log`. The previous foreground launcher is backed up as `.local/Start-ALAS.before-background.command` (use Stop first, then copy the backup to the project root as `Start ALAS.command` to restore it).

The external volume must remain connected. This installation is tied to its current folder path.

## Device setup

The current profile uses BlueStacks at 127.0.0.1:5555, with ADB screenshots and minitouch controls. Keep BlueStacks running with Azur Lane available before starting the scheduler. Port 5037 is the ADB server port, not the emulator device address.

## Installation details

- Official repository: https://github.com/LmeSzinc/AzurLaneAutoScript
- Installed revision: c0476fb
- Native ARM Python 3.8.19 and MXNet 1.5.1, following the Mac environment linked by the project's wiki.
- Local dependencies and Google platform tools are in `.local`.
- Runtime configuration is in `config/deploy.yaml`; game settings are in `config/alas.json`.
- Interface is English and listens only on 127.0.0.1:22267.
- Automatic updates and automatic dependency installation are disabled to preserve Mac compatibility. The standard requirements file targets older Windows packages; do not install it over this environment.
- Mac package requirements: `.local/requirements-mac.txt`. Installed versions: `.local/requirements-installed.txt` and `.local/conda-explicit.txt`.
- Conda's OpenCV-specific `config-3.8.py` was moved to `.local/opencv-conda-config-3.8.py.disabled` so the matching pip OpenCV 4.8.1 binary loads. Restoring Conda OpenCV may require repeating this adjustment.
- MXNet emits a model-version warning (model 1.6 / runtime 1.5.1); the actual numeric OCR test passed.

Verified at installation: dependency consistency, web interface and settings page, and OCR recognition of a generated numeric image. Local recovery changes are described below.

Repair: replaced the lxml 5.1.0 pip wheel (missing native XML/EXSLT symbols) with Anaconda ARM lxml 4.9.2. Verified XML parsing, XPath, EXSLT date transformation, and ALAS Device module import. Keep lxml supplied by Conda.

## CPU optimization (2026-09-25)

The background launcher helper (`.local/alas-background.py`) sets OMP_NUM_THREADS=2, OPENBLAS_NUM_THREADS=2 and MXNET_CPU_WORKER_NTHREADS=1 before Python starts. These settings are inherited by ALAS worker processes. Use Stop and then Start to apply environment changes; reopening Start while ALAS is already running does not change its environment.

A repeated 100-image numeric OCR benchmark measured about 89% lower process CPU time with similar elapsed time. This is a small-image OCR result, not a whole-application or emulator saving. Map detection and full gameplay still need observation.

To revert the CPU limits, remove those three entries from `environment.update` in `.local/alas-background.py`, then use Stop and Start. The original foreground launcher without the CPU limits is saved as `.local/Start-ALAS.before-thread-limits.command`.

## BlueStacks Air error recovery

With ALAS error handling enabled (`Alas.Error.HandleError`, already enabled in this profile), game-stuck, too-many-clicks, game-client-bug, and map-detection errors now attempt to quit and reopen BlueStacks Air. This includes Operation Siren zone-name recognition failures such as `Unable to find OS globe zone: 补给`. Restarting allows another attempt; it does not correct a persistent OCR or screen-recognition problem. ALAS waits for Android to finish booting and for the game package to become available, recreates its device connection, and schedules the normal game restart/login task.

Recovery uses BlueStacks' registered application identifier, so the app can remain at `/Volumes/new volume/application/BlueStacks.app`. macOS may request permission for ALAS/Python to control BlueStacks. After requesting Quit, ALAS waits up to 30 seconds for the app to exit. If the exit confirmation dialog or a freeze prevents this, it verifies the BlueStacks executable's bundle identity and terminates that process, escalating to force quit after 5 seconds if needed. It waits for process exit before reopening, then allows up to 180 seconds for Android readiness. If stopping or reopening fails, ALAS stops and logs that human intervention is needed. Each external command also has a timeout.

Each handled error makes one restart attempt. The scheduler's existing three-failure limit remains in effect. Connection failures during device initialization also get one recovery attempt followed by one initialization retry. At runtime, a request for human intervention attempts recovery only if the configured default BlueStacks instance is disconnected. Offline detection reads the default instance's port from `/Users/Shared/Library/Application Support/BlueStacks/bluestacks.conf`, so it does not depend on Android responding. Other errors retain their existing handling.

Use `Stop ALAS.command`, then `Start ALAS.command`, and start the scheduler in the web interface to load this code. Automated recovery tests simulate macOS and Android commands. A live disconnected-emulator recovery was also verified on 2026-09-26: BlueStacks reopened and Android and the configured game package became available.

The exit-confirmation fallback was verified live the same evening: the normal quit request failed, ALAS terminated the verified BlueStacks process, reopened the app, and confirmed Android/game readiness.

## System reinstall recovery (2026-09-27)

The project-local Python environment survived the reinstall. The replacement BlueStacks instance reports Android 13 (SDK 33), which this ALAS revision excludes from DroidCast selection. Automatic screenshot selection failed while its Android automation helpers were missing. Restored atx-agent, minitouch, and the UIAutomator helper packages from the existing local cache. Set the screenshot method to ADB and retained minitouch controls. Verified 1280×720 capture and the minitouch connection on the new instance.

The pre-repair settings are saved at `.local/alas-before-reinstall-repair-2026-09-27.json`. Continue using `Start ALAS.command`, then Start in the web interface. The Python runtime is bundled in `.local/env`; missing Apple command-line developer tools do not prevent this launcher from running. Full gameplay is separate from the connection and startup checks.

## macOS idle sleep and MuMu desktop waiting (2026-10-11)

The ALAS scheduler now holds a `caffeinate -i` assertion while running, including
idle task waits. It releases the assertion when the scheduler exits; the guard
also follows the worker PID so a killed worker cannot leave it behind. This
prevents automatic system idle sleep, without changing system settings or
preventing an explicit Sleep, logout, or screen lock.

Before launching MuMu, ALAS waits for the current user's console session to be
unlocked and the display awake. Time spent waiting does not consume the startup
timeout, and Stop cancels the wait. If the desktop becomes unavailable during
the Start-button search, ALAS pauses that search too. An already running emulator
can continue through ADB without desktop interaction. Permission errors and a
missing Start button on an available desktop still report a startup failure.

After updating these files, stop and restart the ALAS server to load the change.
Click Start in the web interface to run the scheduler and activate the guard.
