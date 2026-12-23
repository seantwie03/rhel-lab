# `kslauncher` Implementation Plan

## Overview

Transform this repository's `main` branch from a Vagrant-based RHEL study lab into **`kslauncher`** (a play on `ksvalidator`), a standalone Python CLI for launching, snapshotting, reverting, and tearing down KVM/libvirt virtual machines from any Kickstart file on disk. The existing RHEL RHCSA/RHCE lab becomes the flagship documented example under `examples/rhel-lab/`, optional Ansible playbooks live under `ansible/` (for host virtualization setup and post-launch VM customization such as `kitty`/`ghostty` terminfo, Vim config, and serial console), and legacy branches (`ansible_kickstart`, `vagrant_ansible`, and the Vagrant workflow) are de-emphasized and removed from `README.md`.

## Core Design Principles

- **Zero Ansible dependency for `kslauncher`:** On any Linux host with libvirt and `virt-install` already installed, `kslauncher` is the only required tool. Ansible remains strictly optional for host virtualization prerequisites (`ansible/setup_host.yml`) and post-launch VM configuration (`ansible/configure_vms.yml`).
- **System-level libvirt (`qemu:///system`), sudo-free when in `libvirt` group:** All VMs, networks, and storage volumes live in `qemu:///system`. Storage cleanup uses `virsh vol-delete` through `libvirtd` rather than direct `rm` on root-owned files in `/var/lib/libvirt/images`.
- **Kickstart delivery via `--initrd-inject`:** Continue using `virt-install --location <iso> --initrd-inject=<ks> --extra-args="inst.ks=file:<basename>"`. Keep `.ks` files pure and unmodified—no inline comment metadata blocks.
- **Fail-fast early validation:** Parse and strictly validate the *entire* TOML config (rejecting unknown keys, invalid types/ranges, bad CIDRs, and missing paths), verify host prerequisites and libvirt access, render any `.j2` templates, and validate every Kickstart with `ksvalidator`/`pykickstart` *before* mutating any libvirt resources.
- **Simple, predictable idempotency:** `kslauncher up` only creates VMs that do not exist yet and skips existing ones (reporting drift if the config or rendered kickstart hash changed). In-place hardware mutations (CPU, RAM, disk resizing) are intentionally out of scope—use Virt Manager, Cockpit, or `virsh` for existing VMs, or `kslauncher up --replace` to rebuild.
- **Libvirt `<metadata>` as source of truth:** Stamp every `kslauncher`-managed VM (and fleet-owned network) with an XML `<metadata>` namespace (`https://kslauncher.local/xmlns/1`) storing fleet name, source config path, config/kickstart hashes, managed network name, and opt-in SSH access markers. This enables safe `ps`, `snap`, `inventory`, and full `rm` cleanup from any directory without maintaining a separate state database.
- **Opt-in user SSH access without committed keys:** Default `kslauncher up` touches only libvirt. Passing `--config-user-access` writes `~/.ssh/config.d/kslauncher-<fleet>.conf` (using `Hostname <ip>` so `/etc/hosts` and `sudo` are not needed) and optionally generates a disposable per-fleet SSH keypair stored under `~/.local/share/kslauncher/keys/`, all cleaned up symmetrically on `kslauncher rm`.

## Tooling & Repository Conventions (Borrowed from `/opt/homelab-automation`)

### Python (`uv` + `src/` layout, matching `imgman`)

