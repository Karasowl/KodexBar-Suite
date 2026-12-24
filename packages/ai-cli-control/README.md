# ai-cli-control

English documentation. Complete Spanish documentation is available in [README.es.md](README.es.md).

`ai-cli-control` is a local selector for launching Codex, Claude, Grok, Antigravity, OpenCode, Cursor, Hermes, Devin, Copilot, Qwen, or Muse Code from the current terminal directory. It keeps the selected CLI's working directory and environment. It is original work and is not a KodexBar fork.

This package is also maintained inside the [KodexBar Suite monorepo](../../README.md). From that repository root, use `./install.sh` to install it together with the Plasma widget. The package-level `install.sh` remains available for standalone use.

## Features

- Select a provider, model, reasoning effort, and permission mode.
- Use KDialog when available, Yad as a graphical fallback, and an interactive terminal fallback otherwise.
- Read Codex models from the local model cache and query Grok and Antigravity catalogs when selected.
- Run one or more CLI updates in a fixed order, while continuing after a failed update.
- Recover read-only local conversation histories from Codex, Claude, Grok, and Antigravity with `ai recover`.
- Preview launch and update commands with `--dry-run`.
- Use English by default. Spanish locales receive Spanish interface text. `--language en` and `--language es` override locale detection.
- Keep every launched and updated command as an argument array without shell evaluation.
- Provide `kodexbar-quotas`, a local quota engine for the KodexBar Suite widget, `kodexbar-panel`, a compact adapter for non-KDE bars, and `kodexbar-tray`, a StatusNotifierItem indicator.
- Provide `kodexbar-quotas` Muse usage: today's message and token counts for the muse-spark family from the local OpenCode database.
- Provide `kodexbar-skills`, a local skill inventory for Codex, Claude, Grok, Gemini CLI, OpenCode, and Hermes. The widget shows it read-only. Sync stays available in the CLI engine but is parked in the UI.

## Requirements

- Python 3.10 or newer.
- At least one supported provider CLI on `PATH` when launching it.
- Optional `kdialog` or `yad` for graphical selection.
- A readable Codex model cache at `~/.codex/models_cache.json` when selecting Codex.

Antigravity must be available as `agy` and authenticated before its catalog can be queried. This project does not install, remove, authenticate, or configure any provider CLI.

## Quick start

Run from a clone or extracted release:

```bash
./ai
./ai --text
./ai --dry-run
./ai --language es --text
./ai --version
```

The graphical selector uses KDialog first, then Yad. Without a graphical session it uses the text selector. Cancelling any selector step exits successfully and does not launch a CLI.

The text selector accepts numbered choices. For the update checklist it accepts comma-separated numbers, `all`, or `0` to cancel.

## Recover conversations

`ai recover` is a standalone, read-only engine for transporting a previous local conversation into the current one. It reads provider history stores without changing them. Run it from a checkout or after installation:

```bash
./ai recover claude
ai recover claude last
ai recover codex 3 --save
ai recover grok SESSION_ID --stdout --max-chars 800
```

Use positional recovery first:

- `ai recover PROVIDER` lists the current project's sessions, newest first, with stable 1-based indexes.
- `ai recover PROVIDER last`, an index, or a session ID recovers that conversation. In a terminal it offers to copy, save Markdown, or show the dump. `--copy`, `--save [PATH]`, and `--stdout` choose a destination directly.
- In a pipe or redirect, it always prints the plain normalized dump with no menu, so automation remains safe. `--cwd` and `--max-chars` work with this form.

The advanced machine interface remains available: `ai recover list --provider PROVIDER` and `ai recover dump --provider PROVIDER --id last`. Providers are `codex`, `claude`, `grok`, `agy`, and `antigravity` as an alias for `agy`. For Claude, `last` skips the session that appears live and chooses the latest past session. Dumps display a `[TRUNCADO: ...]` marker when the output has been shortened.

When the matching CLI home directory exists, installation adds thin `recover-chat` adapters for Claude at `~/.claude/skills/recover-chat/` and Grok at `~/.grok/skills/recover-chat/`. The Claude adapter uses its interactive question tool for selection, and the Grok adapter presents a numbered chat list. Codex and Antigravity users invoke `ai recover` directly because no verified user-level adapter mechanism is installed for them.

## Non-interactive launch

The hidden automation arguments are supported for reproducible scripts and tests:

