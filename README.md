# ppyy

**Pick Paths, Yield Your Way.** An interactive, programmable dependency resolver for Unix.

Requires Python 3.6+. Install from this checkout with `python -m pip install .`.

## Try it

Save as `install.py` and run `python install.py`. This example prints each step.

```python
from shutil import which

from ppyy import execute_interactively, setup
from ppyy.platform import is_linux, is_macos


@setup(
    "Tools", "uv", action="install",
    done_when=lambda ctx: which("uv") is not None,
)
def install_uv(ctx):
    print("Install uv")


@setup(
    "Tools/Python", "IPython", action="uv",
    need=[install_uv],
    enabled_any=[is_linux, is_macos],
    done_when=lambda ctx: which("ipython") is not None,
)
def install_ipython(ctx):
    print("Install IPython with uv")


if __name__ == "__main__":
    execute_interactively()
```

Add another decorated function above the call to `execute_interactively()`.
The section appears automatically. Select **uv** on the IPython row to
select the missing prerequisite too. Edit either row before pressing Enter.
A completed prerequisite stays skipped.

## Installer helpers

Use `item` for a row of zero-argument actions. The picker adds **skip** first.
Section **On** uses the first action for pending rows. Use stable, unique
section and label pairs so saved choices survive changes to the menu.

```python
from pathlib import Path
from shutil import which

from ppyy import command, execute_interactively, item, setup
from ppyy.files import Files
from ppyy.packages import package
from ppyy.platform import is_macos


@setup(enabled=is_macos)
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
  Rows with no actions are omitted. Use `need=[task]` for all choices or
  `action_needs={"cargo": install_cargo}` for a single choice. The return
  value is the task, or `None` for an omitted row. A missing required row
  makes its dependent unavailable.
- `package` checks the executable name on PATH. Separate aliases with commas.
  Cargo, uv and custom npm actions come before other custom actions, then
  Ubuntu apt or macOS Homebrew and casks. Pass custom actions as callables.
  Use `managers={"uv": install_uv}` to select a manager only for its own
  installation method. Use `need` for prerequisites shared by every method.
  Built-in installers run unattended. If an install requires privileges,
  arrange authorization before execution. A command that needs a password
  fails without prompting. Custom actions control their own input.
- `ppyy.platform` provides `is_macos`, `is_linux`, `is_ubuntu` and `is_wsl`. Call them directly
  or pass them to `@setup`. Use `is_ubuntu(before="24.04")` to match known Ubuntu
  releases strictly older than 24.04.
- On a zero-argument helper with only availability conditions, `@setup` checks conditions with an
  empty context each time you call it. A failed check skips the entire body.
  A zero-argument generator checks conditions when iteration starts and
  yields nothing if disabled. On a task taking `ctx`, the resolver checks
  conditions during planning.
- `Files(root, home)` resolves sources under `root` and destinations under
  `home`. You can also import `directory`, `link`, `hardlink` and `copy_sample`
  from `ppyy.files` for the default working directory and home directory.
  Links and copies select missing directory tasks. Switching off a directory
  deselects its pending children. A conflicting regular file can be backed up as `.bak` before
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

## Declaring tasks

Use `@setup()` for an unconditional task taking `ctx`. Pass
`section` and `label` as the first two arguments. All other options are
keyword-only.

- `need=[a, b]` requires both tasks in list order. A completed task already
  satisfies the requirement. An unavailable prerequisite blocks its parent.
- `need_first=[a, b]` requires one runnable alternative. Set `ask=True` to
  choose among eligible alternatives. Shared prerequisites run once.
- `@setup("Tools")` adds a selectable **skip / run** row for a single action.
  `@setup("Tools", "Editor", action="install")` names the row and replaces **run**.
  Repeat the section and label with different action names to offer multiple choices.
  Use `need_first` on a separate row when a function must run after a chosen prerequisite.
- `done_when=check` marks the task complete when `check(ctx)` returns true.
  Use `enabled`, `disabled` and their group forms for availability.

```python
from ppyy import execute_interactively, setup


@setup("Tools", "uv", action="install")
def install_uv(ctx):
    print("Install uv")


@setup("Tools", "Editor", action="uv", need=[install_uv])
def via_uv(ctx):
    print("Install with uv")