- **Packaging & env:** `uv` with `uv_build` backend and `src/kslauncher/` layout (`uv tool install --editable .` puts `kslauncher` on `PATH` in `~/.local/bin`). Target `requires-python = ">=3.12"` (native RHEL 10 + Fedora + `uv` compatibility).
- **Runtime dependencies:** Python standard library (`tomllib`, `xml.etree.ElementTree`, `subprocess`, `hashlib`, `ipaddress`, `pathlib`) plus `jinja2` for `.j2` kickstart templates (plain `.ks`/`.cfg` files bypass Jinja2 completely).
- **Dev dependencies (`[dependency-groups] dev`, pinned in `uv.lock`):** `ruff`, `pyrefly`, `pytest`, `pytest-cov`, and `pykickstart`.
- **Linting & formatting (`ruff`):** `line-length = 100`, `extend-select = ["I", "UP", "B", "SIM", "ANN"]` (import sorting, modern syntax, bugbear, simplify, required annotations on every function input and return value, with explicit `Any` banned via `ANN401`).
- **Type checking (`pyrefly`):** `preset = "strict"`, `project-includes = ["src", "tests"]`, `search-path = [".", "src"]`. Declare types explicitly across function inputs, return values, and non-obvious local/container bindings; use `NewType` for domain identifiers (`VmName`, `FleetName`, `SnapshotName`, `NetworkName`), frozen dataclasses for config/state, exhaustive union matching with `assert_never`, and parse untyped TOML/CLI/XML into typed models at the boundary. Fix type errors rather than suppressing them.
- **Testing & coverage (`pytest` + `pytest-cov`):** `addopts = ["--strict-markers", "--strict-config", "--cov=kslauncher", "--cov-report=term-missing", "--cov-fail-under=85"]`, `xfail_strict = true` (targeting 85–90% coverage across `src/kslauncher/`). Route every external command (`virsh`, `virt-install`, `ksvalidator`, `virt-viewer`, `ssh-keygen`, `xdg-open`, `systemctl`) through an injected `process` runner so `tests/fakes.py` mocks all libvirt and `virt-install` calls; unit tests must **never** invoke real libvirt or `virt-install` utilities (guarded via an autouse fixture in `tests/conftest.py` that blocks unmocked `subprocess` execution). Include a test that validates example kickstarts via `pykickstart`.
- **Exit codes:** `0` success, `1` bad input/config, `2` missing prerequisite or target not found, `3` execution/libvirt failure, `130` interrupted.
- **Required Python validation commands:** `uv run ruff format --check`, `uv run ruff check`, `uv run pyrefly check`, `uv run pytest`.

### Ansible & Formatting

- **`.editorconfig`:** UTF-8, LF, 4-space indentation by default, 2-space indentation for YAML/Jinja YAML, trailing newline, no trailing whitespace (exempting `.md`). Validate changed files with `ec FILE [FILE...]`.
- **`.ansible-lint.yml`:** Skip `var-naming[no-role-prefix]`, `name[casing]`, `name[template]`, `yaml[octal-values]`, `yaml[empty-lines]`, and `risky-shell-pipe`.
- **Ansible task conventions:** YAML files begin with `---` and end with a blank line; task names are entirely lowercase state descriptions omitting leading "Ensure"; unquoted octal file modes (`0755`); unquoted strings unless required; use `ansible_facts['...']` instead of deprecated `ansible_*` variables; prefer generic modules (`package`, `service`) over distro-specific ones.
- **Validation command:** `ANSIBLE_CONFIG=ansible/ansible.cfg ansible-lint ansible/`.
- **`AGENTS.md`:** Document all Python, Ansible, EditorConfig, and testing conventions for coding agents working in this repository.

## Configuration Schema & Defaults

All VM and fleet configuration lives in dedicated **TOML** files. Bare `.ks`/`.cfg` files can still be launched directly using configured defaults.

### Resolution Precedence

1. `[vms.<name>]` in the fleet/VM TOML file
2. `[defaults]` in the fleet/VM TOML file
3. `~/.config/kslauncher/defaults.toml` (machine-local user defaults, e.g., default `install_iso` and `os_variant`)
4. Built-in defaults (`vcpus = 1`, `ram = 2048`, `disks = [20]`, `disk_bus = "virtio"`, `storage_pool = "default"`, `network = "default"`, `boot = "bios"`, `attach_install_iso = false`)

CLI flags on `up` do **not** include hardware overrides like `--vcpus`, `--ram`, or `--iso`—those belong in config files so deployments stay declarative and reproducible.

### Strict Early TOML Validation

Every TOML file is validated in full at parse time before any libvirt action runs:

