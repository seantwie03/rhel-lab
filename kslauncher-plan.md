# `kslauncher` Implementation Plan

## Overview

Transform this repository's `main` branch from a Vagrant-based RHEL study lab into **`kslauncher`** (a play on `ksvalidator`), a standalone Python CLI for creating, snapshotting, reverting, and tearing down KVM/libvirt virtual machines from any Kickstart file on disk. The existing RHEL RHCSA/RHCE lab becomes the flagship documented example under `examples/rhel-lab/`. The current Vagrant setup moves to a `vagrant` branch, the `ansible_kickstart` and `vagrant_ansible` branches stay as they are, and `README.md` no longer documents any of them. Optional Ansible playbooks (host virtualization setup and post-create VM customization such as `kitty`/`ghostty` terminfo, Vim config, and serial console) come last, in Phase 3, under `ansible/`. The GitHub repository is renamed from `rhel-lab` to `kslauncher`.

## Core Design Principles

- **Zero Ansible dependency for `kslauncher`:** On any Linux host with libvirt and `virt-install` already installed, `kslauncher` is the only required tool. Ansible remains strictly optional for host virtualization prerequisites (`ansible/setup_host.yml`) and post-create VM configuration (`ansible/configure_vms.yml`).
- **System-level libvirt (`qemu:///system`), sudo-free when in `libvirt` group:** All VMs, networks, and storage volumes live in `qemu:///system`, and every `virsh`, `virt-install`, and `virt-viewer` call passes `--connect qemu:///system` explicitly. Storage cleanup uses `virsh vol-delete` through `libvirtd` rather than direct `rm` on root-owned files in `/var/lib/libvirt/images`.
- **Kickstart delivery via `--initrd-inject`:** Continue using `virt-install --location <iso> --initrd-inject=<ks> --extra-args="inst.ks=file:<basename>"`. Keep `.ks` files pure and unmodified—no inline comment metadata blocks.
- **Fail-fast early validation:** Parse and strictly validate the *entire* TOML config (rejecting unknown keys, invalid types/ranges, bad CIDRs, and missing paths), verify host prerequisites and libvirt access, and render any `.j2` templates with Jinja2 `StrictUndefined` *before* changing any libvirt resources.
- **Kickstart syntax checking is the user's job:** `kslauncher` does not run `ksvalidator`. `kslauncher render <vm>` prints the exact kickstart a VM would receive, so users who want syntax checking can run `ksvalidator <(kslauncher render servera)`.
- **Create or replace, never update:** `kslauncher create` only creates VMs that do not exist yet; for each existing VM tagged with this fleet it prints that the VM was skipped and that `--replace` rebuilds it. A VM or network whose name exists but is not tagged with this fleet is an error. In-place hardware changes (CPU, RAM, disk resizing) are intentionally out of scope—use Virt Manager, Cockpit, or `virsh` for existing VMs, or `kslauncher create --replace` to rebuild.
- **Create, don't run:** `kslauncher` defines VMs and starts their Kickstart installs; it never powers VMs on afterwards. Installs end with the VM shut off, so users can adjust hardware before first boot and start VMs with Virt Manager, Cockpit, or `virsh start`.
- **Confirm before destroying:** Every command that deletes or discards state (`rm`, `create --replace`, `snap revert`) prints exactly what it will do and asks `[y/N]`. `-y`/`--yes` skips the prompt; without a terminal and without `--yes`, the command errors out instead of waiting.
- **Libvirt `<metadata>` as source of truth:** Stamp every `kslauncher`-managed VM (and fleet-owned network) with an XML `<metadata>` namespace (`urn:kslauncher:1`) storing fleet name, absolute source config path, managed network name, IP, groups, SSH users, SSH key path, and the volumes `kslauncher` created. This enables safe `ps`, `snap`, `inventory`, and full `rm` cleanup from any directory without maintaining a separate state database. If stamping fails after `virt-install` succeeds, print a descriptive error naming the VM and leave cleanup to the user (Virt Manager or `virsh`).
- **SSH access configured in TOML, without committed keys:** `ssh_key` and `ssh_config` settings (see [SSH Keys & Config](#ssh-keys--config)) control key generation and `~/.ssh/config.d/kslauncher-<fleet>.conf`. There is no CLI flag for SSH setup, and everything works without the SSH config file.

## Tooling & Repository Conventions (Borrowed from `/opt/homelab-automation`)

### Python (`uv` + `src/` layout, adapted from `imgman`)

- **Packaging & env:** `uv` with `uv_build` backend and `src/kslauncher/` layout, with `[project.scripts] kslauncher = "kslauncher.cli:main"` (`uv tool install --editable .` puts `kslauncher` on `PATH` in `~/.local/bin`). Target `requires-python = ">=3.12"` (native RHEL 10 + Fedora + `uv` compatibility; `imgman` itself requires 3.14).
- **Runtime dependencies:** Python standard library (`tomllib`, `xml.etree.ElementTree`, `subprocess`, `ipaddress`, `pathlib`) plus `jinja2` for `.j2` kickstart templates (plain `.ks`/`.cfg` files bypass Jinja2 completely). No YAML library: the inventory's YAML is written by a small hand-written emitter.
- **Dev dependencies (`[dependency-groups] dev`, pinned in `uv.lock`):** `ruff`, `pyrefly`, `pytest`, `pytest-cov`, and `pykickstart` (used in-process by a test that renders and parses the `examples/rhel-lab/` kickstart; never a runtime dependency).
- **Linting & formatting (`ruff`):** `line-length = 100`, `extend-select = ["I", "UP", "B", "SIM", "ANN"]` (import sorting, modern syntax, bugbear, simplify, required annotations on every function input and return value, with explicit `Any` banned via `ANN401`).
- **Type checking (`pyrefly`):** `preset = "strict"`, `project-includes = ["src", "tests"]`, `search-path = [".", "src"]`. Declare types explicitly across function inputs, return values, and non-obvious local/container bindings; use `NewType` for domain identifiers (`VmName`, `FleetName`, `SnapshotName`, `NetworkName`), frozen dataclasses for config/state, exhaustive union matching with `assert_never`, and parse untyped TOML/CLI/XML into typed models at the boundary. Fix type errors rather than suppressing them.
- **Testing & coverage (`pytest` + `pytest-cov`):** `addopts = ["--strict-markers", "--strict-config", "--cov=kslauncher", "--cov-report=term-missing"]`, `xfail_strict = true`, and the threshold in `[tool.coverage.report] fail_under = 85` (targeting 85–90% coverage across `src/kslauncher/`), so running a single test file doesn't fail on coverage. Route every external command (`virsh`, `virt-install`, `virt-viewer`, `ssh-keygen`, `xdg-open`, `systemctl`) through an injected `process` runner so `tests/fakes.py` mocks all libvirt and `virt-install` calls; unit tests must **never** invoke real libvirt or `virt-install` utilities (guarded via an autouse fixture in `tests/conftest.py` that blocks unmocked `subprocess` execution). Include a test that renders each `examples/rhel-lab/` VM's kickstart and parses it with the `pykickstart` Python API.
- **Exit codes:** `0` success, `1` bad input/config, `2` missing prerequisite or target not found, `3` execution/libvirt failure, `130` interrupted.
- **Required Python validation commands:** `uv run ruff format --check`, `uv run ruff check`, `uv run pyrefly check`, `uv run pytest`.

### EditorConfig & `AGENTS.md`

- **`.editorconfig`:** UTF-8, LF, 4-space indentation by default, 2-space indentation for YAML/Jinja YAML, trailing newline, no trailing whitespace (exempting `.md`). Validate changed files with `ec FILE [FILE...]`.
- **`AGENTS.md`:** Document the Python, EditorConfig, and testing conventions for coding agents working in this repository; Phase 3 adds the Ansible conventions.

## Configuration Schema & Defaults

All VM and fleet configuration lives in dedicated **TOML** files whose names end in `kslauncher.toml` (e.g., `kslauncher.toml`, `lab1.kslauncher.toml`, `lab2-kslauncher.toml`, `lab3_kslauncher.toml`). Any other `.toml` file, such as `pyproject.toml`, is never treated as a fleet config. Bare `.ks`/`.cfg`/`.j2` files can still be launched directly, using the [user defaults file](#user-defaults-file) for `install_iso` and `os_variant`.

Personal configs and kickstarts that contain passwords or keys belong in the gitignored `vms/` directory when kept inside this repository, and should prefer `ssh_key = "generate"` over embedding keys. The README says so.

### Fleet Names

One config file defines one fleet. The optional top-level `fleet` key sets its name; otherwise the name is derived from the filename:

- `<prefix>kslauncher.toml` → `<prefix>` with any trailing `.`, `-`, or `_` stripped (`lab1.kslauncher.toml` → `lab1`, `lab3_kslauncher.toml` → `lab3`).
- A bare `kslauncher.toml` → the name of its parent directory (`examples/rhel-lab/kslauncher.toml` → `rhel-lab`).
- A bare Kickstart file → its file stem, which is also its VM name (`desktop25.ks` → `desktop25`; see [Implementation Notes](#implementation-notes)).

There is deliberately no shared `default` fleet: unrelated configs would collide in it. Because VM metadata records the absolute source config path, `create` errors out if the derived fleet name is already used by VMs from a different config file, and tells the user to set `fleet = "..."`.

### Config Keys

Top level:

- `fleet` (string, optional): Overrides the derived fleet name.
- `[defaults]` (table, optional): Any per-VM key below except `ip`.
- `[network]` (table, optional): A fleet-owned network (see [Networking Model](#networking-model)).
- `[vms.<name>]` (table, at least one required): One VM. `<name>` is the libvirt domain name and must be a valid hostname label.

Per-VM keys, allowed in both `[defaults]` and `[vms.<name>]`:

- `kickstart` (path, required): `.ks`/`.cfg` staged verbatim, or `.j2` rendered with Jinja2.
- `install_iso` (path, required): Passed to `virt-install --location`.
- `os_variant` (string, required): Passed to `virt-install --osinfo`; run `osinfo-query os` for values.
- `attach_install_iso` (boolean, default `false`): Keep `install_iso` attached as a CD-ROM after install.
- `isos` (list of paths, default `[]`): Extra persistent read-only CD-ROMs.
- `vcpus` (integer ≥ 1, default `1`).
- `ram` (integer MiB ≥ 256, default `2048`).
- `disks` (non-empty list of positive integer GiB, default `[20]`).
- `disk_bus` (`"virtio"`, `"sata"`, or `"scsi"`; default `"virtio"`).
- `storage_pool` (string, default `"default"`).
- `boot` (`"bios"`; default `"bios"`). Phase 2 adds `"uefi"`.
- `network` (string): Name of an existing libvirt network. Defaults to `[network].name` when a `[network]` table exists, otherwise `"default"`.
- `nic_pci_slot` (integer, optional): PCI slot on bus 0 for the NIC, for predictable interface names (`8` → `enp0s8`).
- `ip` (IPv4 address, `[vms.<name>]` only, optional): The VM's static address. `kslauncher` does not configure it; the kickstart does, using `vm.ip`. It feeds the SSH config, the inventory, and validation.
- `groups` (list of strings, default `[]`): Ansible inventory groups.
- `ssh_key` (path or `"generate"`, optional): See [SSH Keys & Config](#ssh-keys--config).
- `ssh_users` (list of strings, default `[]`): Users that get SSH config entries.
- `ssh_config` (boolean, default `false`): See [SSH Keys & Config](#ssh-keys--config).
- `virt_install_args` (list of strings, default `[]`): Extra `virt-install` arguments.
- `extra_args` (list of strings, default `[]`): Extra kernel arguments added to `--extra-args`.
- `vars` (table, default `{}`): User-defined Jinja2 variables.

`[network]` keys:

- `name` (string, required).
- `cidr` (IPv4 CIDR, required).
- `domain` (string, optional): DNS domain for the network.
- `dhcp_range` (two IPv4 addresses, optional): No DHCP when unset.
- `gateway` (IPv4 address, optional): Defaults to the first host address in `cidr` (`172.25.250.1`).

Fleet-owned networks always use NAT forwarding and are set to autostart.

### User Defaults File

`$XDG_CONFIG_HOME/kslauncher/defaults.toml` (normally `~/.config/kslauncher/defaults.toml`) holds machine-local defaults such as `install_iso` and `os_variant`. It is optional, may contain only a `[defaults]` table (same keys as a fleet's `[defaults]`), and is validated as strictly as a fleet config. Any fleet TOML value overrides it.

### Resolution Precedence & Paths

1. `[vms.<name>]` in the fleet TOML file
2. `[defaults]` in the fleet TOML file
3. `[defaults]` in the user defaults file
4. Built-in defaults (listed with each key above). `kickstart`, `install_iso`, and `os_variant` have none: validation errors out if a VM ends up without them.

Merging is a plain dictionary merge of the parsed TOML, applied level by level: a higher-level value replaces a lower-level one, including lists (they are not appended). `vars` tables merge key by key, with per-VM keys winning. Paths expand `~` and resolve relative to the directory of the file that set them, not the current directory.

CLI flags on `create` do **not** include hardware overrides like `--vcpus`, `--ram`, or `--iso`—those belong in config files so deployments stay declarative and reproducible.

### Strict Early TOML Validation

Every TOML file is validated in full at parse time before any libvirt action runs. This is the first feature work in Phase 1:

- Reject unknown top-level keys, unknown `[defaults]`/`[network]`/`[vms.<name>]` keys, and empty `[vms]` tables.
- Validate types and bounds as listed in [Config Keys](#config-keys), and that required keys are present for every VM after merging.
- Validate `[network]`: a valid CIDR, and DHCP bounds and gateway inside it.
- Verify all referenced files (`install_iso`, `isos`, `kickstart`, `ssh_key` path and its `.pub`) exist and are readable.
- Reject `vars` keys named `vm` or `fleet`, which would shadow the built-in template context.
- Reject `virt_install_args` entries for flags `kslauncher` builds itself: `--connect`, `--name`, `--disk`, `--network`, `--location`, `--initrd-inject`, `--extra-args`, `--osinfo`/`--os-variant`, `--vcpus`, `--memory`/`--ram`, `--boot`, `--metadata`, `--noautoconsole`, and `--wait`.
- Render every `.j2` template with `StrictUndefined` across all target VMs before creating any network or VM, so a template that uses an undefined variable fails here. Kickstart *syntax* is not checked (see `kslauncher render`).

#### Address Validation & DNS (To Be Decided)

The minimum is to parse each `ip` as an IPv4 address. Options to weigh before going further:

- Require `ip` to fall inside the network's CIDR, outside `dhcp_range`, and not be the gateway, network, or broadcast address. For a fleet-owned `[network]` this is easy; for `default` or another existing network, the CIDR has to be read from libvirt first.
- Require IPs to be unique within the fleet, and possibly against other fleets' VMs on the same network (read from their metadata).
- Static-IP guests aren't registered in libvirt's DNS, so `servera` can't resolve `serverb.lab.example.com`. A fleet-owned network could carry a `<dns><host>` entry for each VM, which the lab needs. Open points: VMs added to the TOML later need `virsh net-update … add dns-host --live --config`; removed VMs need their entries removed; `default` and other existing networks are never modified, so they get no DNS entries.

### Temporary vs. Persistent ISOs

- `install_iso`: Passed to `virt-install --location` for Anaconda installation only. Once installation finishes, `--location` does **not** remain attached—you never need to toggle any setting before or after install.
- `attach_install_iso` (default `false`): Leave `false` for normal temporary install ISOs. Set `true` only when you want `install_iso` to *also* stay mounted permanently after install as a read-only CD-ROM (`--disk <iso>,device=cdrom,readonly=on`, e.g., `rhel-lab`'s `/mnt/dvd` offline repo). Always placed *after* all hard disks in `virt-install` so external snapshot memory files land in the images pool rather than the ISOs pool.
- `isos` (default `[]`): Optional list of additional persistent read-only ISOs to mount as CD-ROMs (also ordered after hard disks).
- **Documented, fixed device order:** hard disks in `disks` order, then `install_iso` (if `attach_install_iso`), then `isos` in list order. Users who refer to devices by name in a kickstart (e.g., `/dev/sr0`) can predict them, though the example mounts the DVD by label instead.

### `virt-install` Pass-Through

`kslauncher` builds the `virt-install` arguments it understands from first-class keys. To expose every remaining `virt-install` option, two pass-through arrays are supported at both `[defaults]` and `[vms.<name>]`:

- `virt_install_args = [...]`: Appended verbatim to the `virt-install` invocation (flags `kslauncher` manages are rejected; see validation above).
- `extra_args = [...]`: Appended to `--extra-args` alongside `inst.ks=file:...` (e.g., `["inst.text", "console=ttyS0"]`).

### Per-Host Jinja2 Variables (`.j2` Kickstarts)

Plain `.ks`/`.cfg` files are staged verbatim. When a `kickstart` path ends in `.j2`, `kslauncher` renders it with Jinja2 (`StrictUndefined`) using:

- `vm`: Resolved VM fields (`name`, `ip`, `vcpus`, `ram`, `disks`, `network`, `ssh_users`, `ssh_public_key`, `ssh_private_key`).
- `fleet`: Fleet name and resolved network info (`name`, `domain`, `cidr`, `gateway`).
- Arbitrary user-defined variables merged from `[defaults.vars]` and `[vms.<name>.vars]` (per-host overrides win), passed directly into the Jinja context.

### SSH Keys & Config

Both keys are allowed in `[defaults]` and `[vms.<name>]`:

- `ssh_key` (default: none): Which keypair the VMs use. It is exposed to `.j2` templates as `vm.ssh_public_key` and `vm.ssh_private_key`, and `kslauncher inventory` emits it as `ansible_ssh_private_key_file`.
  - Unset: no key. A template that references `vm.ssh_public_key` fails validation (`StrictUndefined`).
  - A path (`ssh_key = "~/.ssh/id_ed25519"`): use an existing private key; its public key is read from `<path>.pub`.
  - `"generate"`: on the first `create` or `render` that needs it, run `ssh-keygen` to create a per-fleet keypair at `~/.local/share/kslauncher/keys/<fleet>/id_ed25519`, and reuse it afterwards. It is deleted when the fleet's last VM is removed. This replaces the committed `files/lab_rsa*`.
- `ssh_config` (boolean, default `false`): When `true`, every `create` regenerates `~/.ssh/config.d/kslauncher-<fleet>.conf` from the full TOML. Each VM gets one `Host` entry per `ssh_users` user, using `Hostname <ip>` so `/etc/hosts` and `sudo` are not needed: the first user gets the plain VM name (`servera`) and the others get a suffix (`servera-root`). Because the file is rebuilt each run, VMs added to the TOML appear on the next `create`; `rm` of a single VM rewrites it without that VM, and removing the fleet's last VM deletes it. Setting it back to `false` removes the file on the next `create`.
- **Per-fleet `known_hosts`:** The generated SSH config and the generated inventory both point at `~/.local/share/kslauncher/known_hosts/<fleet>` (`UserKnownHostsFile`, and `ansible_ssh_common_args` in the inventory). `create --replace` and `rm` remove the affected VMs' entries from that file, and removing the fleet's last VM deletes it. The user's `~/.ssh/known_hosts` is never touched.

SSH access works without `ssh_config`: `ssh -i <key> student@172.25.250.10` (host keys then go to the user's own `~/.ssh/known_hosts`, which the user manages).

### Networking Model

- **Default (no network specified):** Attach VMs to libvirt's existing `default` network. Never created or deleted by `kslauncher`.
- **Existing network by name (`network = "my-net"`):** Attach VMs to a pre-existing libvirt network. Never deleted by `kslauncher`.
- **Fleet-owned `[network]` table:** Define and start a dedicated libvirt network (e.g., `lab-example-com` on `172.25.250.0/24`, NAT, autostart) tagged in XML `<metadata>` as `kslauncher`-managed. VMs in the fleet use it unless they set their own `network`. If a network with that name already exists but is not tagged with this fleet, `create` errors out. `kslauncher rm` destroys and undefines it *only* if `kslauncher` created it and no remaining VMs reference it.

### Example Fleet Config (`examples/rhel-lab/kslauncher.toml`)

The fleet name, `rhel-lab`, comes from the directory name. The example's README tells users to change `install_iso` to wherever their RHEL DVD lives.

```toml
[defaults]
os_variant = "rhel10.0"
install_iso = "/var/lib/libvirt/images/isos/rhel-10.0-x86_64-dvd.iso"
attach_install_iso = true
kickstart = "ks-server.cfg.j2"
disk_bus = "sata"
nic_pci_slot = 8
ssh_users = ["student", "root"]
ssh_key = "generate"
ssh_config = true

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

All subcommands use a single consistent target resolver. Positional arguments are always VM names; a config file is only ever passed with `--fleet`, so there is no ambiguity between a path and a VM name.

- **Finding the fleet:**
  1. Explicit `--fleet <path-or-name>`: if it is an existing file (a `*kslauncher.toml` config or a bare `.ks`/`.cfg`/`.j2` Kickstart), use it; otherwise treat it as a fleet name. Config-file commands (`create`, `validate`, `render`) look up that fleet's stored source config path in libvirt `<metadata>`; lifecycle commands (`rm`, `snap`, `ps`, `inventory`) query libvirt `<metadata>` for all VMs tagged `fleet=<name>`. Error out if nothing matches.
  2. No `--fleet` → **CWD auto-discovery**: use the single `*kslauncher.toml` file in the current working directory. If there is none, error out; if there are several, error out listing them and asking for `--fleet`.
- **Narrowing to VMs:** Positional VM names restrict the command to those VMs within the fleet; naming a VM that isn't in the fleet is an error. Config-file commands still validate the full TOML first. `render` requires exactly one VM name.
- **`ps -a`/`--all`:** The only way to see VMs across all fleets.

### Commands

- `kslauncher doctor`: Runs all environment checks (`virsh`, `virt-install`, `qemu:///system` access, `libvirt` group membership, default storage pool, `ssh-keygen`, `virt-viewer`, `cockpit-machines` / `cockpit.socket`) and reports actionable status on both standard and atomic/bootc hosts. If the user is listed in the `libvirt` group but the current login session doesn't have it yet, it says to log out and back in. When run as root (e.g., under `sudo`), it skips the group check.
- `kslauncher validate [vm...] [--fleet <path-or-name>]`: Runs early pre-flight checks, strict full-TOML validation, and `.j2` template rendering (`StrictUndefined`) without changing libvirt.
- `kslauncher render <vm> [--fleet <path-or-name>]`: Prints the VM's final kickstart to stdout: the rendered template for `.j2`, or the file unchanged for plain `.ks`/`.cfg`. Lets users check syntax themselves, e.g. `ksvalidator <(kslauncher render servera)`.
- `kslauncher create [vm...] [--fleet <path-or-name>] [--replace] [--wait] [--dry-run] [-y|--yes]`: Runs full early validation first, ensures optional `[network]`, stages kickstarts, creates missing VMs with `virt-install --noautoconsole` and stamps their `<metadata>`, skips existing VMs tagged with this fleet (saying `--replace` rebuilds them), errors on same-named VMs or networks not tagged with this fleet, and regenerates `~/.ssh/config.d/kslauncher-<fleet>.conf` when `ssh_config = true`. It returns while installs are still running; each VM ends shut off when its install finishes, and `kslauncher` never starts it. `--wait` blocks until every newly created VM has shut off (Ctrl-C exits `130` and leaves the installs running). `--replace` first runs the normal `rm` path (summary and confirmation) on the targeted VMs tagged with this fleet, then creates them again.
- `kslauncher ps [vm...] [--fleet <path-or-name>] [-a|--all]`: Lists `kslauncher`-managed VMs from libvirt `<metadata>` (name, fleet, state, IP, snapshot count) for the CWD or `--fleet` fleet. `-a`/`--all` lists all `kslauncher`-managed VMs across fleets.
- `kslauncher rm [vm...] [--fleet <path-or-name>] [--keep-network] [-y|--yes]`: First prints a summary of everything it will delete and asks `[y/N]`: the VMs and their snapshot counts, every volume (base disks, external overlays, memory files), the managed network if it will be removed, staged kickstarts, and SSH config, `known_hosts`, and key files. Attached storage that `kslauncher` did not create (e.g., a disk added with `virt_install_args` or Virt Manager) is flagged in the summary so the user notices it; it is deleted too once confirmed. CD-ROM ISOs are detached, never deleted. After confirmation it destroys and undefines target VMs (`--snapshots-metadata`), walks domain and snapshot XML `<backingStore>` chains to remove disks, overlays, and memory files via `virsh vol-delete` (and refreshes pools), removes managed networks if no other VMs attach to them, removes staged kickstarts, removes the VMs' entries from the fleet's `known_hosts` file, rewrites `~/.ssh/config.d/kslauncher-<fleet>.conf` without the removed VMs, and deletes those files and any generated key once the fleet's last VM is gone.
- `kslauncher inventory [vm...] [--fleet <path-or-name>] [--json]`: Emits a clean Ansible inventory (YAML by default, or JSON via `--json`) using static IPs from metadata or live IPs via `virsh domifaddr`, plus groups, `ansible_user: root`, the SSH key, and the fleet's `known_hosts` file. Users who need another user edit the generated inventory. No wrapper shims—redirect to a file or pipe directly to `ansible-playbook -i`.
- `kslauncher console <vm> [--mode auto|viewer|cockpit|serial]`: Connects to the VM console. In `auto` mode, prefers `virt-viewer` for graphical VMs, falls back to opening Cockpit (`https://localhost:9090/machines` via `xdg-open`) if `cockpit.socket` is active and `cockpit-machines` is installed, and falls back to `virsh console` (default for headless VMs or `--mode serial`).
- `kslauncher snap create [vm...] [--fleet <path-or-name>] [--snap <name>] [--offline]`: Creates external snapshots across target VMs in parallel. Inspects domain XML to exclude all CD-ROM targets (`--diskspec <target>,snapshot=no`) so no ISO overlays are created; uses `--disk-only --atomic` for shut-off VMs and `--memspec` in the images pool for running VMs (unless `--offline` shuts down gracefully first). If `--snap` is omitted, generates one timestamped name shared by every VM. If some VMs fail, it reports which ones and exits `3`, keeping the snapshots that succeeded.
- `kslauncher snap list [vm...] [--fleet <path-or-name>]`: Lists snapshots and creation timestamps per VM.
- `kslauncher snap revert [vm...] [--fleet <path-or-name>] [--snap <name>] [-y|--yes]`: Reverts target VMs to `--snap <name>` or to each VM's **latest** snapshot by `<creationTime>` when `--snap` is omitted. First prints the snapshot each VM will revert to (`servera → before-lvm-lab`) and asks `[y/N]`. Inside a fleet directory, `kslauncher snap revert` reverts every VM in that fleet to its latest snapshot; from anywhere else, `kslauncher snap revert --fleet rhel-lab` does the same.
- `kslauncher snap rm [vm...] [--fleet <path-or-name>] --snap <name>`: Deletes the named snapshot cleanly across target VMs.

## Repository Layout

```text
kslauncher/
├── pyproject.toml               # uv_build, ruff, pyrefly (strict), pytest, pykickstart (dev), jinja2
├── uv.lock
├── .editorconfig                # Borrowed from /opt/homelab-automation
├── .ansible-lint.yml            # Phase 3; borrowed from /opt/homelab-automation
├── AGENTS.md                    # Python, EditorConfig, testing (and, in Phase 3, Ansible) conventions
├── src/
│   └── kslauncher/
│       ├── __init__.py
│       ├── cli.py               # argparse subcommands & shared target resolution
│       ├── config.py            # Strict full-TOML parsing, defaults merging, typed models
│       ├── errors.py            # Typed exceptions mapped to exit codes (1, 2, 3)
│       ├── process.py           # Injected subprocess runner for virsh/virt-install/tools
│       ├── preflight.py         # Early checks & `kslauncher doctor`
│       ├── kickstart.py         # Raw staging, Jinja2 rendering with per-host vars, `render`
│       ├── libvirt.py           # virsh/virt-install wrappers, XML metadata, volume/backingStore walker
│       ├── access.py            # ssh_key generate/path, ssh_config file, known_hosts, cleanup on rm
│       ├── inventory.py         # Ansible YAML/JSON inventory generator
│       ├── console.py           # virt-viewer / Cockpit / virsh console launcher
│       └── snapshots.py         # Phase 1: snapshot reading; Phase 2: create/revert/rm
├── tests/
│   ├── conftest.py
│   ├── fakes.py                 # Fake command runner & XML fixtures (no live libvirt required)
│   └── test_*.py
├── ansible/                     # Phase 3: optional host prereqs & post-create VM playbooks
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
│       ├── kslauncher.toml
│       └── ks-server.cfg.j2
├── vms/                         # Gitignored local directory for personal TOML/kickstart files
├── kslauncher-plan.md           # This plan
├── .gitignore
├── LICENSE
└── README.md
```

## Phased Delivery Roadmap

### Phase 0: Tooling, Conventions & `AGENTS.md`

1. **Create `pyproject.toml` with `uv` (`src/` layout):** Configure `uv_build`, `src/kslauncher/`, `[project.scripts]`, `jinja2` runtime dep, and `dev` group (`ruff`, `pyrefly`, `pytest`, `pytest-cov`, `pykickstart`), adapted from `/opt/homelab-automation/immutable/imgman/pyproject.toml` (`ruff` rules `I`, `UP`, `B`, `SIM`, `ANN`; `pyrefly` `preset = "strict"`; `pytest` strict markers/config with `--cov=kslauncher`; `[tool.coverage.report] fail_under = 85`). Generate `uv.lock`.
2. **Add `.editorconfig` and update `.gitignore`:** Borrow `/opt/homelab-automation/.editorconfig`. Ignore `vms/`, `.venv/`, and Python build/cache artifacts.
3. **Create `AGENTS.md`:** Document Python conventions (`uv`, `ruff`, `pyrefly` strict typing, `NewType`, frozen dataclasses, `assert_never`, injected `process` runner, `tests/fakes.py`), the `.editorconfig` / `ec` workflow, and exact validation commands.
4. **Scaffold minimal `src/kslauncher/__init__.py` + smoke test:** Verify `uv run ruff format --check`, `uv run ruff check`, `uv run pyrefly check`, `uv run pytest`, and `ec` all pass cleanly before Phase 1 feature code begins.

### Phase 1: MVP (`kslauncher` Core + `examples/rhel-lab/` + Branch Transition)

1. **Core Types, Errors & Process Runner (`errors.py`, `process.py`, `tests/fakes.py`, `tests/conftest.py`):** Define `NewType` identifiers, frozen dataclasses, typed error hierarchy with exit codes, injectable subprocess runner, and an autouse pytest guard ensuring unit tests never invoke real `virsh`/`virt-install` binaries. Every function input and return type is explicitly annotated under `ruff` (`ANN`) and `pyrefly` (`preset = "strict"`).
2. **Config Schema & Strict Validation (`config.py`, `preflight.py`, `kickstart.py`), first:** Implement the full key list from [Config Keys](#config-keys) as typed models, the user defaults file, bare-Kickstart fleets, strict validation (unknown keys, types, bounds, required keys, paths, reserved `vars` names, rejected `virt_install_args` flags), the defaults hierarchy and merge rules, path resolution, the shared target/CWD resolver, `doctor`, `validate`, `render`, and Jinja2 rendering (`StrictUndefined`) with `[defaults.vars]` + `[vms.<name>.vars]`.
3. **Libvirt Engine & `<metadata>` (`libvirt.py`, snapshot reading in `snapshots.py`):** Implement `qemu:///system` wrappers, managed `[network]` define/start/teardown, `virt-install` builder (`install_iso` temporary by default, `attach_install_iso` + `isos` after hard disks, `virt_install_args` and `extra_args` pass-through, `--initrd-inject`, `--noautoconsole`), `<metadata>` stamping via `virsh metadata`, `create` (additive, untagged-name errors, `--replace`, `--wait`, `--dry-run`), `ps` (including snapshot counts and `--all`), and `rm` (deletion summary and confirmation, full XML `<backingStore>` + volume cleanup via `virsh vol-delete`, including any snapshot overlays and memory files already present).
4. **SSH Access, Inventory & Console (`access.py`, `inventory.py`, `console.py`):** Implement `ssh_key` (existing path or `generate`), `ssh_config` (regenerated `~/.ssh/config.d/kslauncher-<fleet>.conf`), the per-fleet `known_hosts` file, cleanup on `rm`, `kslauncher inventory` (hand-written YAML emitter and JSON), and `kslauncher console` (`virt-viewer` / Cockpit fallback / `virsh console`).
5. **Migrate `main` Branch & Port `rhel-lab`:** Create a `vagrant` branch from the current `main` and push it. Then, on `main`: port `ks-server.cfg.j2` into `examples/rhel-lab/`; remove `Vagrantfile` and committed `files/lab_rsa*`; rewrite `README.md` around `kslauncher` and `examples/rhel-lab/`, without documenting the legacy branches, and noting that the old lab key remains in git history and must not be reused. Rename the GitHub repository from `rhel-lab` to `kslauncher`.
6. **Verify Phase 1:** Pass `ruff`, `pyrefly`, `pytest` (meeting ≥85% coverage with zero real libvirt/`virt-install` calls, plus rendering each `examples/rhel-lab/` VM's kickstart and parsing it with `pykickstart`), and `ec`; install via `uv tool install --editable .`; verify `kslauncher doctor`, `kslauncher validate`, `kslauncher render`, `kslauncher create --dry-run`, and a live end-to-end VM test (`create --wait` → `virsh start` → `ps` → `inventory` → `ssh` into a VM → `rm`).

### Phase 2: Snapshots, Revert & UEFI (Immediately Following Phase 1)

1. **Snapshot Engine (`snapshots.py`):** Implement XML CD-ROM auto-exclusion (`--diskspec <target>,snapshot=no`), live (`--memspec` in images pool) vs. offline (`--disk-only --atomic`) external snapshot creation, `<creationTime>` parsing for latest-snapshot resolution, and parallel execution across fleet VMs via `ThreadPoolExecutor` with a shared snapshot name and a per-VM failure report.
2. **CLI Commands (`snap create`, `snap list`, `snap revert`, `snap rm`):** Wire the shared target resolver so `kslauncher snap revert` (from a fleet dir) or `kslauncher snap revert --fleet rhel-lab` (from anywhere) reverts every VM in the fleet to its latest snapshot after a per-VM confirmation, while `--snap <name>` targets a specific snapshot.
3. **Post-Revert Overlay Cleanup:** Ensure `kslauncher rm` also removes abandoned post-revert branch overlays without leaving stray files in `default` or `isos` pools.
4. **UEFI Support:** Accept `boot = "uefi"`; `rm` passes `--nvram` to `virsh undefine`; check how NVRAM behaves when reverting an external snapshot and document the result.
5. **Verify Phase 2:** Add unit tests covering multi-disk + CD-ROM XML parsing, timestamp sorting across uneven VM snapshot histories, and live vs. offline command generation (all mocked, maintaining ≥85% coverage); pass all Phase 0 linters/typechecks/tests; run live end-to-end verification (`create --wait` → `virsh start` → `snap create` → mutate guest → `snap revert` → confirm clean state → `rm`).

### Phase 3: Optional Ansible Playbooks (`ansible/`)

Keep optional Ansible automation decoupled from `kslauncher` itself so it works against *any* VM fleet via `kslauncher inventory`:

- `ansible/setup_host.yml`: Runs `roles/virtualization` to install `@virtualization` (or verify required RPMs on atomic/bootc hosts) and add the user to the `libvirt` group.
- `ansible/configure_vms.yml`: Optional post-create guest configuration usable on `examples/rhel-lab/` or any personal fleet. Runs:
  - `roles/base`: Installs `kitty` and `ghostty` terminfo entries, Vim config (`vimrc`, YAML/Ansible ftplugins), and common ergonomics (ported from `ansible_kickstart`).
  - `roles/serial_console`: Configures serial console sizing (`serial-size.conf`) for clean `virsh console` sessions (ported from `ansible_kickstart`).

Example usage after `kslauncher create --wait` and starting the VMs (Virt Manager or `virsh start`):

```sh
kslauncher inventory --fleet rhel-lab > /tmp/rhel-lab-inventory.yml
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i /tmp/rhel-lab-inventory.yml ansible/configure_vms.yml
```

Conventions:

- **`.ansible-lint.yml`:** Skip `var-naming[no-role-prefix]`, `name[casing]`, `name[template]`, `yaml[octal-values]`, `yaml[empty-lines]`, and `risky-shell-pipe`, as in `/opt/homelab-automation/.ansible-lint.yml`.
- **Task conventions:** YAML files begin with `---` and end with a blank line; task names are entirely lowercase state descriptions omitting leading "Ensure"; unquoted octal file modes (`0755`); unquoted strings unless required; use `ansible_facts['...']` instead of deprecated `ansible_*` variables; prefer generic modules (`package`, `service`) over distro-specific ones. Add these to `AGENTS.md`.
- **Validation command:** `ANSIBLE_CONFIG=ansible/ansible.cfg ansible-lint ansible/`.

Porting notes, to revisit when Phase 3 starts:

- `roles/base` hard-codes the `student` user; make it a variable.
- `roles/virtualization` uses `user_name`, hard-coded to `sean` in the old vars; use the user who invoked `sudo`.
- Drop `python3-libvirt`/`python3-lxml`, which only `community.libvirt` needed.
- The new `ansible.cfg` must not point at an `inventory.yml`.
- Convert quoted `'644'` modes and "Ensure…" task names to the conventions above.

Verify: `ansible-lint` and `ec` pass, and `setup_host.yml` and `configure_vms.yml` run against a live `examples/rhel-lab/` fleet.

## Open Questions

- **Address validation & DNS:** See [Address Validation & DNS](#address-validation--dns-to-be-decided).

## Implementation Notes

- **Kickstart staging path (sudo-free):** Because `virt-install --initrd-inject` reads the kickstart file as the invoking user, stage rendered/copied kickstarts under `~/.cache/kslauncher/kickstarts/<fleet>/ks-<vm>.cfg` rather than `/var/lib/libvirt/kickstarts` (avoids `sudo` and SELinux relabeling; cleaned up on `kslauncher rm`). Create the directory with mode `0700`, since rendered kickstarts can contain passwords and keys.
- **Bare Kickstart files:** `kslauncher create --fleet path/to/desktop25.ks` builds a one-VM fleet named after the file stem (`desktop25`), with every setting coming from the user defaults file and built-in defaults. If that leaves `install_iso` or `os_variant` unset, validation errors out and points at the user defaults file.
- **SSH `Include` setup (`ssh_config = true`):** Ensure `~/.ssh/config.d/` exists with mode `0700` and that `Include config.d/*.conf` is present at the top of `~/.ssh/config` (`0600`). On `kslauncher rm`, touch only `~/.ssh/config.d/kslauncher-<fleet>.conf`, generated keys in `~/.local/share/kslauncher/keys/<fleet>/`, and the fleet's `known_hosts` file, leaving the user's `~/.ssh/config` (including the `Include` line) untouched.
- **Porting from `ansible_kickstart`:** Adapt `origin/ansible_kickstart:files/ks-server.cfg.j2` from Ansible's `item.*` / `rhel_lab_*_key` variables to `kslauncher`'s Jinja context (`vm.name`, `vm.ip`, `system_type`, `vm.ssh_private_key`, `vm.ssh_public_key`). In `%post`, mount the DVD by label (`LABEL=RHEL-10-0-BaseOS-x86_64`) instead of `/dev/sr1`, as a best practice for the example. Leave the existing `main-rhel9.3`, `ansible_kickstart-rhel9.3`, and `vagrant_ansible-rhel9.3` tags and the `ansible_kickstart` and `vagrant_ansible` branches untouched.
