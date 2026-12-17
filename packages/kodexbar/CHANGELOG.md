# Changelog

All notable fork-specific changes are documented here.

## Unreleased

### Added

- A tick on each quota bar marks how much of the window has passed, refreshed every 30 seconds while the popup is open. Toggle **Mark elapsed time on quota bars** in Preferences under Popup.

### Changed

- A quota that is past its elapsed-time tick turns amber on the panel dot, the popup bar and its percent, even below the usual 50 % (panel) or 65 % (popup) threshold. At that pace it runs out before the reset. The thresholds still decide first, and a window without timing keeps the plain thresholds.

## 0.12.19, 2026-10-27

### Added

- A verified shared quota shows once as The X Subscription, with the product breakdown inside a single bar. Long product legends wrap instead of being cut.
- Period badges follow the real period: W for unified weekly Cursor plans and M for legacy monthly plans.

### Fixed

- Live readings win over cached ones, account numbers stay unique and the Grok prepaid balance stays visible.

## 0.12.18, 2026-10-01

### Fixed

- The last provider in the panel strip no longer folds into +1 when the panel has room for it. Under fractional scaling Plasma can give the applet a pixel less than it asked for, and the strip used to hide the last chip over that pixel. The strip now fits against the real chip widths and keeps the extra pixels only in its size request. A chip that was measured before its layout settled is measured again, so the request no longer stays too small (#67). Thanks @mantis5x5!
- The panel +N control opens the hidden CLI. It stays inside the strip so the click is not lost at the edge.
- Signing in again reloads that provider when the terminal closes, instead of leaving the old sign-in error on screen. Claude's button runs `claude auth login`, which is the command that actually signs in.
- A Claude or Cursor rate limit keeps the last good quota on screen. Cursor stays on the slow pass. Claude is read every minute from the utilization Claude Code saves locally, so the panel follows real use without calling the rate-limited usage endpoint.
- A held quota with a real percent keeps its usage color on the panel. Gray is only for a chip that has no number.

## 0.12.17, 2026-09-21

### Fixed

- The panel strip no longer paints over the task manager and system tray when many CLIs are installed. Up to four providers keep the full quota text. With more than four, each CLI shows one number, and whatever still does not fit folds into a +N button. The strip width is measured once, so the panel does not keep resizing and overlapping itself.

## 0.12.16, 2026-09-21

### Fixed

- No widget changes. Release carries the Muse Code provider.

## 0.12.15, 2026-09-21

### Added

- Muse entry with its own icon, label, and message counts in the compact strip.

## 0.12.14, 2026-09-21

### Fixed

- Icon asset coverage is now asserted by an automated test.

## 0.12.13, 2026-09-21

### Fixed

- No widget changes. Release rebuilds the Windows tray with its missing module.

## 0.12.12, 2026-09-21

### Fixed

- No widget changes. Release carries the multi-size Windows icon and Linux launchers.

## 0.12.11, 2026-09-20

### Changed

- The popup drops the parked Local models tab and shows Skills as a read-only inventory with plain-language states and per-skill provider details.

## 0.12.10, 2026-09-13

### Fixed

- Provider marks use a themed mask so they follow Plasma light and dark panels instead of a baked black or white fill.

## 0.12.9, 2026-09-13

### Added

- Devin compact label `Dv`, Daily window, and provider icon for Cognition remaining percents.

### Fixed

- Restore Defaults and the compact "show all" toggle keep Hermes, OpenCode Go, and Devin in the default provider order instead of dropping back to the old four-provider list.

## 0.12.8, 2026-09-10

### Fixed

- Keep Hermes in the popup provider list so the compact `Hm` chip opens its panel.

## 0.12.7, 2026-09-10

### Added

- Hermes compact label `Hm`, Monthly window, and provider icon for Nous Portal remaining credits.

## 0.12.6, 2026-08-30

### Added

- Native DEB and RPM packages for Debian 12, Ubuntu 22.04 and 24.04, Fedora, and RHEL 9 or 10 compatible systems.
- A dedicated `.el9` RPM keeps the RHEL 9 Python 3.11 runtime distinct from the Fedora and RHEL 10 package.
- A shared system payload for the Plasma widget, quota engine, panel and tray adapters, local model drivers, icons, licenses, and documentation.
- A download landing page and a discreet PayPal tip link in the widget About page and popup footer.

### Changed

- Local OpenCode Go usage is labeled as estimated instead of implying a provider-reported quota.
- Public installation guidance now covers AUR, release DEB and RPM assets, and the portable user-local installer.

### Fixed

- Root `./install.sh` no longer requires `kpackagetool6`. Without Plasma it still installs the data engine, tray, and panel tools for GNOME, COSMIC, Hyprland/Waybar, and XFCE.
- The missing-engine setup card picks `paru -S kodexbar-suite` on Arch family systems and the portable repository installer on other distros.
- `./install.sh` now requires Python 3.10 or newer and warns when `~/.local/bin` is missing from `PATH`.
- Plasma reload after a user-local install resolves `qdbus6` from common distro paths, not only `/usr/bin/qdbus6`.

## 0.12.5, 2026-08-08

### Added

- Multi-account profile identity from the engine: stable `profileId` cache and selection keys (`codex:work`), popup tabs like `Codex · Trabajo` when a profile label is present, and profile-aware seed reconciliation so removed profiles leave the cache.
- **Accounts** page in Preferences (same Signal Console chrome as General) to add, sign in, or remove extra Codex/Claude accounts without editing JSON. **Manage AI accounts** opens that page.
- The compact panel grows with every provider and account block instead of clipping later chips under a fixed 520px width.
- Native Cursor provider: monthly billing-cycle quota (M badge) with Auto and API splits, the official logo, and compact label `Cr`.
- Native OpenCode Go provider: official mark, compact label `Og`, and inclusion in the default compact provider order.
- Dual color palette so the widget follows the system light or dark theme.

### Fixed

- Show the provider error instead of the last cached quota when the failure is permanent, such as an expired subscription or revoked access. Transient failures (network, timeout, invalid response, rate limit) still keep the last good state visible.
- Reduce the fixed Signal Console height from 560 to 400 pixels, preserving a stable window across providers while dense content scrolls vertically.
- Restore a compact provider identity row, optional provider-specific details, and the official provider logo without bringing back the oversized hero or duplicate provider switcher.
- Remove compact provider hover tooltips so they never cover adjacent taskbar icons.
- Reload active Plasma sessions automatically after package or manual upgrades when KodexBar is already present on a panel.
- Declare the compact provider delegate index explicitly so Plasma does not emit runtime reference errors after reloading the updated widget.

## 0.12.1, 2026-07-27

### Changed

- Make every compact provider block open its exact provider and account, including duplicate accounts and provider errors.
- Use the compact panel strip as the single provider selector and keep the operational footer anchored to the bottom of the fixed viewport.

### Fixed

- Remove the redundant provider hero and bottom provider switcher from the quota surface.
- Restore the packaged purple K product mark in the global bar.
- Give the full representation explicit 520 by 560 geometry in addition to Plasma layout constraints, preventing provider content from changing the popup height.

## 0.12.0, 2026-07-27

### Added

- Add a compact Skills matrix with per-provider checkboxes, provider and global safe selection, mixed-copy states, locked conflicts, and one batch preview before apply.
- Add the selected Signal Console visual system with labeled global navigation, a focused provider hero, grouped quota rows, condensed spend, and a bottom provider selector in a 520 by 560 popup.
- Add one packaged Tabler icon family for global navigation, local model groups, settings navigation, and utility actions.
### Changed

- Keep the popup at a fixed 520 by 560 viewport across Providers, Local models, and Skills.
- Rework Skills as a skill-first operational matrix with real provider marks, a global checkbox, per-provider selectors, status column, and persistent Preview and Apply actions.
- Rework Local models and Preferences with the same dark surfaces, readable type scale, 44-pixel action targets, and consistent icon language.

### Fixed

- Fix the Plasma expanded-state handler so it no longer relies on deprecated injected signal parameters.

## 0.11.0, 2026-07-24

### Changed

- Keep the 15-minute cost summary cadence while the local engine refreshes from appended Codex and Claude session bytes. A contained upstream full scan now refreshes the cost anchor at most once every 6 hours.

## 0.10.1, 2026-07-24

### Fixed

- Separate cost-summary refreshes from the 60-second quota cycle. Cost refreshes at most every 15 minutes and when the popup opens after that TTL.

## 0.10.0, 2026-07-23

### Added

- Add the minimal icon-only Local models popup tab, periodic refresh, vertical-only activity list, state labels, honest throughput display, and safe runtime controls through `local-ai`.

### Changed

- Preserve the separate AI CLI Control terminal menu and all provider account, quota, source, status, cost, cache, error, and compact-strip surfaces when switching tabs.
- Put the deduplicated resident inventory in a distinct In memory section above the unmounted model groups in the full tab and AI CLI Control popover.
- Show RAM as well as VRAM when available, and label loaded models with uncertain activity honestly instead of calling them idle, with the same reserved label width in both local surfaces.
- Rename the public product to KodexBar Suite while preserving the technical plugin ID `org.kde.plasma.kodexbar` and upstream KodexBar attribution.

## 0.9.4, 2026-07-22

- Use compact Antigravity labels `S` and `W` for the Gemini five-hour and weekly windows, matching Codex and Claude.
- Order the default compact Antigravity block as `Ag S0% W0%` (five-hour before weekly). Explicit Claude/GPT selections keep `CW` and `C5h`.

## 0.9.3, 2026-07-22

- Limit default compact Antigravity quotas to the Gemini group (`GW`, `G5h`) so the taskbar block no longer truncates.
- Keep Claude/GPT model windows (`CW`, `C5h`) out of compact text and severity unless the selection names them explicitly (for example `antigravity.claude-gpt-5h`).
- Leave the popup unchanged with all four Antigravity model windows.

## 0.9.2, 2026-07-22

- Show Antigravity quotas as Gemini and Claude/GPT weekly and five-hour model windows, matching agy.
- Keep Antigravity five-hour limits out of generic Session and Weekly popup and compact rows.

## 0.9.1, 2026-07-21

- Show Credits and banked resets only when the remaining balance or count is greater than zero.
- Add an Extra usage row for Claude (On/Off, and balance when enabled and positive) driven by the native engine `extraUsage` field.
- Show Grok weekly usage once in the compact tray with badge `W` (secondary slot). Do not copy weekly into the Session/primary slot. Primary-only compact selection still shows Grok weekly as `W`.
- Render Grok weekly as a single segmented bar (Build/API/Imagine composition points) with a legend, instead of independent surface bars.
- Treat a zero credit balance as absent for the empty-state check so "No usage reported" still appears.

## 0.6.0, 2026-07-16

### Fixed

- Retry only startup providers that report a transient network, timeout, or invalid-response failure and have no cached data, once after five seconds.
- Keep rate-limit, authentication, entitlement, and permanent failures on the configured refresh cadence.
- Preserve the exact provider failure in the popup after the retry is exhausted.

## 0.5.0, 2026-07-14

### Added

- Add a dedicated dark KodexBar Suite Preferences window with live compact-panel preview, editable data source and refresh settings, provider chips, global shortcut capture, and project attribution.

### Changed

- Open the dedicated preferences window from the popup gear while retaining Plasma's native Configure action in the widget context menu.

## 0.4.0, 2026-07-14

### Added

- Use the installed `kodexbar-quotas` engine before upstream `codexbar` when the command setting remains at its default, retrying upstream only when the engine command is unavailable.

## 0.3.4, 2026-07-14

### Added

- Add a guarded Configure button to the popup header that opens the standard Plasma widget configuration dialog.

## 0.3.3, 2026-07-14

### Changed

- Replace the inherited OpenAI app identity with the KodexBar K-meter mark across the popup and Plasma widget metadata.

## 0.3.2, 2026-07-14

### Fixed

- Reconcile the widget against the successful all-provider seed at startup and after every ten fast refreshes, no sooner than the configured Claude cadence, removing providers no longer returned by CodexBar from the panel, popup, cache, and future refresh cycle.
- Drop non-transient provider errors that report no available fetch strategy instead of creating permanent compact ERR blocks.
- Coerce the optional cost-source visibility binding to a boolean to avoid Plasma's undefined-to-bool warning.

## 0.3.1, 2026-07-14

### Added

- Retain the last successful provider-account usage when a later provider response fails, with a subtle cached indicator and neutral status dot.
- Query Claude on its own configurable cadence to avoid repeatedly requesting its rate-limited usage endpoint.
- Show available Codex banked rate-limit resets and their upcoming expirations in the popup.

## 0.3.0, 2026-07-13

### Added

- Faithful dark 520 by 560 popup with header, refresh control, provider tabs, status heading, source pill, metric hierarchy, progress bars, error state, empty state, loading state, and compact preview.
- Selectable provider-account tabs ordered as Codex, Claude, Grok, Antigravity, then every other enabled provider.
- Stable account ordinals in popup tabs and compact output.
- Width-safe compact block data shared by the actual panel and popup preview.
- Fixture coverage for popup ordering, active selection, default compact fields, errors, multiple accounts, extras, and elision.
- Supplied provider artwork for Codex, OpenAI, Claude, Grok, Antigravity, and Gemini.
- Bundled Manrope variable font and its SIL Open Font License.

### Changed

- Show only the active provider account in the popup without changing provider acquisition.
- Default compact quota selection to `primary,weekly`.
- Disable compact credits by default so the initial panel shows only primary and weekly usage.
- Use provider icons, status dots, separators, and bounded text in the panel representation.
- Keep Antigravity on its own provider icon instead of reusing the Gemini asset.
- Use short provider tab labels while keeping complete provider headings and stable account ordinals.
- Color compact and popup status dots from reported usage, including neutral unknown usage and shared warning and error thresholds.
- Treat clearly weekly extra-window badges as `W` while preserving deterministic badges for arbitrary extras.
- Rename the bundled Manrope file to a bracket-free package path.
- Set the package version to 0.3.0.

## 0.2.0, 2026-07-12

### Added

- Configurable ordered provider selection for the compact system tray summary.
- Independent compact quota selection with global and provider-qualified keys.
- Provider-grouped compact usage for selected primary, weekly, tertiary, and extra windows.
- One-time migration from the hidden legacy provider selection to compact provider settings.
- Deterministic fixture tests for ordering, filtering, quota selection, error retention, duplicate removal, and Gemini window normalization.
- English and Spanish documentation for installation, update, removal, attribution, and compatibility.
- Static validation and secret scanning workflows.

### Changed

- Keep every returned provider and detected quota in the popup regardless of compact panel selections.
- Acquire providers through the default CodexBar query so enabled-provider toggles are honored, while preserving repeated accounts for the same provider.
- Use the default CodexBar cost query instead of the slow all-provider override.
- Include tertiary and extra rate-limit windows in the `extras` compact key.
- Display reset-only standard windows in the popup with unknown usage marked correctly.
- Show `No selection` with a neutral icon for unmatched compact settings.
- Remove the automatic usage threshold for extra quotas shown in the compact panel.
- Distinguish Antigravity as `Ag` and Gemini as `Gm` in compact output.
- Distinguish repeated provider accounts with stable non-sensitive ordinals.
- Use minimum unique prefixes and duplicate ordinals for extra quota labels.
- Show provider-level cost summaries once and make popup provider chips horizontally scrollable.
- Present Antigravity as `Gemini (Antigravity)` in the popup.
- Normalize reversed primary and secondary windows only for Antigravity and Gemini.
- Use the Karasowl fork website while preserving tylxr as the original author.

### Preserved

- Original upstream Git history, MIT license, and screenshot.
- Provider-specific popup details, reset information, credits, status, and cost summaries.
