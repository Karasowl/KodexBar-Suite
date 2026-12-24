# Changelog

All notable changes to this project are documented in this file.

## Unreleased

### Fixed

- `kodexbar-quotas --help` shows the engine's own help and works without the CodexBar CLI. Before, it failed when `codexbar` was missing or could not start.
- The website, the install guides, and the package descriptions no longer say that OpenCode Go quotas work on their own. They need the CodexBar CLI, and the guides now say how to get it on each system.

## 0.12.20, 2026-12-23

### Added

- When the Claude usage endpoint gives no reading for an account, because it is rate limited with nothing saved or because it refuses the account with HTTP 403, the widget shows the weekly usage that Claude Desktop recorded for the same organization in the last hour, and the five-hour usage when Desktop recorded it. The entry is marked as Claude Desktop data with the time of the sample and keeps the original error. Linux only for now.

### Fixed

- When Anthropic rate limits the Claude usage endpoint, the engine waits as long as its `Retry-After` header asks, up to six hours, instead of asking again every five minutes while the account is still limited. The message now says when the next check runs and no longer asks for a Refresh that could not skip the wait.
- Background quota reads never open a browser. When a provider CLI could not renew its session, for example `agy` while the internet was down, it opened a Google sign-in tab on every refresh. Every browser opener of an upstream read, and of the background Claude Code refresh, now reaches a stub that only records the attempt. The engine stops that read and every process it started within a few seconds and reports a sign-in error, so the widget offers to sign in again. A timed-out upstream read also stops every process it started, so no `agy` keeps waiting in the background.
- A Claude row whose folder gets signed in to another row's account now says so, for example "C1 is signed in with C3's Claude account", instead of showing the other account's quota. That row is not read until it signs back in, and the quota it saved under the other account is dropped.
- "Sign in again" in the popup signs that row in to its own folder. Before, it always signed in to the default Claude folder, so pressing it on a second Claude row put that account in the first row and left the second row signed out. Codex and Grok rows get their own folder the same way.
- A sign-in opened from the popup or from Preferences runs in its own Konsole process. With "Run all Konsole windows in a single process" on and a window already open, the new window kept that window's environment, so one account could be saved in another row's folder.
- A Codex row whose credential file is not named `auth.json` no longer starts a guided sign-in. `codex login` always writes `auth.json`, so it replaced the account saved there. Grok rows already had this check.
- A Claude HTTP 403 marked `oauth_not_allowed_for_organization` now says that Anthropic does not allow OAuth sign-in for that organization, instead of a generic denial.

## 0.12.19, 2026-10-27

### Added

- Cursor and Grok are read as one weekly quota under The X Subscription. Grok decodes its current period and the full product composition (API, Grok Build, Grok Chat, Imagine, Grok Bot, Cursor and Bugbot). Unified Cursor plans read as a weekly shared quota without the second included budget, and legacy plans keep their two monthly budgets.
- A shared quota is only grouped when the xAI account and team are verified. Similar emails, equal percentages or equal resets never merge two accounts. Missing configuration or errors never turn into 0%.
- Isolated Grok profiles, so the local CLI account and the unified account can both be measured.
- Waybar, XFCE and the trays show the real period of each quota and no longer repeat a shared quota.

### Fixed

- Redirects to another origin no longer carry quota credentials.
- Removing an account only deletes files inside the managed provider directories.
- Quota caches and fallback sources are kept per account, so one account can no longer show another account's numbers.
- Credential and profile updates are serialized across processes. Adding or removing several accounts at the same time no longer loses a profile.
- The Claude usage cooldown is honored even when there is no cached quota yet.
- The first incremental cost record after the anchor is kept.
- Legacy account preferences go through the suite engine.
- The CLI installer picks the right checksum on ARM64.
- `ai recover` reads Claude conversations from `CLAUDE_CONFIG_DIR` when it is set.
- `ai recover` streams long transcripts and database copies with bounded memory, and its exports are created private without overwriting an existing file.
- Unreadable skills no longer stop `kodexbar-skills`, and shared sources are not hashed twice.
- The Linux tray refreshes off the GTK event thread, so the menu no longer freezes during a refresh.
- The Windows installer downloads into an isolated folder, checks the checksum of the installer built for that version, and reports installation failures. Uninstalling keeps the other entries in PATH.