```bash
./ai --dry-run --provider codex --model gpt-5 --effort high --permissions ask
./ai --dry-run --provider claude --model opus --effort high --permissions accept-edits
./ai --dry-run --provider grok --model grok-4 --effort medium --permissions default
./ai --dry-run --provider antigravity --model 'Gemini 3.1 Pro (High)' --effort included --permissions plan
```

Antigravity model names already include their level. The interactive flow does not request an effort for Antigravity, and `--effort included` adds no effort flag.

## Permissions and launch arguments

The selector builds commands as argument arrays. These mappings are passed exactly to the provider CLI:

| Provider | Permission ID | Arguments |
| --- | --- | --- |
| Codex | `read-only` | `--sandbox read-only --ask-for-approval never` |
| Codex | `ask` | `--sandbox workspace-write --ask-for-approval on-request` |
| Codex | `automatic` | `--sandbox workspace-write --ask-for-approval never` |
| Codex | `full` | `--dangerously-bypass-approvals-and-sandbox` |
| Claude and Grok | `plan`, `manual` or `default`, `accept-edits`, `auto`, `dont-ask`, `bypass` | `--permission-mode` with the provider value |
| Antigravity | `manual` | No permission argument |
| Antigravity | `plan` | `--mode plan` |
| Antigravity | `accept-edits` | `--mode accept-edits` |
| Antigravity | `sandbox` | `--sandbox` |
| Antigravity | `full` | `--dangerously-skip-permissions` |

Provider availability, model entitlement, and provider-side behavior remain controlled by each provider.

## Updating provider CLIs

Choose **Update CLIs** in the main selector, or use a non-interactive list:

```bash
./ai --update codex,grok
./ai --update all --dry-run
```

Valid identifiers are `codex`, `claude`, `grok`, `antigravity`, `opencode`, `cursor`, `hermes`, `devin`, `copilot`, `qwen`, and `musecode`. Updates always run in that order, even when the input order differs. The exact update arrays are `codex update`, `claude update`, `grok update`, `agy update`, `opencode upgrade`, `cursor --update-extensions`, `hermes update`, `devin update`, `copilot update`, `qwen update`, and `muse --version` (with `MUSE_SYNC_UPDATE=1`, the launcher self-update). Cursor updates only its extensions through the CLI. The Cursor app itself updates through its built-in updater. Copilot needs its CLI installed once from https://gh.io/copilot-install before `ai` can launch it.

Before and after each real update, the selector attempts `<cli> --version`. Standard output and error from each update stay attached to the terminal. A failed or missing CLI is reported and the remaining selected CLIs continue. The final status is `0` only when all selected updates succeed. `--dry-run` prints the update arrays without checking versions or executing updates.

## Installation and removal

Installation copies the executable into a durable user-owned location. It never points `~/.local/bin/ai` at the checkout or release directory.

```bash
./install.sh
ai --version
./uninstall.sh
# If the checkout is gone:
~/.local/share/ai-cli-control/uninstall.sh
```

The installed executable is `~/.local/share/ai-cli-control/ai`, with `~/.local/bin/ai` as its symlink. Its standalone `recover.py` engine, `kodexbar-quotas`, `kodexbar-panel`, `kodexbar-tray`, tray icons, and a copy of `uninstall.sh` are stored beside it for removal after a checkout has been deleted. No `sudo` is used. Installation refuses to replace an existing user-local command that is not owned by this project. It installs adapters only when their CLI home directory exists and never replaces an unowned `recover-chat` skill. Uninstallation checks ownership markers and removes only project-owned files. Both scripts are idempotent.

## Local model monitor (parked)

The `local-ai` monitor is parked under `attic/local/` and is not installed or shown in the widget. The code, drivers, examples, and tests stay there so the system can be restored later. Fresh installs remove owned `local-ai` leftovers automatically. See `attic/local/README.md` for the restore steps.

## Skill inventory (read-only in the widget)

`kodexbar-skills status` inspects the conventional skill directories for six providers and returns a JSON inventory. It does not crawl the home directory. Status distinguishes links to one shared source, identical independent copies, providers missing a skill, and divergent content. Conflicts appear first. Each skill is bounded to 4096 files or 128 MiB while fingerprinting so refresh work remains contained. A shared source is fingerprinted once per inventory, even when several providers link to it. Unreadable trees and circular links are reported as conflicts.

