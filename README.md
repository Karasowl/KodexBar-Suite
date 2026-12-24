# KodexBar Suite

[Leer en español](README.es.md)

> AI quota monitor for coding assistants, including native Hermes remaining credits and Devin remaining percents: KDE Plasma 6 widget and Linux panel tools, plus a Windows tray app.

[![Latest release](https://img.shields.io/github/v/release/Karasowl/KodexBar-Suite?display_name=tag&sort=semver)](https://github.com/Karasowl/KodexBar-Suite/releases/latest)
[![KDE Plasma 6](https://img.shields.io/badge/KDE%20Plasma-6-1d99f3?style=flat-square)](https://kde.org/plasma-desktop/)
[![License: MIT](https://img.shields.io/badge/license-MIT-6e5aff?style=flat-square)](LICENSE)

KodexBar Suite puts AI coding quota and usage tracking in one Linux panel, including native Hermes remaining credits and Devin remaining percents from the local login. The widget shows live usage, reset times, spend, and errors. Compact panel lets you hide a provider that is in ERR.

![KodexBar on Plasma 6: panel chips, provider quotas, Claude ERR, then hiding Claude in Compact panel](docs/kodexbar-demo.gif)

[Full 26s clip](docs/kodexbar-demo.mp4)

The KDE Plasma 6 widget shows provider usage windows, reset times, credits, costs, accounts, and errors without requiring a separate dashboard for every assistant. The suite supports Arch and CachyOS, Debian and Ubuntu, Fedora, RHEL 9 and 10 compatible systems, and other Linux distributions with Python 3.10 or newer. Windows 10 and 11 get the same quota engine behind a native tray application.

The public installation paths are the [AUR](https://aur.archlinux.org/packages/kodexbar-suite), native DEB and RPM files from [GitHub Releases](https://github.com/Karasowl/KodexBar-Suite/releases/latest), and the user-local installer from this repository. If this saves you from opening several provider dashboards, star the project so other Linux users can find it.

The repository contains two installable packages and their shared tooling:

- `packages/kodexbar` is a KDE Plasma 6 widget for ordered CodexBar quota and usage summaries.
- `packages/ai-cli-control` is the local `ai` selector for launching and updating Codex, Claude, Grok, Antigravity, OpenCode, Cursor, Hermes, Devin, Copilot, Qwen, and Muse Code, including read-only conversation recovery with `ai recover`.
- `local-ai`, installed with `ai-cli-control`, is an optional JSON monitor for local model runtimes. It does not install runtimes or download weights.
- `kodexbar-skills`, installed with `ai-cli-control`, inventories and synchronizes skills across six providers with confirmation, preflight, and identical-copy backups.

Each package remains usable and testable on its own, while the root installer provides the complete experience.

## What it monitors

The suite has dedicated quota paths for the providers below:

| Provider | Coverage |
| --- | --- |
| Muse | Native today message and token counts for muse-spark from the local OpenCode database |
| Claude Code | Native quota reading with multi-account profiles |
| OpenAI Codex | Native quota reading, credits, and multi-account profiles |
| Cursor | Native monthly billing usage with Models, Other, Total, Auto, and API views |
| Grok | Native usage and billing data from the local account session |
| OpenCode Go | Optional companion path through the upstream CodexBar CLI on Linux, estimated from the usage recorded on this computer |
| Hermes | Native Nous Portal remaining credits from the local Hermes login |
| Devin | Native daily and weekly remaining percents from the local Devin login |
| Antigravity | Optional companion path through the upstream CodexBar CLI on Linux |

The widget can also display other providers returned by CodexBar when they are enabled. The suite does not invent quota values when a provider does not return real data.

Beyond quota monitoring, the suite includes:

- **Multi-account profiles** for Codex and Claude without storing provider secrets in the suite.
- **Local model monitoring** through `local-ai`, with runtime-aware metrics and safe controls.
- **Cross-provider skill inventory and synchronization** for Codex, Claude, Grok, Gemini CLI, OpenCode, and Hermes.
- **AI CLI Control** for launching and updating provider CLIs from the current directory.

## Install the suite

**New to this? Follow the [step-by-step install guide](INSTALL.md).**

The portable path works on any supported Linux distribution and does not need administrator access:

```bash
git clone https://github.com/Karasowl/KodexBar-Suite.git
cd KodexBar-Suite
./install.sh
```

The installer:

- installs or updates the Plasma applet when `kpackagetool6` is present.
- still installs the data engine, tray, and panel tools when Plasma is absent, so GNOME, COSMIC, Hyprland/Waybar, and XFCE can use the suite.
- installs `ai` at `~/.local/share/ai-cli-control/ai`.
- creates `~/.local/bin/ai` only when that link is absent or already belongs to this project.
- never uses `sudo` and never replaces an unrelated `~/.local/bin/ai`.
- warns if `~/.local/bin` is not on `PATH`.

The shared Plasma ID is intentional. This package replaces an existing upstream KodexBar installation in place, while preserving the Plasma configuration associated with that ID.

After installation, add **KodexBar Suite** to a Plasma panel if it is not already present. Open the widget popup to view quotas. Use the AI button or the Plasma context menu to open `ai-cli-control` and update provider CLIs.

The Signal Console popup uses labeled Providers and Skills destinations. Local models are parked under `packages/ai-cli-control/attic/local/` and are not part of the program. See [the parked monitor notes](packages/ai-cli-control/README.md#local-model-monitor-parked).

The **Skills** tab shows a read-only `kodexbar-skills` inventory for Codex, Claude, Grok, Gemini CLI, OpenCode, and Hermes. Sync is parked in the UI. See [the skill inventory notes](packages/ai-cli-control/README.md#skill-inventory-read-only-in-the-widget).

## Installation channels

Use the package format native to your distribution when available. The portable installer remains the universal fallback.

### AUR (Arch and CachyOS)

Install the suite from the AUR:

```bash
paru -S kodexbar-suite
```

The same package also appears in graphical AUR helpers on CachyOS such as Shelly or Octopi. Packaging sources live in `packaging/aur/`.

After an install or upgrade, the package detects active sessions that actually have KodexBar on a panel and reloads `plasmashell` automatically. Panels may disappear for a few seconds. Sessions that do not use the widget are not restarted.

What the package installs under `/usr`:

- Plasma widget, `ai`, `kodexbar-quotas`, `kodexbar-panel`, `kodexbar-tray`, `local-ai`, `kodexbar-skills`, the built-in local model drivers, and tray icons.
- A zero-config first run: on first use without `~/.config/codexbar/config.json`, the suite detects which AI CLIs you already have and enables their quotas automatically. You do not need to edit config files or read provider docs.

How quotas work after install:

- **Claude, Codex, Grok, Cursor, Hermes, and Devin** quotas are fetched natively by `kodexbar-quotas` (Python stdlib). Claude needs Claude Code OAuth credentials. Codex reads `~/.codex/auth.json`. Grok reads `~/.grok/auth.json`. Hermes reads the Nous Portal access token in `~/.hermes/auth.json` and does not spend the rotating refresh token. Devin reads `~/.local/share/devin/credentials.toml` and shows the daily and weekly remaining percents Cognition reports. Expired or missing credentials show a re-login message (no automatic OAuth refresh).
- **OpenCode Go and Antigravity** still need the companion CLI [`codexbar` by steipete](https://github.com/steipete/CodexBar). The same CLI is an optional fallback for Codex and Grok when the native path hits a retryable network or infrastructure failure. On Arch/CachyOS install it as `codexbar-cli-bin` (not the unrelated AUR package also named `codexbar`).
- An existing CodexBar config is never overwritten. The widget does **not** invent placeholder quota numbers.

### DEB (Debian and Ubuntu)

Download and install the official release package with:

```bash
curl -LO https://github.com/Karasowl/KodexBar-Suite/releases/download/v0.12.20/kodexbar-suite_0.12.20-1_all.deb
sudo apt install ./kodexbar-suite_0.12.20-1_all.deb
```

To build the same package from a repository checkout:

```bash
sudo apt install git python3 dpkg-dev
artifact="$(./packaging/deb/build-deb.sh)"
sudo apt install "$artifact"
```

The package installs the suite under `/usr` and can later be upgraded or removed through APT. The builder is checked on Debian 12, Ubuntu 22.04, and Ubuntu 24.04.

### RPM (Fedora and RHEL 9 or 10 compatible systems)

On Fedora or a RHEL 10 compatible system, download and install the general RPM:

```bash
curl -LO https://github.com/Karasowl/KodexBar-Suite/releases/download/v0.12.20/kodexbar-suite-0.12.20-1.noarch.rpm
sudo dnf install ./kodexbar-suite-0.12.20-1.noarch.rpm
```

On a RHEL 9 compatible system such as AlmaLinux 9 or Rocky Linux 9, use the dedicated package that depends on parallel Python 3.11:

```bash
curl -LO https://github.com/Karasowl/KodexBar-Suite/releases/download/v0.12.20/kodexbar-suite-0.12.20-1.el9.noarch.rpm
sudo dnf install ./kodexbar-suite-0.12.20-1.el9.noarch.rpm
```

To build the same package from a repository checkout:

```bash
sudo dnf install git python3 rpm-build sed tar gzip
artifact="$(./packaging/rpm/build-rpm.sh)"
sudo dnf install "$artifact"
```

Both RPMs are architecture-independent. Fedora and RHEL 10 compatible builds use the system `python3` and require version 3.10 or newer. The `.el9` build installs the parallel `python3.11` dependency without replacing the system Python 3.9. The builder is checked on Fedora, AlmaLinux 9, and AlmaLinux 10.

### GitHub Releases

GitHub Releases provides the matching source archive, the DEB and RPM files, and their `SHA256SUMS` file. The DEB and RPM already include the Plasma widget. Verify a downloaded package with `sha256sum --ignore-missing -c SHA256SUMS` from the same directory. The Windows setup exe and portable zip are published with every release and also built on every push as CI artifacts.

### Windows 10 and 11

Windows runs the suite as a tray application plus the console tools; the quota engine is shared with the Linux build. `KodexBar Tray` shows a status icon in the notification area, opens a "Panel de cuotas" window with per-provider usage, and its menu covers refresh, AI CLI Control, autostart, and quit. `ai`, `kodexbar-quotas`, `kodexbar-skills`, and `ai recover` ship beside the tray executable.

- One-line install in PowerShell (no administrator rights):

```powershell
irm https://raw.githubusercontent.com/Karasowl/KodexBar-Suite/main/packaging/windows/Install.ps1 | iex
```

The command resolves the latest release, verifies the checksum, and runs the per-user installer silently. Alternatively download the setup exe or extract the portable zip and run `KodexBarTray.exe`. All three come from [GitHub Releases](https://github.com/Karasowl/KodexBar-Suite/releases/latest).
- Provider data paths follow each CLI's Windows layout: `~\.claude`, `~\.codex`, `~\.grok`, `~\.hermes`, `%APPDATA%\devin\credentials.toml`, and the Cursor token database under `%APPDATA%\Cursor`.
- The Plasma 6 widget, Waybar/XFCE panel output, and the GTK tray stay Linux-only. Scope details and build-from-source steps live in [the Windows packaging notes](packaging/windows/README.md).

### KDE Store (widget-only channel)

KDE Store is a separate distribution channel for the Plasma widget only. The published `.plasmoid` is built by `packaging/kde-store/build-plasmoid.sh`, and its version comes from `packages/kodexbar/metadata.json`. That channel delivers the applet UI only. The data engine (`kodexbar-quotas` and related tools) comes from AUR, a native DEB or RPM, or the repository `install.sh` below. If the widget is installed without the engine, the popup shows a setup card with the Arch AUR command on Arch family systems, or the portable `./install.sh` command on other distros, plus a link to the repository. After the suite is installed, the next refresh detects your CLIs and shows their quotas without manual provider configuration.

### Manual install from this repository

Clone and run the root installer for a user-local layout under `~/.local` (no `sudo`):

```bash
git clone https://github.com/Karasowl/KodexBar-Suite.git
cd KodexBar-Suite
./install.sh
```

OpenCode Go and Antigravity quotas (and the optional Codex/Grok fallback) need the official CodexBar CLI. The installer downloads it to `~/.local/bin` when `codexbar` is not on your `PATH`. With a DEB or RPM, install that CLI yourself and keep `codexbar` on your `PATH`. On Debian 12, Ubuntu 22.04, and RHEL 9 compatible systems, use its static `linux-musl` build, because the standard one needs glibc 2.38. See [CodexBar CLI docs](https://github.com/steipete/CodexBar/blob/main/docs/cli.md).

### Migrating from a manual `~/.local` install to the package

A previous manual install under `~/.local` takes priority over the system package: a typical `PATH` puts `~/.local/bin` before `/usr/bin`, and Plasma prefers user-local applet data over `/usr/share/plasma/plasmoids`. To use only the packaged files:

1. From a clone of this repository (the same tree you used to install), run `./uninstall.sh`. That script only touches `~/.local` and follows its ownership checks. It does not remove a system package.
2. Restart plasmashell so Plasma reloads the system plasmoid, for example: `systemctl --user restart plasma-plasmashell.service` (or log out and back in).

After that, `which ai` and `which kodexbar-quotas` should resolve under `/usr/bin` when the package is installed.

## Update

```bash
git pull --ff-only
./install.sh
```

The root installer is idempotent. It updates both packages without touching provider credentials or configuration and reloads the current Plasma session when KodexBar is present on a panel.

## Uninstall

```bash
./uninstall.sh
```

The root uninstaller removes the Plasma package only when the installed package identifies itself as KodexBar Suite and removes `ai` only when its ownership marker and symlink match this project. If either ownership check fails, it refuses that removal instead of touching another installation.

## Use a package independently

The package directories retain their standalone workflows:

```bash
make -C packages/ai-cli-control check
./packages/ai-cli-control/install.sh

bash packages/kodexbar/scripts/validate.sh
kpackagetool6 -t Plasma/Applet -u packages/kodexbar
```

Do not install the upstream widget and this fork at the same time because both use `org.kde.plasma.kodexbar`.

## Development checks

```bash
make test
make check
```

`make check` runs the KodexBar fixture, JSON, XML, QML, and safety checks, the `ai-cli-control` Python and shell checks, the shared DEB/RPM payload tests, and root script syntax and whitespace checks. It does not install or uninstall anything.

## Repository layout

```text
KodexBar-Suite/
├── packages/
│   ├── kodexbar/
│   └── ai-cli-control/
├── packaging/
│   ├── aur/
│   ├── deb/
│   ├── rpm/
│   └── system/
├── install.sh
├── uninstall.sh
├── Makefile
├── LICENSE
└── NOTICE.md
```

The subtree history preserves the original package histories. `packages/kodexbar` is a maintained fork of [tylxr59/KodexBar](https://github.com/tylxr59/KodexBar). `ai-cli-control` is independent original work. See the package notices and the root [NOTICE.md](NOTICE.md) for attribution.

## License

The package-specific license files remain authoritative:

- [KodexBar package license](packages/kodexbar/LICENSE)
- [ai-cli-control package license](packages/ai-cli-control/LICENSE)

Both packages use the MIT License. The root [LICENSE](LICENSE) explains the scope of the monorepo license files.