## 0.12.18, 2026-10-01

### Fixed

- Claude and Grok no longer show a signed-out error when a usage request gets a transient HTTP 401 or loses a refresh race with the CLI. A dead refresh token still asks the user to sign in again.
- Claude's sign-in refresh uses the same JSON client id as Claude Code 2.1.280. The old metadata URL was rejected, so an expired access token could not be renewed.
- After Anthropic rate-limits that sign-in refresh, the engine waits three hours before asking again. Asking on every poll kept the block in place and left the last quota sitting on screen.
- Claude quota is read from the utilization Claude Code already stores after each reply. The usage endpoint is only asked when that local reading is older than five minutes, and at most once every five minutes.
- An expired Claude sign-in is renewed by Claude Code itself (`claude -p /cost`, which runs no model) before the engine tries its own refresh. Anthropic kept answering HTTP 429 to the engine's refresh for hours, so the panel showed a quota that was many hours old.

## 0.12.17, 2026-09-21

### Fixed

- No engine changes. Release carries the compact panel strip fix.

## 0.12.16, 2026-09-21

### Added

- Muse Code provider in `ai` with models and reasoning efforts from the local catalog, verified launch flags, and launcher self-update.

## 0.12.15, 2026-09-21

### Added

- Muse provider: today's message and token counts for the muse-spark family from the local OpenCode database, shown in the popup, panel, and compact strip.

## 0.12.14, 2026-09-21

### Fixed

- Linux app menus and icon caches refresh on install and upgrade.

## 0.12.13, 2026-09-21

### Fixed

- Windows tray bundle includes the runtime-loaded `json` module again, with a static check that pins every such module.

## 0.12.12, 2026-09-21

### Fixed

- Windows app icon packs 16, 32, 48, and 256px so the Start menu shows it.
- Linux app menus gain KodexBar Tray and AI CLI Control launchers.

## 0.12.11, 2026-09-20

### Added

- `ai` launches and updates OpenCode, Cursor, Hermes, Devin, Copilot, and Qwen alongside Codex, Claude, Grok, and Antigravity. Cursor opens the current folder and updates its extensions. Copilot uses verified `--reasoning-effort` and approval flags. Qwen launches with its configured model and updates itself.
- PowerShell one-line Windows installer in `packaging/windows/Install.ps1` with checksum verification and silent setup.

### Changed

- The local-ai monitor is parked under `attic/local/` and no longer installs. The widget Skills tab is a read-only inventory.

## 0.12.10, 2026-09-13

### Changed

- The Windows quota panel follows the Windows app light or dark theme.

## 0.12.9, 2026-09-13

### Added

- Native Devin support: read `windsurf_api_key` from `~/.local/share/devin/credentials.toml` and show the daily and weekly remaining percents Cognition reports, plus on-demand extra dollars when that field is present. The engine never invents quota sizes or refreshes tokens.

## 0.12.8, 2026-09-10

### Changed

- Align the bundled CLI version with the Hermes popup selection fix.

## 0.12.7, 2026-09-10

### Added

- Windows tray application (`kodexbar-tray-win`) with a quota panel window, HKCU Run autostart, portable zip, and per-user installer.
- CI builds the Windows zip and installer on every push. Pushing a `v*` tag publishes those artifacts, plus `SHA256SUMS-windows`, to the GitHub Release.
- Native Hermes support: read the Nous Portal access token from `~/.hermes/auth.json` and show remaining subscription credits, purchased top-ups, and the monthly used percent when Portal reports both remaining and the monthly cap. The engine never spends the rotating refresh token.

### Changed

- Quota engine paths, file locks, and process spawning work on Windows. Provider data follows each CLI's Windows layout.

### Fixed

- Windows console tools are built as onefile executables so the portable zip includes `kodexbar-quotas.exe` and the sibling tools.

## 0.12.6, 2026-08-30

### Added

- Native DEB and RPM package payloads for system-managed installation of the CLI selector, quota engine, panel and tray adapters, skill synchronizer, and local model monitor.

### Changed

- The portable root installer supports Debian, Ubuntu, Fedora, GNOME, COSMIC, Hyprland, Waybar, and XFCE without requiring Plasma.

### Fixed

