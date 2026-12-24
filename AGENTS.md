# AGENTS.md

This file provides guidance to coding agents working in the `kslauncher` repository.

## Project Overview

`kslauncher` is a standalone Python CLI for creating, snapshotting, reverting, and tearing down KVM/libvirt (`qemu:///system`) virtual machines from Kickstart files. It uses `uv` with the `uv_build` backend and a `src/kslauncher/` package layout targeting Python 3.12+. Runtime dependencies are the Python standard library plus `jinja2` for `.j2` Kickstart templates (no YAML library; inventory YAML is emitted directly).

## Validation Commands

Run all of these before finishing a task and verify every check passes:

```sh
uv run ruff format --check
uv run ruff check
uv run ty check
uv run pytest
ec
```

### Mise Tasks

`mise.toml` pins `editorconfig-checker` under `[tools]` and defines task shortcuts (`fmt`, `fmt-check`, `lint`, `typecheck`, `test`, `ec`, `check`) that wrap the commands above (`mise run check` runs all five validation checks). Do not add `uv` or `python` to `[tools]` (use the global `uv` and let `uv` manage Python), and do not enable `.venv` auto-activation. Update `mise.toml` whenever project validation commands change.

## Python Conventions

- **Formatting & linting (`ruff`):** `line-length = 100` with `extend-select = ["I", "UP", "B", "SIM", "ANN"]`. Every function parameter and return value must have explicit type annotations, and explicit `Any` is disallowed (`ANN401`).
- **Strict type checking (`ty`):** Configured across `src/` and `tests/` with `error-on-warning = true` and strict rules (`missing-override-decorator`, `missing-type-argument`, `non-exhaustive-match`, `possibly-missing-attribute`, `possibly-missing-import`, `possibly-unresolved-reference`, `blanket-ignore-comment`, and unused ignore comments as errors). Declare types explicitly on function inputs, return values, and non-obvious local or container bindings. Fix type errors rather than suppressing them.
- **Domain modeling:** Use `NewType` for domain identifiers (`VmName`, `FleetName`, `SnapshotName`, `NetworkName`), frozen dataclasses for configuration and state, and exhaustive union matching with `assert_never`. Parse untyped TOML, CLI arguments, and libvirt XML into typed models at the boundary.
- **Exit codes:** Map typed errors in `errors.py` to consistent exit codes: `0` success, `1` bad input or config, `2` missing prerequisite or target not found, `3` execution or libvirt failure, `130` interrupted.

## External Commands & Testing

- **Injected process runner:** Route every external command (`virsh`, `virt-install`, `virt-viewer`, `ssh-keygen`, `xdg-open`, `systemctl`) through the injected `process` runner rather than calling `subprocess` directly from domain modules. Pass dependencies (runner, filesystem paths, clock) as parameters so tests can substitute fakes.
- **No live libvirt in unit tests:** Unit tests must never invoke real `virsh`, `virt-install`, or other system tools; use `tests/fakes.py` and keep the autouse `subprocess` guard in `tests/conftest.py` active.
- **Coverage:** `pytest` runs with `pytest-cov` (`--cov=kslauncher`) and `[tool.coverage.report] fail_under = 85` (target 85–90% coverage across `src/kslauncher/`). Give every new behavior unit tests.
- **`pykickstart`:** Development-only dependency used in tests to parse rendered example Kickstart files; never import it in `src/kslauncher/`.

## EditorConfig & Local Files

- Follow `.editorconfig` for all edits: UTF-8, LF line endings, 4-space indentation by default, 2-space indentation for YAML/Jinja YAML, trailing newline, and no trailing whitespace (exempting `.md`).
- Personal configs and Kickstarts containing passwords or keys belong in the gitignored `vms/` directory and must never be committed.