```bash
kodexbar-skills status
kodexbar-skills sync --skill NAME --source codex
kodexbar-skills sync --skill NAME --source codex --targets gemini,opencode --apply
kodexbar-skills batch --changes-json '[{"skill":"NAME","provider":"gemini","enabled":true}]'
kodexbar-skills batch --changes-json '[{"skill":"NAME","provider":"gemini","enabled":true}]' --apply
```

`sync` and `batch` are dry runs unless `--apply` is present. `batch` accepts an explicit list of provider cells and their desired state. Enabling links a missing target or backs up and links an identical copy. Disabling removes only a link that still points to the shared source. It never deletes sources, regular copies, or divergent content.

The preflight validates every batch target and fingerprints each source again before writing. A regular copy with identical content first moves to `.<name>.backup-<timestamp>`. A different link, divergent content, or a change after preview cancels the complete batch. If a write fails, it attempts to roll back every link and restore backups already created.

Supported roots are `~/.codex/skills`, `~/.claude/skills`, `~/.grok/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, and `~/.hermes/skills`. Hidden directories and non-portable names are never synchronization candidates.

## Quotas engine

`kodexbar-quotas` is the widget's default local command. It reads the enabled providers from `~/.config/codexbar/config.json`. Claude, Codex, Grok, Cursor, Hermes, and Devin are fetched natively with stdlib HTTP:

- Claude: OAuth JSON at `https://api.anthropic.com/api/oauth/usage` (15-second timeout). When the stored access token is missing, expiring, or rejected with HTTP 401, the engine first lets Claude Code renew it with `claude -p /cost` (no model call, at most once every ten minutes). If that does not help, it exchanges the stored refresh token at the vendor token endpoint and persists the result back to `~/.claude/.credentials.json`. Only a dead refresh token asks the user to run `claude` to log in.
- Codex: OAuth usage at the ChatGPT backend (`/wham/usage` or `/api/codex/usage`) using `~/.codex/auth.json`. No automatic token refresh. Auth failures ask the user to run `codex` to log in.
- Grok: cookie-free gRPC-web billing at Grok's credits endpoint using `~/.grok/auth.json`. When the bearer is missing, near expiry, or rejected with HTTP 401, the engine exchanges `refresh_token` at the xAI token endpoint and writes the new bearer back. A network blip stays retryable. Only a dead refresh token asks the user to run `grok login`.
- Hermes: Nous Portal remaining credits at `/api/oauth/account` using the access token in `~/.hermes/auth.json`. No refresh-token spend. Auth failures ask the user to run `hermes model`.
- Devin: SeatManagement remaining percents using `windsurf_api_key` in `~/.local/share/devin/credentials.toml`. No token refresh. Auth failures ask the user to run `devin auth login`.

OpenCode Go, Antigravity, and any unknown provider still use upstream `codexbar` per provider. Codex and Grok may fall back to that companion only for retryable network or infrastructure failures, never for authentication errors. Provider errors retain their exact cause and structured retry category. Claude HTTP 429 remains a non-retryable provider error so the widget can retain its cached reading. The engine does not call the Claude usage endpoint again until the wait in `Retry-After` has passed, five minutes when the header is missing and at most six hours.

When the usage endpoint gives no reading for a Claude account, because it is rate limited and nothing is saved or because it answers HTTP 403 (such as `oauth_not_allowed_for_organization`), the engine reads the usage that Claude Desktop records in `plan-usage-history.json` under `~/.config/Claude*/`. Only samples whose `org` is exactly the `oauthAccount.organizationUuid` in that account's `.claude.json` count. That file is `<configDir>/.claude.json` for a profile with its own folder and `~/.claude.json` for the default profile. Without an exact match there is no fallback, so one account never shows another account's numbers. The newest matching sample is used only when it is at most one hour old. Desktop writes one every 15 minutes while it is open, so an older sample means Desktop is closed. The entry then has `source: "claude-desktop"`, the sample time in `usage.updatedAt`, the weekly percentage in `usage.secondary`, and the five-hour percentage in `usage.primary` only when the sample has one. Desktop records no reset times. `fallback.reason` keeps the original error, and the widget popup shows it to explain why there is no direct reading. Sign-in, network, and parse failures never use this fallback. It runs on Linux only, because the location of the file on Windows has not been verified yet.