- The suite root installer no longer aborts on Debian, Ubuntu, Fedora, GNOME, COSMIC, Hyprland, or XFCE just because `kpackagetool6` is absent.
- On Python 3.10, invalid Codex `config.toml` files fail closed instead of returning a host from a leftover valid line.

## 0.12.5, 2026-08-08

### Added

- Multi-account quota profiles via `~/.config/kodexbar-suite/profiles.json`. The engine iterates local credential profiles (not only providers), stamps `profileId` / `profileLabel` on every entry, and fetches Codex and Claude (plus path-based Grok and Cursor) from explicit auth paths without storing secrets. Secondary profiles never fall back to unscoped upstream.
- Guided account management: Preferences **Accounts** page and `ai --accounts` can add, sign in, or remove extra Codex/Claude accounts. It writes managed paths under `~/.config/kodexbar-suite/accounts/` and opens the existing Konsole login flow. Engine commands: `kodexbar-quotas profiles add|remove|login|list|validate`.
- Native Cursor support: read the session token from the Cursor app SQLite DB (`state.vscdb`) and fetch the monthly billing-cycle usage from the `DashboardService` gRPC-web endpoint, with Auto and API splits as extra windows. Works on the free plan and paid plans. No keyring or network OAuth flow is required.
- Native OpenCode Go support: detect an OpenCode Go credential, fetch quota through the existing OpenCode path, and stamp a stable `opencodego` identity so the widget can show it beside other providers.

### Changed

