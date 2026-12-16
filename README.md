# ppyy

**Pick Paths, Yield Your Way.** An interactive, programmable dependency resolver for Unix.

Requires Python 3.6+. Install from this checkout with `python -m pip install .`.

## Try it

Save as `install.py` and run `python install.py`. This example prints each step.

```python
import os
import sys
from shutil import which

from ppyy import predicate, when, need_first, done_when, execute_interactively


@predicate
def unix(ctx):
    return os.name == "posix"


@predicate
def macos(ctx):
    return sys.platform == "darwin"


@when(enabled_any=[unix, macos])
def install_python(ctx):
    print("Install Python")


@when(enabled=unix, disabled=macos)
def install_uv_unix(ctx):
    print("Install uv with shell installer")


@when(enabled=macos)
def install_uv_macos(ctx):
    print("Install uv with Homebrew")


@need_first(install_uv_macos, install_uv_unix)
def install_uv(ctx):
    print("uv ready")


@need_first(install_uv)
def install_ipython_uv(ctx):
    print("Install IPython with uv")


@need_first(install_python)
def install_ipython_pip(ctx):
    print("Install IPython with pip")


@predicate
def install_ipython_done(ctx):
    return which("ipython") is not None


@done_when(install_ipython_done)
@need_first(install_ipython_uv, install_ipython_pip, ask=True)
def install_ipython(ctx):
    print("IPython ready")


if __name__ == "__main__":
    execute_interactively()
```

## How choices work

1. ppyy plans all eligible top-level tasks in registration order. Tasks
   referenced by `need_first` run only as dependencies. Use `@when()` for an unconditional task.
2. For each `need_first`, ppyy checks alternatives in order, including their
   prerequisites. The first runnable path wins by default. With `ask=True`,
   choose between runnable alternatives when more than one remains.
3. After all decisions, ppyy runs dependencies before their parents. Shared
   dependencies run once per execution. Exceptions stop execution. No other installer runs as a fallback.

In a terminal, review the full plan before starting. Brackets mark the selected
option. Its prerequisites appear below. A selected option gets its own row
only if it has another choice to make.

```text
> install_ipython             [install_ipython_uv]  install_ipython_pip
    install_uv          ?
      install_uv_macos  ?

Enter Run   s Save   q Quit   ↑↓ Move   ←→ Choose
```

Use ↑/↓ to move and ←/→ to cycle choices. The tree updates immediately.
Press **s** to save current choices and keep editing, **Enter** to execute,
or **q** to quit and keep changes. One-time reruns stay unsaved. Redirected input
or output uses numbered prompts instead, where an empty answer cancels.

With `@done_when(check)`, a true result from `check(ctx)` marks the task as
complete. Its prerequisites need no further work, and its parent can run.
The status column shows the result at planning time. `✓` means complete,
a blank cell means the check returned false, and `?` means no check is defined.
Completed `ask=True` rows default to **skip**. Pick an action on the row to
rerun it once. Saved choices and section **On** never trigger a reinstall.
Section **Off** also clears manually selected reruns.
Terminals narrower than 30 columns omit the status column.

Predicates should have no side effects. All supplied `when` conditions must pass.
A true `disabled` vetoes the task. A nonempty `enabled_any` needs one match.
Predicates and tasks share one dictionary, optionally supplied as `ctx`.

For unattended use, import `execute` from `ppyy` and call `execute(install_ipython)`. This takes the first
eligible path even for `ask=True` and ignores saved interactive answers.

## Section toggles

Use the same `section` name to group optional choices. Put a no-op
first and keep the parent empty. The selected alternative performs the work.

```python
def skip(ctx):
    pass


def install_editor(ctx):
    print("Install editor")


@need_first(skip, install_editor, ask=True, section="Tools")
def editor(ctx):
    pass
```

Use `section="Tools/Python"` and `section="Tools/Rust"` to nest sections.
Toggling **Tools** affects both branches. Toggling **Python** leaves **Rust**
unchanged. Each header reflects all selectable items beneath it.

On a terminal section row, **Right** enables every available item, keeping
existing selections and choosing the first action for skipped items.
**Left** selects the no-op for every item. Individual choices remain editable.
A mixed section has both enabled and skipped items. Numbered prompts still
ask about each item separately.

## Interrupted runs

Each answer is saved atomically in a private directory under the system temp
directory, keyed by user and script path. Use stable, unique function names.
Restarting restores still-eligible answers. Execution starts from the beginning
after confirmation in the terminal. Make installers safe to rerun. Context and step
completion are not saved. Success clears the file. To discard pending answers,
run `from ppyy._decisions import decision_path` and
`if decision_path().exists(): decision_path().unlink()` inside the installer before planning.

To keep choices after success, pass an explicit file path. Missing parent
directories are created on save. Numbered prompts ask for confirmation before
running a plan that reuses persistent choices.

```python
from pathlib import Path

execute_interactively(state_path=Path.home() / ".local/state/home-install")
```