Upstream reads never open a browser. A provider CLI that cannot renew its session may try to start a browser sign-in. `agy` does this while the internet is down, and the widget asks every minute. The engine runs every upstream read, and the background Claude Code refresh, with each browser opener pointed at a stub that only records the attempt. A read that asks for a browser and does not finish within three seconds is stopped together with every process it started, and its provider reports an `authentication` error, so the widget offers to sign in again instead of opening a tab on every refresh. A timed-out upstream read also stops every process it started.

The exact `cost --format json --json-only` command keeps the complete upstream payload as a 6-hour anchor in `~/.cache/kodexbar-suite/cost.json`. Its 15-minute refresh reads only appended bytes from `~/.codex/sessions/**/*.jsonl` and `~/.claude/projects/**/*.jsonl`, with per-file offsets and aggregates in `cost-incremental.json`. Model rates are fitted from the anchor rather than encoded in this project. Unknown models add tokens without cost. A damaged incremental state or inconsistent result serves the unchanged anchor. When the anchor reaches 6 hours, it returns immediately while one contained low-priority upstream scan replaces it in the background. Other `cost` argument variants remain upstream passthroughs. When upstream is absent, the exact command returns `[]`.

Native Claude profiles keep their saved quotas and polling cooldowns in their own credential directory. Explicit credential sources and secondary profiles never fall back to the ambient upstream account. Credential refreshes and profile updates use cross-process locks on Linux and Windows. Native HTTP redirects stay on the original origin so credentials are not forwarded to another host.

Usage invocations with flags the engine does not implement, such as `--status`, are delegated wholly to upstream `codexbar`. `kodexbar-quotas --help` and `--version` are answered by the engine itself and need no other program. The explicit `--all-accounts` flag stays native for Grok and Cursor native sources. Other providers and source choices keep the complete upstream argument list.

The installer places it at `~/.local/share/ai-cli-control/kodexbar-quotas` and links `~/.local/bin/kodexbar-quotas` only when that link is owned by this package.

Grok reads the explicit `config.current_period` type and dates. Deprecated billing dates are a fallback only when `current_period` is absent. A zero percent default requires a valid quota configuration. Product IDs and names remain inside one composition bar, including Cursor, Grok Chat, Grok Bot and Bugbot. The engine exposes `prepaidBalance` in cents and positive `credits.remaining` in USD separately from included usage. Authentication mode does not identify the subscription tier.

Cursor keeps its native usage and plan endpoints. Merged plans expose one weekly `The X Subscription` total in `usage.secondary`, using the included-usage reset rather than the plan renewal date. Confirmed legacy plans retain the monthly Cursor Models and Other Models budgets. Plan classification requires an explicit successful gRPC status. If plan lookup fails, the valid measurement remains with `periodType: unknown` and no invented monthly budgets.

### Separate Grok accounts and verified shared quota

`usage.sharedQuota` is emitted only for a unified plan with authenticated xAI user and billing-team proof. Grok uses `AuthManagement/GetUser`. Cursor uses `GetMe`, `GetSandMarketingIdentity` and the available individual `GetIndividualUnificationPrepaidPreview`. Failed or incomplete identity reads preserve quota data without a shared key. IDs are hashed in output. Email, equal percentages and equal reset dates never prove account linkage. Cursor team plans remain separate until their billing scope can be verified.

Grok supports the existing `grok-auth` profile source and managed account creation. Keep the ambient account and prepare a separate account with:

```sh
kodexbar-quotas profiles add --provider grok --label "The X Subscription"
kodexbar-quotas profiles login --provider grok --id the-x-subscription
kodexbar-quotas usage --provider grok --json --all-accounts
```

The first command only adds a profile and an empty credential directory. The second is an explicit interactive login into that profile's `GROK_HOME`. Choose the unified account there. It does not replace `~/.grok/auth.json`. An existing independent CLI auth file can instead be referenced in `credentialSource.authFile`. See [the two-account example](examples/x-subscription-profiles.json). Merge its provider block into an existing profiles document rather than replacing other accounts.

Quota reads accept any authentication filename. Guided sign-in requires the profile file to be named `auth.json`, because Grok writes that name inside `GROK_HOME`, and Codex does the same inside `CODEX_HOME`. For a differently named file, add a managed account to sign in without overwriting another credential.

The native engine has no browser-cookie credential source to reuse. A web-only account therefore requires that separate login. No cookies are copied or written to profile configuration. Merely reading usage never starts a login or opens a browser. Read-only validation accepts only Grok or Cursor usage commands. Prefix those commands with `KODEXBAR_QUOTAS_READ_ONLY=1` to suppress Grok refresh, automatic config creation and upstream fallback.