- Cursor monthly/Auto/API percents prefer Cursor's own display copy (`You've used N% of your included …`) over PlanUsage doubles, so the panel matches the website instead of rounding tiny fractions like 0.02% to 0%. Cursor Models / Other Models / total follow the website charts when PlanUsage doubles are present.
- The widget now shows the provider error instead of the last cached quota when the failure is permanent (expired subscription, revoked access). Transient failures (network, timeout, invalid response, rate limit) still keep the last good state visible.

## 0.12.3, 2026-07-29

### Fixed

- Close two leftover value gates in the second popup view that still hid a reported credit balance and a reported banked reset count when either was zero. The 0.12.2 guards only covered the `entry.*` form and missed the `root.activeEntry.*` one.
- Drop the compact-provider-index patch from the AUR package. It backported work that shipped before the v0.12.1 tag, and applying it on top of a source tree that already contains that work duplicated QML functions.

## 0.12.2, 2026-07-29

### Fixed

- Show the credit balance again when a provider also reports spend. Cost rows used to occupy that row and hide the balance entirely.
- Show banked resets whenever the provider reports the count, zero included. Both the engine and the widget used to drop the field unless the count was above zero.
- Name extra rate windows with the provider's readable label (`GPT-5.3-Codex-Spark`) instead of its internal metered-feature slug (`codex_bengalfox`).

### Changed

- The headline percent now follows the shortest window the provider actually reported, with no per-provider branching. A provider that gains or loses a rate window is reflected on the next refresh without a code change, so Codex regains its session headline the moment OpenAI restores the five-hour window.
- Reported zero is treated as data everywhere. Only a field the provider never sends hides its block.

## 0.12.1, 2026-07-27

### Changed

- Align the bundled CLI version with the Plasma provider-navigation bugfix release.

## 0.12.0, 2026-07-27

### Added

- Add `kodexbar-skills`, a read-only inventory and explicit synchronizer for Codex, Claude, Grok, Gemini CLI, OpenCode, and Hermes skill directories.
- Add normalized provider cells and transactional batch planning for checkbox-based linking and safe link removal.
- Add full-target preflight, timestamped backups for identical copies, and conflict rejection before synchronization writes.

## 0.11.0, 2026-07-24

### Added

- Add a native incremental cost scanner for Codex and Claude JSONL histories, with atomic per-file offsets, prefix fingerprints, UTC daily and model aggregates, truncation recovery, and unreadable-line accounting.
- Fit global component prices from the anchor's daily aggregates, then scale them to its observed per-model effective rates. Models without a resolvable fitted rate still contribute tokens without an invented cost.

### Changed

- Keep the exact upstream cost payload as a 6-hour anchor and satisfy the existing 15-minute refresh with appended JSONL bytes only.
- Merge native increments into the anchor day and later days while recalculating daily, session, and last-30-days totals. Any corrupt incremental state or inconsistent payload falls back to the unchanged anchor.

## 0.10.1, 2026-07-24

### Fixed

- Cache the exact widget cost command for 15 minutes, return stale cached cost data immediately, and allow only one detached refresh at a time.
- Run expensive upstream cost scans in a constrained low-priority user scope when available, with a niced direct-process fallback.

## 0.10.0, 2026-07-23

### Added

- Add `local-ai`, a stdlib-only JSON inventory and safe control surface for llama.cpp router, Ollama, LM Studio, ComfyUI, vLLM, configured file roots, and disconnected runtimes.
- Add portable local runtime, llama.cpp user service, and OpenCode permission templates without installing packages or downloading models.

### Changed

- Install and remove the owned `local-ai` executable with the other user-local tools.
- Prepare the versioned AUR payload with `local-ai` and its built-in drivers, so the packaged Plasma widget no longer requires a manual local-model installation.
- Coalesce a llama.cpp GPU child only when its executable and the same absolute canonical model location prove it repeats the configured runtime, while keeping basename matches, aliases, and independent GPU work visible.
- Order active and loaded models before unmounted inventory entries for every local consumer.
- Treat llama.cpp activity as indeterminate when its metrics endpoint cannot prove request activity, and refuse unmount before sending an unload request in that state. The same runtime snapshot now resolves the model and authorizes unmount or stop, avoiding a second safety read with different state.
- Keep distinct discovered files with the same basename unless their canonical locations exactly match runtime evidence.

## 0.9.4, 2026-07-22

- Label Gemini Antigravity compact windows as `S` and `W` (five-hour then weekly), matching other providers in the panel block and tray menu.
- Keep panel tooltips on full window titles. Claude/GPT compact labels remain `CW` and `C5h` when selected explicitly.

## 0.9.3, 2026-07-22

- Show only Gemini Antigravity quotas (`GW`, `G5h`) in the compact panel block text and tray menu label by default.
- Derive Antigravity block severity only from the Gemini windows shown in compact text. Hidden Claude/GPT limits no longer tint the block.
- Keep all four Antigravity windows in panel tooltip lines for detail.

## 0.9.2, 2026-07-22

- Normalize Antigravity agy quotas into Gemini and Claude/GPT weekly and five-hour windows, ordered like agy's usage view.
- Render Antigravity model-window labels in the compact panel and tray instead of misleading generic Session and Weekly slots.

## 0.9.1, 2026-07-21

- Enrich native Codex usage mapping with top-level credits (only when balance > 0) and banked rate-limit reset credits (`codexResetCredits` only when available count > 0).
- Rewrite Claude usage mapping to prefer self-describing `limits[]` (session, weekly_all, and per-model weekly_scoped windows such as Fable as `extraRateWindows`), with legacy five_hour/seven_day fallback, and always emit `extraUsage` status (no top-level Claude credits).
- Map Claude `extraUsage.balance` as remaining dollars only (`monthly_limit - used_credits` or an explicit remaining field), never as raw `used_credits` consumption.
- Map Grok weekly aggregate into the Weekly secondary window. Attach Build/API/Imagine as `secondary.segments` composition points of that single weekly pool (not independent `extraRateWindows`). Leave Grok dollar credits unwired: live billing protobuf at balance 0 exposes no observable balance field.
- Gate credit and banked-reset display to positive values only (engine emit + widget).

## 0.9.0, 2026-07-20

- Fetch Codex and Grok quotas natively in `kodexbar-quotas` (stdlib HTTP) without requiring the companion `codexbar` binary for those providers.
- Keep Antigravity on the upstream `codexbar` path. Use that CLI as optional fallback for Codex/Grok on network, timeout, and schema-drift (invalid response) failures when the companion is installed.
- Fall back to installed `codexbar` when the native Codex or Grok parser cannot map a provider response, so schema changes do not leave the widget stuck without the maintained companion path.
- Show plain-language English errors for Codex and Grok (re-login, connection, and optional `codexbar-cli-bin` install guidance) without technical jargon or secrets.
- On Codex or Grok authentication failure (missing credentials, 401/403, expired token), surface a re-login message and do not refresh OAuth tokens automatically.
- Move AUR dependency `codexbar-cli-bin` from hard `depends` to `optdepends` for Antigravity and Codex/Grok fallback.

## 0.8.1

- Default `ai recover` help text to English unless an explicit Spanish locale is set (`LANG`/`LC_*` starting with `es`).
- Make recover help tests assert stable tokens instead of argparse usage line layout that differs across Python 3.12–3.14.

## 0.8.0, 2026-07-19

- Add monorepo-root GitHub Actions CI (`.github/workflows/ci.yml`) for suite tests and packaging checks, and remove package-local workflows under `packages/*/.github/workflows/` that GitHub Actions never discovered.
- On first run without `~/.config/codexbar/config.json`, detect installed AI CLIs (Claude, Codex, Grok, Antigravity) and auto-write a versioned CodexBar provider config so enabled quotas appear without manual editing. Existing configs are never overwritten or repaired.
- Show a friendly missing-engine setup card in the Plasma widget when only the KDE Store applet is installed (command-not-found for `kodexbar-quotas`), with the copyable install command `paru -S kodexbar-suite` and a repository link. The card clears on the next successful engine response.
- Print a short post-install AUR message (`kodexbar-suite.install`) explaining how to add the widget to a Plasma panel and that installed CLI quotas are detected automatically on first use.
- Ship official steipete CodexBar CLI via hard AUR dependency `codexbar-cli-bin` so `paru -S kodexbar-suite` leaves Codex/Grok/Antigravity quota backends ready without a separate companion install.

## 0.7.0, 2026-07-16

- Preserved exact quota acquisition failures with structured retry categories instead of replacing them with a generic upstream error.
- Distinguished transient network, timeout, and invalid-response failures from rate limits, authentication, entitlement, and permanent failures.
- Added AUR packaging (`packaging/aur`) for a system-wide full-suite install under `/usr`, plus a reproducible KDE Store `.plasmoid` builder.
- Resolved tray status icons from the first complete icon directory among the user install and `/usr/share/icons`, so pacman installs work without `~/.local`.
- On first run without `~/.config/codexbar/config.json`, serve Claude quotas natively when Claude Code credentials exist, keep full upstream delegation when steipete's `codexbar` is on `PATH`, and show setup guidance for Claude when neither is available.

## 0.6.0, 2026-07-15

- Made `ai recover --copy` try the next installed clipboard tool when an earlier candidate fails at runtime.
- Added `kodexbar-tray`, a StatusNotifierItem quota indicator for GNOME, COSMIC, and KDE, with manual refresh, user autostart management, and status icons.

## 0.5.0, 2026-07-14

- Reported when an installed upstream `codexbar` fails to provide usage data, without mislabeling it as missing.
- Added examples and output guidance to `ai recover --help`, with `ai recover` in command usage lines.
- Added positional recovery with numbered session listings and `last`, index, or session-ID selectors.
- Added terminal export destinations for recovery dumps: clipboard, Markdown file, or stdout, while preserving plain non-interactive output.

## 0.4.0, 2026-07-14

- Added `kodexbar-panel`, a stdlib-only compact quota adapter for Waybar and the XFCE Generic Monitor plugin.
- Added safe installation and removal of the owned `kodexbar-panel` user-local executable.

## 0.3.0, 2026-07-14

- Added `kodexbar-quotas`, a stdlib-only quota engine that reads enabled CodexBar providers, fetches Claude OAuth usage directly, and falls back per provider to upstream `codexbar`.
- Installed and safely removed the owned `kodexbar-quotas` user-local executable with the existing `ai` ownership rules.

## 0.2.1, 2026-07-14

- Made the test harness locale-independent by forcing a deterministic English locale for subprocesses.

## 0.2.0, 2026-07-14

- Added `ai recover`, a read-only conversation recovery command for Codex, Claude, Grok, and Antigravity histories.
- Added installable Claude and Grok skill adapters for direct recovery, session selection, and multi-provider recovery.

## 0.1.0, 2026-07-12

- Published the universal local selector for Codex, Claude, Grok, and Antigravity.
- Added dynamic model catalogs, permission selection, graphical and text interfaces, dry-run support, and sequential provider updates.
- Added English and Spanish runtime interfaces and complete bilingual documentation.
- Added durable user-local installation, safe removal, tests, static checks, and continuous integration.
