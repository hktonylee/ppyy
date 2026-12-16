# ppyy

**Pick Paths, Yield Your Way.** An interactive, programmable dependency resolver for Unix.

Requires Python 3.6+. Install from this checkout with `python -m pip install .`.

## Try it

Save as `install.py` and run `python install.py`. This example prints each step.

```python
import os
from shutil import which

from ppyy import predicate, when, need_first, done_when, execute_interactively
from ppyy.platform import is_macos


@predicate
def unix(ctx):
    return os.name == "posix"


@when(enabled_any=[unix, is_macos])
def install_python(ctx):
    print("Install Python")


@when(enabled=unix, disabled=is_macos)
def install_uv_unix(ctx):
    print("Install uv with shell installer")


@when(enabled=is_macos)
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

## Installer helpers

Use `item` for a row of zero-argument actions. The picker adds **skip** first.
Section **On** uses the first action for pending rows. Use stable, unique
section and label pairs so saved choices survive changes to the menu.

```python
from pathlib import Path
from shutil import which

from ppyy import command, execute_interactively, item, when
from ppyy.files import Files
from ppyy.packages import package
from ppyy.platform import is_macos


@when(enabled=is_macos)
def mac_tools():
    package("Tools/CLI", "gsed", brew="gnu-sed")


files = Files(Path(__file__).resolve().parent, Path.home())

item("Tools/Python", "ipython", done=which("ipython") is not None,
     uv=command("uv", "tool", "install", "ipython"))
package("Tools/CLI", "rg", cargo="ripgrep", brew="ripgrep", apt="ripgrep")
mac_tools()
files.directory("Shell", ".config/shell")
files.link("Shell", "aliases", ".config/shell/aliases")
files.copy_sample("Shell", "profile.sample", ".profile", private=True)

execute_interactively()
```

- `item` accepts a boolean `done` snapshot. Omit it for unknown status.
  Rows with no actions are omitted.
- `package` checks the executable name on PATH. Separate aliases with commas.
  Cargo, uv and custom npm actions come before other custom actions, then
  Ubuntu apt or macOS Homebrew and casks. Pass custom actions as callables.
- `ppyy.platform` provides `is_macos`, `is_linux`, `is_ubuntu` and `is_wsl`. Call them directly
  or pass them to `@when`. Use `is_ubuntu(before="24.04")` to match known Ubuntu
  releases strictly older than 24.04.
- On a zero-argument registration function, `@when` checks conditions with an
  empty context each time you call it. A failed check skips the entire body.
  A zero-argument generator checks conditions when iteration starts and
  yields nothing if disabled. On a task taking `ctx`, the resolver checks
  conditions during planning.
- `Files(root, home)` resolves sources under `root` and destinations under
  `home`. You can also import `directory`, `link`, `hardlink` and `copy_sample`
  from `ppyy.files` for the default working directory and home directory.
  Each registers choices. Skipping a required directory leaves its children
  untouched. A conflicting regular file can be backed up as `.bak` before
  linking. Existing samples offer diff, replace, append, edit and patch.
- `append_once` and `inject` edit files immediately. Wrap them in a callable
  when offering them as picker actions.

### Named file choices

Pass `choices` instead of `src` to offer several sources for one destination.
The picker lists them in mapping order after **skip**.

```python
files.link(
    "Tmux",
    dst=".tmux_mouse.conf",
    choices={"new": "tmux/mouse_new.conf", "old": "tmux/mouse_old.conf"},
)
files.copy_sample(
    "Tmux",
    dst=".tmux.conf",
    choices={"minimal": "tmux/minimal.conf", "full": "tmux/full.conf"},
)
```

A matching link or sample shows ✓. You can switch between known symlink
targets. Other symlinks and directories are left alone. For an existing
regular file, `backup_<name>` keeps the original as `.bak` and refuses to
overwrite an existing backup.

## Required tasks

Use `@setup(need_all=[a, b])` when both prerequisites must run before a task.
Use `@need_first(a, b)` when either one is enough.

```python
from ppyy import execute_interactively, setup


def install_python(ctx):
    print("Install Python")


def install_git(ctx):
    print("Install Git")


@setup(need_all=[install_python, install_git])
def configure_project(ctx):
    print("Configure project")


execute_interactively()
```

ppyy visits prerequisites in list order and runs shared tasks once. An
unavailable prerequisite makes the parent ineligible. A prerequisite
marked complete by `@done_when` already satisfies the requirement.
If a task also has `@need_first`, its required tasks run before the selected
alternative.

## How choices work

1. ppyy plans all eligible top-level tasks in registration order. Tasks
   referenced by `need_all` or `need_first` run only as dependencies. Use `@when()` for an unconditional task.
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

Enter Run   s Save   q/Esc Quit   ↑↓ Move   ←→ Choose
```

Use ↑/↓ to move and ←/→ to cycle choices. The tree updates immediately.
Press **s** to save current choices and keep editing, **Enter** to execute,
or press **q** or **Esc** to quit and keep changes. Redirected input
or output uses numbered prompts instead, where an empty answer cancels.

With `@done_when(check)`, a true result from `check(ctx)` marks the task as
complete. Its prerequisites need no further work, and its parent can run.
The status column shows the result at planning time. `✓` means complete,
a blank cell means the check returned false, and `?` means no check is defined.
Completed `ask=True` rows default to **skip**. If you select a rerun, the
picker restores that choice when you reopen it. With a persistent `state_path`,
it stays selected even after success. Choose **skip** or turn the section
**Off** to clear it. The original installation choice and section **On**
never schedule a reinstall by themselves.
Terminals narrower than 30 columns omit the status column.

Predicates should have no side effects. All supplied `when` conditions must pass.
Use `enabled` and `disabled` for single predicates. Each nonempty
`enabled_any` group needs at least one match and `enabled_all` needs every
match. A true `disabled`, any match in `disabled_any`, or every predicate
matching in a nonempty `disabled_all` vetoes the function. Empty groups
have no effect.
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
directories are created on save. Use `.yaml` or `.yml` for YAML. Other paths use
JSON. Each `item()` row stores the action name alone, for example
`Basic / fd: cargo`. Older files with `__main__.` prefixes or repeated row names
still load and are shortened on the next save. Numbered prompts ask for confirmation before
running a plan that reuses persistent choices.

```python
from pathlib import Path

execute_interactively(state_path=Path.home() / ".local/state/home-install/state.yaml")
```