## Panel adapters

Waybar and the Linux and Windows trays preserve quota periods and Cursor and Grok account identity. Only verified shared pools are grouped into one measurement, preferring the latest period. Status JSON keeps `percentages.weekly` and adds `periods.weekly` to distinguish weekly, monthly and unknown periods.

`kodexbar-panel` invokes the sibling `kodexbar-quotas` engine first, then the command on `PATH`. It prints the compact quota line used by the suite (`Cx`, `Cl`, `Gk`, `Ag`, `Hm`, and the other returned providers), with session and weekly usage where available. It has a 20-second engine timeout and returns a short error instead of a traceback when quota data is unavailable.

```bash
kodexbar-panel --format text
kodexbar-panel --format text --pango
kodexbar-panel --format waybar
kodexbar-panel --format json --providers codex,claude
kodexbar-panel --status-json
kodexbar-panel --waybar-snippet
```

### Waybar on Hyprland and Omarchy

Print the paste-ready module and CSS example with `kodexbar-panel --waybar-snippet`. Add the `custom/kodexbar` block to your Waybar configuration and add `custom/kodexbar` to `modules-left`, `modules-center`, or `modules-right`. The module runs `kodexbar-panel --format waybar`, uses Waybar's JSON return type, and refreshes every 60 seconds. Its text and tooltip payload are already Pango-escaped, so keep Waybar's `escape` option off to prevent double-escaping.

On Hyprland, add the commented CSS rules from the snippet to the stylesheet used by your Waybar configuration, commonly `~/.config/waybar/style.css`. On Omarchy, themes override Waybar CSS through `~/.config/omarchy/current/theme/waybar.css`, so add the rules at that theme hook point. The installer never changes either user configuration.

### XFCE Generic Monitor

Add the **Generic Monitor** panel plugin, open its properties, and set **Command** to:

```bash
kodexbar-panel --format text --pango
```

Enable Pango markup in the plugin when that option is available, then use a 60-second period. The command is safe to run without Pango too, but the provider severity colors are only shown with Pango enabled.

## Tray indicator

`kodexbar-tray` is a StatusNotifierItem indicator for KDE Plasma, COSMIC, and GNOME. It obtains its compact label, tooltip, severity, and provider data from `kodexbar-panel --status-json`, so quota thresholds stay defined in one place. Its menu shows provider quotas, lets you refresh immediately, opens the `ai` selector, and exits. It refreshes every 300 seconds by default. Linux quota queries run in a worker so the tray menu remains responsive during a slow refresh.

```bash
kodexbar-tray
kodexbar-tray --interval 600
kodexbar-tray --autostart-install
kodexbar-tray --autostart-remove
```

The installer places the executable in `~/.local/share/ai-cli-control/kodexbar-tray`, links `~/.local/bin/kodexbar-tray`, and installs its three icons under `~/.local/share/icons/hicolor/scalable/apps/`. It never enables autostart by itself. The runtime needs PyGObject with Ayatana AppIndicator or AppIndicator bindings. Install `libayatana-appindicator` on Arch, `gir1.2-ayatanaappindicator3-0.1` on Debian or Ubuntu, or `libayatana-appindicator-gtk3` on Fedora. GNOME also needs the **AppIndicator and KStatusNotifierItem Support** extension.

On Windows the same entry point dispatches to `kodexbar-tray-win`, a native tray icon built on pystray with a tkinter quota panel window and a HKCU Run autostart entry. It needs `pip install pystray pillow` when run from source; the packaged Windows build bundles both. See [the Windows packaging notes](../../packaging/windows/README.md).

## Development

```bash
make test
make check
make install
make uninstall
```

`make test` runs Python unit tests. `make check` runs unit tests, Python compilation, Bash syntax checks, and static safety checks. Tests use temporary executable fixtures and never execute real provider updates.

## Security

This project does not use `eval`, `shell=True`, or `os.system`. It does not include credentials or provider configuration. Read [SECURITY.md](SECURITY.md) for reporting guidance.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a change. Releases follow [CHANGELOG.md](CHANGELOG.md).

## License and notices

Copyright 2026 Ismael (Karasowl). Licensed under the [MIT License](LICENSE). Third-party product notices are in [NOTICE.md](NOTICE.md).