@setup("Tools", "Editor", action="pip")
def via_pip(ctx):
    print("Install with pip")


execute_interactively()
```

The picker shows one **Editor** row with **skip**, **uv**, and **pip**.
Only the selected function and its prerequisites run. Each action has its own
availability conditions. The first available action in declaration order is
the default when turning a section on. Action names must be unique within a
row, and `skip` is reserved.

In the interactive plan, `need=[via_uv]` or `need=[via_pip]` refers to the
shared Editor row. A true `done_when` on any enabled action completes that row.
Calling `execute(via_pip)` directly uses the pip implementation.

## How choices work

1. ppyy plans eligible top-level tasks in registration order. Referenced tasks
   run as dependencies. Optional section rows stay visible for individual selection.
2. For each `need_first`, ppyy checks alternatives in order, including their
   prerequisites. The first runnable path wins by default. With `ask=True`,
   choose between runnable alternatives when more than one remains.
3. After all decisions, ppyy runs dependencies before their parents. Shared
   dependencies run once per execution. Exceptions stop execution. No other installer runs as a fallback.

In a terminal, review the full plan before starting. Brackets mark the selected
option. Optional prerequisites stay in their own sections. Selecting a row
chooses the first available action for each missing prerequisite that is set
to **skip**. Switching a prerequisite off deselects dependent rows. Changing
a method in the same editing session releases automatic selections that
other rows no longer need. Reopening a saved plan treats every saved
selection as explicit.

```text
  Tools               off   [on]
    uv                 skip  [install]
    Python             off   [on]
>     IPython          skip  [uv]

Enter Run   s Save   q/Esc Quit   / Find   ↑↓ Move   ←→ Choose   PgUp/PgDn
```

Use ↑/↓ to move one row or **Page Up**/**Page Down** to move one screen.
Use ←/→ to cycle choices. The tree updates immediately.
Press **s** to save current choices and keep editing, **Enter** to execute,
or press **q** or **Esc** to quit and keep changes. Redirected input
or output uses numbered prompts instead, where an empty answer cancels.

Press **/** to search item and section names as you type. Each word matches
letters in order, ignoring case. Words can appear in any order, so `hpf ext`
finds **hyperfine** under **Extended**. Use ↑/↓ to cycle matches.
**Enter** accepts the highlighted row without running anything. **Esc**
returns to your original position.

With `@setup(done_when=check)`, a true result from `check(ctx)` marks the task as
complete. During execution, ppyy checks again before running each prerequisite,
the selected installer, and the task itself. If an earlier step has completed
the task, ppyy skips its remaining work and continues with the plan.
The status column shows the result at planning time. `✓` means complete,
a blank cell means the check returned false, and `?` means no check is defined.
Completed rows are read-only. Section toggles leave them alone. A saved
choice becomes available again when the completion check returns false.
Terminals narrower than 30 columns omit the status column.

Predicates should have no side effects. All supplied availability conditions must pass.
Use `enabled` and `disabled` for single predicates. Each nonempty
`enabled_any` group needs at least one match and `enabled_all` needs every
match. A true `disabled`, any match in `disabled_any`, or every predicate
matching in a nonempty `disabled_all` vetoes the function. Empty groups
have no effect.
Predicates and tasks share one dictionary, optionally supplied as `ctx`.

For unattended use, import `execute` from `ppyy` and call `execute(install_ipython)`. This takes the first
eligible path even for `ask=True` and ignores saved interactive answers.

## Section toggles

Use the same `section` name to group optional choices.
Use `@setup("Tools/Python")` and `@setup("Tools/Rust")` to nest sections.
Toggling **Tools** affects both branches. Toggling **Python** leaves **Rust**
unchanged. Each header reflects all selectable items beneath it.

On a terminal section row, **Right** enables every available item, keeping
existing selections and choosing the first action for skipped items.
**Left** selects **skip** for every item. Individual choices remain editable.
A mixed section has both enabled and skipped items. Numbered prompts ask about each item
separately and request confirmation if dependencies add actions.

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
`Basic / fd: cargo`. Older files with `__main__.` or `file:` prefixes or repeated row names
still load and are shortened on the next save. Numbered prompts ask for confirmation before
running a plan that reuses persistent choices.

```python
from pathlib import Path

execute_interactively(state_path=Path.home() / ".local/state/home-install/state.yaml")
```