- Reject unknown top-level keys, unknown `[defaults]`/`[network]`/`[vms.<name>]` keys, and empty `[vms]` tables.
- Validate types and bounds (`vcpus >= 1`, `ram >= 256`, non-empty `disks` of positive integer GB values, valid `disk_bus` and `boot` enum values, valid IPv4 addresses, valid CIDR and DHCP bounds for `[network]`, non-colliding IPs within a fleet).
- Verify all referenced files (`install_iso`, `isos`, `kickstart`, existing `ssh_key` path) exist and are readable.
- Render every `.j2` template and run Kickstart syntax validation across all target VMs before creating any network or VM.

### Temporary vs. Persistent ISOs

- `install_iso`: Passed to `virt-install --location` for Anaconda installation only. Once installation finishes and the VM reboots into the installed OS, `--location` does **not** remain attached—you never need to toggle any setting before or after install.
- `attach_install_iso` (default `false`): Leave `false` for normal temporary install ISOs. Set `true` only when you want `install_iso` to *also* stay mounted permanently after install as a read-only CD-ROM (`--disk <iso>,device=cdrom,readonly=on`, e.g., `rhel-lab`'s `/mnt/dvd` offline repo). Always placed *after* all hard disks in `virt-install` so external snapshot memory files land in the images pool rather than the ISOs pool.
- `isos` (default `[]`): Optional list of additional persistent read-only ISOs to mount as CD-ROMs (also ordered after hard disks).

### `virt-install` Predictability & Pass-Through

First-class TOML keys cover the common parameters `kslauncher` needs to understand directly (`os_variant`, `vcpus`, `ram`, `disks`, `disk_bus`, `storage_pool`, `boot`, `network`, `nic_pci_slot`, `install_iso`, `attach_install_iso`, `isos`, `kickstart`). To expose every remaining `virt-install` option cleanly, two pass-through arrays are supported at both `[defaults]` and `[vms.<name>]`:

- `virt_install_args = [...]`: Appended verbatim to the `virt-install` invocation.
- `extra_args = [...]`: Appended to `--extra-args` alongside `inst.ks=file:...` (e.g., `["inst.text", "console=ttyS0"]`).

### Per-Host Jinja2 Variables (`.j2` Kickstarts)

Plain `.ks`/`.cfg` files are staged verbatim. When a `kickstart` path ends in `.j2`, `kslauncher` renders it with Jinja2 using:

- `vm`: Resolved VM fields (`name`, `ip`, `vcpus`, `ram`, `disks`, `network`, `ssh_users`, `ssh_public_key`, `ssh_private_key`).
- `fleet`: Fleet name and resolved network info (`name`, `domain`, `cidr`, `gateway`).
- Arbitrary user-defined variables merged from `[defaults.vars]` and `[vms.<name>.vars]` (per-host overrides win), passed directly into the Jinja context.

### Networking Model

- **Default (no network specified):** Attach VMs to libvirt's existing `default` network. Never created or deleted by `kslauncher`.
- **Existing network by name (`network = "my-net"`):** Attach VMs to a pre-existing libvirt network. Never deleted by `kslauncher`.
- **Fleet-owned `[network]` table:** Define and start a dedicated libvirt network (e.g., `lab-example-com` on `172.25.250.0/24`) tagged in XML `<metadata>` as `kslauncher`-managed. `kslauncher rm` destroys and undefines it *only* if `kslauncher` created it and no remaining VMs reference it.

### Example Fleet Config (`examples/rhel-lab/lab.toml`)

```toml
fleet = "rhel-lab"

[defaults]
os_variant = "rhel10.0"
install_iso = "/var/lib/libvirt/images/isos/rhel-10.0-x86_64-dvd.iso"
attach_install_iso = true
kickstart = "ks-server.cfg.j2"
disk_bus = "sata"
nic_pci_slot = 8
ssh_users = ["student", "root"]
ssh_key = "auto"

[network]
name = "lab-example-com"
domain = "lab.example.com"
cidr = "172.25.250.0/24"
dhcp_range = ["172.25.250.128", "172.25.250.254"]

[vms.workstation]
ip = "172.25.250.9"
vcpus = 2
ram = 6000
disks = [20]
groups = ["graphical_workstations"]
vars = { system_type = "graphical" }

[vms.servera]
ip = "172.25.250.10"
disks = [10, 5, 5, 5]
groups = ["headless_servers"]
vars = { system_type = "headless" }

[vms.serverb]
ip = "172.25.250.11"
disks = [10, 5, 5, 5]
groups = ["headless_servers"]
vars = { system_type = "headless" }

[vms.serverc]
ip = "172.25.250.12"
disks = [10, 5, 5, 5]
groups = ["headless_servers"]
vars = { system_type = "headless" }
```

## CLI Design & Unified Target Resolution

### Shared Resolution Rules

All subcommands use a single consistent target resolver:

- **Config-file commands (`up`, `validate`):**
  1. Explicit path passed (`kslauncher up path/to/lab.toml`, `kslauncher validate path/to/foo.ks`) → use that file.
  2. Explicit `--fleet <path-or-name>` (supported on `validate` too): if it is a `.toml` file path, validate it; otherwise look up the stored source config path for that fleet in libvirt `<metadata>`, or error out if not found.
  3. Neither passed → **CWD auto-discovery**: look for `lab.toml` or a sole `*.toml` file in the current working directory. If none or multiple ambiguous `.toml` files exist, error out clearly. (For `up`, trailing VM names restrict creation to that subset after validating the full TOML.)
- **Existing-VM lifecycle commands (`rm`, `snap`, `ps`, `inventory`):**
  1. Explicit VM name(s) passed as positional arguments (e.g., `kslauncher snap revert servera serverb`).
  2. Explicit `--fleet <name-or-toml>`: if it is an existing `.toml` file path, read its fleet name / VM list; otherwise query libvirt `<metadata>` for all VMs tagged `fleet=<name>`. Error out if no matching VMs exist.
  3. Neither VM names nor `--fleet` passed → **same CWD auto-discovery** as above (finds the single `.toml` in CWD and targets its fleet). Error out if none or ambiguous.

### Commands

- `kslauncher doctor`: Runs all environment checks (`virsh`, `virt-install`, `qemu:///system` access, `libvirt` group membership, default storage pool, `ksvalidator`, `virt-viewer`, `cockpit-machines` / `cockpit.socket`) and reports actionable status on both standard and atomic/bootc hosts.
- `kslauncher validate [config.toml | file.ks] [--fleet <name-or-toml>]`: Runs early pre-flight checks, strict full-TOML validation, `.j2` template rendering, and `ksvalidator` on every Kickstart without touching libvirt.
- `kslauncher up [config.toml | file.ks] [vm...] [--replace] [--config-user-access] [--dry-run]`: Runs full early validation first, ensures optional `[network]`, stages kickstarts, creates missing VMs via `virt-install --metadata`, skips existing VMs (printing drift notices if hashes changed), and optionally configures user SSH access.
- `kslauncher ps [--fleet <name-or-toml>]`: Lists `kslauncher`-managed VMs from libvirt `<metadata>` (name, fleet, state, IP, snapshot count, drift status). Without `--fleet`, lists all `kslauncher`-managed VMs across fleets.
- `kslauncher rm [vm...] [--fleet <name-or-toml>] [--keep-network] [--yes]`: Destroys and undefines target VMs (`--snapshots-metadata`), walks domain and snapshot XML `<backingStore>` chains to remove base disks, external overlays, and memory files via `virsh vol-delete` (and refreshes pools), removes managed networks if no other VMs attach to them, removes staged kickstarts, and cleans matching `~/.ssh/config.d/kslauncher-<fleet>.conf`, auto-generated keys, and `known_hosts` entries.
- `kslauncher inventory [vm...] [--fleet <name-or-toml>] [--json]`: Emits a clean Ansible inventory (YAML by default, or JSON via `--json`) using static IPs from config/metadata or live IPs via `virsh domifaddr`, plus groups and SSH settings. No wrapper shims—redirect to a file or pipe directly to `ansible-playbook -i`.
- `kslauncher console <vm> [--mode auto|viewer|cockpit|serial]`: Connects to the VM console. In `auto` mode, prefers `virt-viewer` for graphical VMs, falls back to opening Cockpit (`https://localhost:9090/machines` via `xdg-open`) if `cockpit.socket` is active and `cockpit-machines` is installed, and falls back to `virsh console` (default for headless VMs or `--mode serial`).
- `kslauncher snap create [vm...] [--fleet <name-or-toml>] [--snap <name>] [--offline]`: Creates external snapshots across target VMs in parallel. Inspects domain XML to exclude all CD-ROM targets (`--diskspec <target>,snapshot=no`) so no ISO overlays are created; uses `--disk-only --atomic` for shut-off VMs and `--memspec` in the images pool for running VMs (unless `--offline` shuts down gracefully first). Auto-generates a timestamped name if `--snap` is omitted.
- `kslauncher snap list [vm...] [--fleet <name-or-toml>]`: Lists snapshots and creation timestamps per VM.
- `kslauncher snap revert [vm...] [--fleet <name-or-toml>] [--snap <name>]`: Reverts target VMs to `--snap <name>` or to each VM's **latest** snapshot by `<creationTime>` when `--snap` is omitted. Inside a fleet directory, `kslauncher snap revert` reverts every VM in that fleet to its latest snapshot; from anywhere else, `kslauncher snap revert --fleet rhel-lab` does the same.
- `kslauncher snap rm [vm...] [--fleet <name-or-toml>] --snap <name>`: Deletes the named snapshot cleanly across target VMs.

## Optional Post-Launch Ansible Playbooks (`ansible/`)

Keep optional Ansible automation decoupled from `kslauncher` itself so it works against *any* VM fleet via `kslauncher inventory`:

- `ansible/setup_host.yml`: Runs `roles/virtualization` to install `@virtualization` (or verify required RPMs on atomic/bootc hosts) and add the user to the `libvirt` group.
- `ansible/configure_vms.yml`: Optional post-launch guest configuration usable on `examples/rhel-lab/` or any personal fleet. Runs:
  - `roles/base`: Installs `kitty` and `ghostty` terminfo entries, Vim config (`vimrc`, YAML/Ansible ftplugins), and common ergonomics (ported from `ansible_kickstart`).
  - `roles/serial_console`: Configures serial console sizing (`serial-size.conf`) for clean `virsh console` sessions (ported from `ansible_kickstart`).

Example usage after `kslauncher up`:

```sh
kslauncher inventory --fleet rhel-lab > /tmp/rhel-lab-inventory.yml
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i /tmp/rhel-lab-inventory.yml ansible/configure_vms.yml
```

## Repository Layout

```text
kslauncher/
├── pyproject.toml               # uv_build, ruff, pyrefly (strict), pytest, pykickstart, jinja2
├── uv.lock
├── .editorconfig                # Borrowed from /opt/homelab-automation
├── .ansible-lint.yml            # Borrowed from /opt/homelab-automation
├── AGENTS.md                    # Python, Ansible, EditorConfig, and testing conventions
├── src/
│   └── kslauncher/
│       ├── __init__.py
│       ├── cli.py               # argparse subcommands & shared target resolution
│       ├── config.py            # Strict full-TOML parsing, defaults merging, typed models
│       ├── errors.py            # Typed exceptions mapped to exit codes (1, 2, 3)
│       ├── process.py           # Injected subprocess runner for virsh/virt-install/tools
│       ├── preflight.py         # Early checks & `kslauncher doctor`
│       ├── kickstart.py         # Raw staging, Jinja2 rendering with per-host vars, ksvalidator, hashing
│       ├── libvirt.py           # virsh/virt-install wrappers, XML metadata, volume/backingStore walker
│       ├── access.py            # Opt-in --config-user-access, keygen, symmetric cleanup
│       ├── inventory.py         # Ansible YAML/JSON inventory generator
│       ├── console.py           # virt-viewer / Cockpit / virsh console launcher
│       └── snapshots.py         # Phase 2: parallel external snap create/list/revert/rm
├── tests/
│   ├── conftest.py
│   ├── fakes.py                 # Fake command runner & XML fixtures (no live libvirt required)
│   └── test_*.py
├── ansible/                     # Optional host prereqs & post-kslauncher VM playbooks
│   ├── ansible.cfg
│   ├── setup_host.yml
│   ├── configure_vms.yml
│   └── roles/
│       ├── virtualization/      # Supports standard & atomic/bootc hosts
│       ├── base/                # kitty/ghostty terminfo, vimrc, ftplugins
│       └── serial_console/      # serial-size.conf
├── examples/
│   └── rhel-lab/                # Flagship example (ported from ansible_kickstart)
│       ├── README.md
│       ├── lab.toml
│       └── ks-server.cfg.j2
├── vms/                         # Gitignored local directory for personal TOML/kickstart files
├── kslauncher-plan.md           # This plan
├── .gitignore
├── LICENSE
└── README.md
```

## Phased Delivery Roadmap

### Phase 0: Tooling, Conventions & `AGENTS.md`

1. **Create `pyproject.toml` with `uv` (`src/` layout):** Configure `uv_build`, `src/kslauncher/`, `jinja2` runtime dep, and `dev` group (`ruff`, `pyrefly`, `pytest`, `pytest-cov`, `pykickstart`), matching `/opt/homelab-automation/immutable/imgman/pyproject.toml` (`ruff` rules `I`, `UP`, `B`, `SIM`, `ANN`; `pyrefly` `preset = "strict"`; `pytest` strict markers/config with `--cov=kslauncher --cov-fail-under=85`). Generate `uv.lock`.
2. **Add `.editorconfig` and update `.ansible-lint.yml`:** Borrow conventions from `/opt/homelab-automation/.editorconfig` and `/opt/homelab-automation/.ansible-lint.yml`. Update `.gitignore` to ignore `vms/`, `.venv/`, and Python build/cache artifacts.
3. **Create `AGENTS.md`:** Document Python conventions (`uv`, `ruff`, `pyrefly` strict typing, `NewType`, frozen dataclasses, `assert_never`, injected `process` runner, `tests/fakes.py`), Ansible conventions (lowercase state task names, unquoted octal modes, `ansible_facts`, generic modules), `.editorconfig` / `ec` workflow, and exact validation commands.
4. **Scaffold minimal `src/kslauncher/__init__.py` + smoke test:** Verify `uv run ruff format --check`, `uv run ruff check`, `uv run pyrefly check`, `uv run pytest`, and `ec` all pass cleanly before Phase 1 feature code begins.

### Phase 1: MVP (`kslauncher` Core + Optional Ansible Playbooks + `examples/rhel-lab/` + Branch Transition)

1. **Core Types, Errors & Process Runner (`errors.py`, `process.py`, `tests/fakes.py`, `tests/conftest.py`):** Define `NewType` identifiers, frozen dataclasses, typed error hierarchy with exit codes, injectable subprocess runner, and an autouse pytest guard ensuring unit tests never invoke real `virsh`/`virt-install` binaries. Every function input and return type is explicitly annotated under `ruff` (`ANN`) and `pyrefly` (`preset = "strict"`).
2. **Strict Config & Early Validation (`config.py`, `preflight.py`, `kickstart.py`):** Implement full-TOML validation (reject unknown keys, validate bounds/CIDRs/paths upfront), defaults hierarchy, shared target/CWD resolver, `doctor`, `validate`, Jinja2 rendering with `[defaults.vars]` + `[vms.<name>.vars]`, `ksvalidator`/`pykickstart` checks, and SHA-256 hashing.
3. **Libvirt Engine & `<metadata>` (`libvirt.py`):** Implement `qemu:///system` wrappers, managed `[network]` define/start/teardown, `virt-install` builder (`install_iso` temporary by default, `attach_install_iso` + `isos` after hard disks, `virt_install_args` and `extra_args` pass-through, `--initrd-inject`, `--metadata`), `up` (additive idempotency, drift notices, `--replace`, `--dry-run`), `ps`, and `rm` (full XML `<backingStore>` + volume cleanup via `virsh vol-delete`).
4. **Opt-in Access, Inventory & Console (`access.py`, `inventory.py`, `console.py`):** Implement `--config-user-access` (`~/.ssh/config.d/kslauncher-<fleet>.conf`, disposable keypair generation, symmetric cleanup on `rm`), `kslauncher inventory` (YAML/JSON), and `kslauncher console` (`virt-viewer` / Cockpit fallback / `virsh console`).
5. **Migrate `main` Branch, Port `rhel-lab` & Optional Ansible Playbooks:** Port `ks-server.cfg.j2` into `examples/rhel-lab/` and `setup_host.yml`, `configure_vms.yml`, `roles/virtualization`, `roles/base` (kitty/ghostty terminfo, vimrc), and `roles/serial_console` into `ansible/` (conforming to Phase 0 Ansible conventions and `ansible-lint`); remove `Vagrantfile` and committed `files/lab_rsa*`; rewrite `README.md` around `kslauncher` and `examples/rhel-lab/` while removing legacy branch documentation.
6. **Verify Phase 1:** Pass `ruff`, `pyrefly`, `pytest` (meeting ≥85% coverage with zero real libvirt/`virt-install` calls, plus `pykickstart` validation of `examples/rhel-lab/ks-server.cfg.j2`), `ansible-lint`, and `ec`; install via `uv tool install --editable .`; verify `kslauncher doctor`, `kslauncher validate`, `kslauncher up --dry-run`, and a live end-to-end VM test (`up` → `ps` → `inventory` → optional `configure_vms.yml` → `rm`).

### Phase 2: Snapshots & Revert (Immediately Following Phase 1)

1. **Snapshot Engine (`snapshots.py`):** Implement XML CD-ROM auto-exclusion (`--diskspec <target>,snapshot=no`), live (`--memspec` in images pool) vs. offline (`--disk-only --atomic`) external snapshot creation, `<creationTime>` parsing for latest-snapshot resolution, and parallel execution across fleet VMs via `ThreadPoolExecutor`.
2. **CLI Commands (`snap create`, `snap list`, `snap revert`, `snap rm`):** Wire the shared target resolver so `kslauncher snap revert` (from a fleet dir) or `kslauncher snap revert --fleet rhel-lab` (from anywhere) reverts every VM in the fleet to its latest snapshot, while `--snap <name>` targets a specific snapshot.
3. **Overlay Cleanup & `rm` Integration:** Ensure `kslauncher rm` cleanly removes all external snapshot overlays, abandoned post-revert branch overlays, and memory files via `virsh vol-delete` without leaving stray files in `default` or `isos` pools.
4. **Verify Phase 2:** Add unit tests covering multi-disk + CD-ROM XML parsing, timestamp sorting across uneven VM snapshot histories, and live vs. offline command generation (all mocked, maintaining ≥85% coverage); pass all Phase 0 linters/typechecks/tests; run live end-to-end verification (`up` → `snap create` → mutate guest → `snap revert` → confirm clean state → `rm`).

## Implementation Notes

- **Kickstart staging path (sudo-free):** Because `virt-install --initrd-inject` reads the kickstart file as the invoking user, stage rendered/copied kickstarts under `~/.cache/kslauncher/kickstarts/<fleet>/ks-<vm>.cfg` rather than `/var/lib/libvirt/kickstarts` (avoids `sudo` and SELinux relabeling; cleaned up on `kslauncher rm`).
- **SSH `Include` setup (`--config-user-access`):** Ensure `~/.ssh/config.d/` exists with mode `0700` and that `Include config.d/*.conf` is present at the top of `~/.ssh/config` (`0600`). On `kslauncher rm`, delete only `~/.ssh/config.d/kslauncher-<fleet>.conf`, any auto-generated keys in `~/.local/share/kslauncher/keys/`, and `known_hosts` entries via `ssh-keygen -R`, leaving the user's `~/.ssh/config` untouched.
- **Bare `.ks` defaults:** When `kslauncher up path/to/desktop25.ks` is invoked without a TOML file, derive both the default VM name and fleet name from the file stem (`desktop25`).
- **Porting from `ansible_kickstart`:** Adapt `origin/ansible_kickstart:files/ks-server.cfg.j2` from Ansible's `item.*` / `rhel_lab_*_key` variables to `kslauncher`'s Jinja context (`vm.name`, `vm.ip`, `system_type`, `vm.ssh_private_key`, `vm.ssh_public_key`). Leave the existing `main-rhel9.3` git tag untouched so the old Vagrant setup remains accessible in git history.

