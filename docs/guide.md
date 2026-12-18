# Writing an installer

## Commands

`pp.commands.run(*args)` runs immediately. `pp.commands.command(*args)` returns
a zero-argument action that runs when called. Both forms also remain available
as `pp.run` and `pp.command`.
For trusted scripts, `pp.commands.run_shell(script, *args, shell="sh")` invokes the selected
shell with `-c`, the script, `--` and the positional arguments.

`pp.commands.run_powershell(script)` invokes `powershell.exe -NoProfile -NonInteractive -Command`.
Both forward options such as `capture_output=True` and `timeout=5` to `run`.

For installers that edit shell startup files, use `pp.commands.run_shell(script, export_path=True)`.
ppyy checks the interactive login shell's PATH before and after a successful run.
It adds newly discovered directories to the Python process's PATH for later tasks
and preserves existing entries. If either check fails, PATH stays unchanged.
The default is `False`. Temporary exports inside the script stay local to that shell.

## Live checks

Each `pp.checks` helper returns a function. Pass it to `done_when` or call it
to get a boolean. Testing the function itself in an `if` always gives a truthy result.

```python
import ppyy as pp

has_git = pp.checks.command_exists("git")
if has_git():
    print("Git is available")
```

| Live check | Existing alias |
|---|---|
| `pp.checks.command_exists` | `pp.is_command_existed` |
| `pp.checks.file_exists` | `pp.files.is_file_existed` |
| `pp.checks.directory_exists` | `pp.files.is_directory_existed` |

## Packages and files

Use `item` for a row of zero-argument actions. The picker adds **skip** first.
Section **On** uses the first action for pending rows. Use stable, unique
section and label pairs so saved choices survive changes to the menu.

```python
from pathlib import Path

import ppyy as pp

pp.files.configure(root=Path(__file__).resolve().parent, home=Path.home())


@pp.package_manager("uv", need=["uv"])
def uv_manager(*args):
    pp.commands.run("uv", "tool", "install", *args)


@pp.package_manager("brew", enabled=pp.platform.is_macos)
def brew_manager(*args):
    pp.commands.run("brew", "install", "--no-ask", "--", *args)


@pp.package_manager("apt", enabled=pp.platform.is_ubuntu)
def apt_manager(*args):
    pp.commands.run("sudo", "apt-get", "install", "-y", "--", *args)


@pp.setup_section("Tools")
def tools():
    @pp.setup_section("Python")
    def python():
        pp.item(
            "uv",
            done=pp.checks.command_exists("uv"),
            pipx=pp.commands.command("pipx", "install", "uv"),
        )
        pp.package("ipython", uv=...)
        pp.package("imgcat", uv=["--with=Pillow", "imgcat"])

    @pp.setup_section("CLI")
    def cli():
        pp.package("rg", brew="ripgrep", apt="ripgrep")
        pp.package("gsed", brew="gnu-sed")


@pp.setup_section("Shell")
def shell():
    pp.files.directory(".config/shell")
    pp.files.link("aliases", ".config/shell/aliases")
    pp.files.copy_file("profile.sample", ".profile", mode=0o600)


pp.execute_interactively()
```

- `item` accepts a boolean or a zero-argument predicate for `done`. Omit it for unknown status.
  Rows with no actions are omitted. Use `need=[task]` for all choices or
  `action_needs={"cargo": install_cargo}` for a single choice. The return
  value is the task, or `None` for an omitted row. A missing required row
  makes its dependent unavailable.
- Register each manager with `@package_manager`. ppyy has no built-in managers.
  The decorator accepts the same enabled and disabled conditions as `@setup`.
  Each label in its `need` list must identify one setup row across all sections.
  Labels resolve at planning time, so declaration order is flexible.
- `package` offers methods in keyword order. It checks all comma-separated
  executable names on PATH by default. Pass `done_when=` with a zero-argument
  function to replace that check. For a macOS app, use
  `done_when=pp.checks.directory_exists("/Applications/Rectangle.app")`.
  For a regular file, use `done_when=pp.checks.file_exists("/etc/example.conf")`.
  Pass `...` for the first name, a string for one
  argument (including spaces), or a list of strings for the exact arguments
  to pass to the manager. A zero-argument callable runs directly without
  manager registration. Use `need=[task]` for prerequisites shared by all methods.
  Installers inherit standard input. Include unattended flags in manager
  commands where supported. `sudo` can still prompt for credentials.
- `ppyy.platform` provides `is_macos`, `is_linux`, `is_ubuntu` and `is_wsl`. Call them directly
  or pass them to `@setup`. Use `is_ubuntu(before="24.04")` to match known Ubuntu
  releases strictly older than 24.04.
- Call `pp.files.configure(root=ROOT, home=HOME)` before declaring file tasks.
  Sources resolve under `root` and destinations under `home`. Defaults are
  the working directory and the user's home directory. Configuration is
  shared across the module. Calling it again resets directory dependencies.
  Links and copies require missing directory tasks. Pass `need=[task]` to
  `pp.files.copy_file` or `pp.files.link` to declare what the config loads.
  Both return a prerequisite you can pass to another task. For example,

  ```python
  shared = pp.files.link("zsh/.zshrc_shared", ".zshrc_shared")
  pp.files.copy_file("zsh/.zshrc.sample", ".zshrc", need=[shared])
  ```

  Existing custom files satisfy readers without requiring replacement.
  For copies, extra prerequisites apply to the initial copy only.
  Optional `mode=0o600` sets permissions when copying, replacing or appending.
  Omit it to preserve existing permissions and use the process umask for new files.
  The picker shows ✓ when the destination matches a source file. Missing files
  offer copy actions. Different regular files offer conflict actions in the
  same row. A task that needs the returned prerequisite only requires a file
  to exist. A custom file or a valid symlink satisfies that prerequisite.
  A conflicting regular file can be backed up as `.bak` before
  linking. Existing files offer vimdiff, replace and append.
- `pp.files.bind_mount(src, dst, fstab="/etc/fstab")` offers directory creation
  and a **bind** action. A matching source, destination and bind option earn ✓.
  Existing symlinks are skipped. Conflicting entries and nonempty destinations
  block new entries. Activating the mount remains a separate step.
- On WSL, `pp.files.windows_link(src, dst)` offers a **show** action.
  It prints the PowerShell command. Use a trusted
  destination such as `r"$env:USERPROFILE\.wezterm.lua"`. The helper checks
  the existing link and leaves creation to the user.
- `pp.files.patch_if_exists(dst, marker="...", src="snippet", need=[task])`
  offers **patch** under the target filename. Supply a snippet from the source
  root with `src` or pass inline `text`. The patch goes after the marker unless
  `before=True`. Already applied patches show ✓. If the target is still missing
  after prerequisites run, the action skips it. A missing marker raises `ValueError`.

### Immediate file operations

Use `pp.files.ops` to work on explicit `Path` objects immediately. These helpers
use the supplied paths directly and do not register picker actions.

```python
pp.files.link("config", ".configrc", section="Config")  # Offer a link in the picker.
pp.files.ops.link_to(ROOT / "config", HOME / ".configrc")  # Create it now.
```

Choose one of these calls for a given link. The same namespace includes
`append_once`, `inject`, `parent_ready`, `replace_link`, and `replace_empty_dir`.
Existing imports from `pp.files` continue to work.

### Composable patches

Pass a single patcher or combine edits in order. Groups can nest.

```python
import re
from ppyy import patch as p

pp.files.patch_if_exists(
    ".zshrc",
    p.compose(
        p.replace_line(re.compile(r"^export EDITOR="), "export EDITOR=nvim"),
        p.insert_line_after("# plugins", "source ~/.plugins.zsh"),
    ),
)
```

Use `p.if_contains(marker, patcher)` or `p.if_not_contains(marker, patcher)`
to run an edit or group only when a marker is present or absent anywhere
in the current text. Conditions see the results of earlier edits.

```python
p.if_not_contains("source local.sh", p.insert_line_before("# end", "source local.sh"))
```

Each unconditional edit takes `(marker, text)`. Strings match literally. Compiled regexes
use `search`. Only the first match is edited. Text is always literal.

- `insert_line_before`, `insert_line_after` and `replace_line` search each
  line separately and edit whole lines.
- `insert_before`, `insert_after` and `replace_substr` search the full file
  and edit at the matched span.

Insertions skip adjacent copies. If a replacement marker is missing, an
existing replacement counts as done. Empty markers, zero-width matches and
empty replacements raise `ValueError`. The installer checks that rerunning
the complete patch leaves the result unchanged before writing once. Choose
a more specific marker if a repeat run would edit another occurrence.
Custom patchers must be pure functions from `str` to `str`.

### Named file choices

Pass `choices` instead of `src` to offer several sources for one destination.
The picker lists them in mapping order after **skip**. Choice names must
contain a non-whitespace character. The picker reserves `skip`.

```python
pp.files.link(
    section="Tmux",
    dst=".tmux_mouse.conf",
    choices={"new": "tmux/mouse_new.conf", "old": "tmux/mouse_old.conf"},
)
pp.files.copy_file(
    section="Tmux",
    dst=".tmux.conf",
    choices={"minimal": "tmux/minimal.conf", "full": "tmux/full.conf"},
)
```

A matching link or file shows ✓ and is read-only in the picker.
Existing symlinks are left alone. For an existing
regular file, `backup_<name>` keeps the original as `.bak` and refuses to
overwrite an existing backup.

## macOS preferences

Each `pp.macos.defaults` call creates one macOS-only **apply** row. Use a
subsection to toggle several domains together.

```python
@pp.setup_section("Trackpad")
def trackpad():
    pp.macos.defaults(
        "Tap to click",
        domain="NSGlobalDomain",
        current_host=True,
        settings={"com.apple.mouse.tapBehavior": 0},
    )
```

Values can be booleans, integers, strings or dictionaries of strings.
Dictionary writes merge keys with `-dict-add`. Extra keys do not prevent
completion. `current_host=True` scopes both reads and writes to this Mac.

## Declaring tasks

`@setup` registers a task. The resolver checks availability and completion.
Calling the function directly bypasses those checks. Leave ordinary helpers
and generators undecorated.

The first positional argument to `@setup` is the label. Inside a section,
`@setup()` uses the function name. Outside a section, `@setup()` declares
an unconditional task without a picker row.

By default, `setup` and `item` use the section and label as the saved key.
Set `key=` to replace the label in the saved key while keeping the section.
The `patch_if_exists` and `windows_link` helpers include the destination in
their default keys so same-named files can have independent choices.

- `need=[a, b]` requires both tasks in list order. A completed task already
  satisfies the requirement. An unavailable prerequisite blocks its parent.
- `need_first=[a, b]` requires one runnable alternative. Set `ask=True` to
  choose among eligible alternatives. Shared prerequisites run once.
- Inside a section, `@setup("Editor")` adds a selectable **skip / run** row for a single action.
  `@setup("Editor", action="install")` names the row and replaces **run**.
  Set `once=True` to reset the saved choice to **skip** after the action succeeds.
  Repeat the section and label with different action names to offer multiple choices.
  Use `need_first` on a separate row when a function must run after a chosen prerequisite.
- `done_when=check` marks the task complete when `check()` returns true.
  Use `enabled`, `disabled` and their group forms for availability.

```python
from ppyy import execute_interactively, setup


@setup("uv", section="Tools", action="install")
def install_uv():
    print("Install uv")


@setup("Editor", section="Tools", action="uv", need=[install_uv])
def via_uv():
    print("Install with uv")


@setup("Editor", section="Tools", action="pip")
def via_pip():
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
When actions share the same predicate, the planner checks it once per row.
Execution rechecks it as prerequisites run.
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
option. Select any unfinished prerequisites in their own sections.
Changing one row leaves other choices intact. If a required row is still
on **skip**, **Enter** highlights it and names the dependent task. Choose
an action or turn off the dependent task, then press **Enter** again.
You can save incomplete plans. No task runs until all requirements are met.
Numbered prompts ask again for missing prerequisites. A blank answer cancels.

```text
  Tools               off   [on]
    uv                 skip  [install]
    Python             off   [on]
>     IPython          skip  [uv]

Enter Run  s Save  q/Esc Quit  . Hide done  / Find  ↑↓ Move  ←→ Set
```

Press **.** to hide completed rows and empty sections. Press **.** again to
show them. Search follows the visible list. This toggle lasts for this session.
Left-click a row to highlight it without changing its choice. During search,
clicking a row jumps to it and closes search.
Use ↑/↓ to move one row or **Page Up**/**Page Down** to move one screen.
Use ←/→ to cycle choices. The tree updates immediately.
Press **s** to save current choices and keep editing, **Enter** to execute,
or press **q** or **Esc** to quit and keep changes. Redirected input
or output uses numbered prompts instead, where an empty answer cancels.

Press **/** to search item and section names as you type. Each word matches
letters in order, ignoring case. Words can appear in any order, so `hpf ext`
finds **hyperfine** under **Extra**. Matched letters appear in cyan or
underlined on terminals without color. Press ↓ for the next
match and ↑ for the previous one. Matches wrap around and stay centered
when space allows. **Tab** jumps to the highlighted row without running
anything. Press **Enter** or **Esc** to close search and keep the current highlight
and scroll position without running anything.

With `@setup(done_when=check)`, a true result from `check()` marks the task as
complete. During execution, ppyy checks again before running each prerequisite,
the selected installer, and the task itself. If an earlier step has completed
the task, ppyy skips its remaining work and continues with the plan.
If a selected action becomes unavailable, interactive execution pauses for
a new numbered choice. For example, a prerequisite may create a different
file before a planned copy. Select **skip** to keep it, or choose an
available conflict action. A blank answer cancels the remaining run.
Direct `execute()` raises `ValueError` instead of prompting.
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
Tasks and predicates take no arguments. Use closures to share local state.

For unattended use, call `ppyy.execute(task)`. This takes the first
eligible path even for `ask=True` and ignores saved interactive answers.

## Nested sections and exports

Nest `@setup_section("Python")` inside `@setup_section("Tools")` to create
`Tools/Python`. Each section accepts the same availability predicates as
`@setup`. The resolver evaluates parent conditions before child conditions.
**Section bodies run immediately, even for disabled sections.** Conditions
apply to registered tasks. A direct `pp.commands.run(...)` in the section body
would execute during registration. Put it inside a task instead.

The decorated name receives the return value of the section function. Return
a task or a namespace of tasks to share prerequisites with later sections.

```python
from types import SimpleNamespace
from ppyy import package, setup, setup_section  # Uses the apt manager defined above.
from ppyy.platform import is_ubuntu


@setup_section("Basic", enabled=is_ubuntu)
def basic():
    return SimpleNamespace(acl=package("setfacl", apt="acl"))


@setup_section("SSH")
def ssh():
    @setup("Default ACL", need=[basic.acl])
    def configure_acl():
        print("Set default ACL")
```

## Section toggles

For example, with **Python** and **Rust** under **Tools**, each section
has its own toggle.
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
after confirmation in the terminal. Make installers safe to rerun. Step completion
is not saved. Success clears the file. To discard pending answers,
run `from ppyy._decisions import decision_path` and
`if decision_path().exists(): decision_path().unlink()` inside the installer before planning.

To keep choices after success, pass an explicit file path. Missing parent
directories are created on save. Use `.yaml` or `.yml` for YAML. Other paths use
JSON. Each `item()` row stores the action name alone, for example
`Basic / fd: cargo`. Only current keys are recognized.
After a file conflict action such as append, replace, backup or vimdiff
succeeds, ppyy immediately saves **skip** for that row. If a later task
fails, restarting won't repeat the edit.
Numbered prompts ask for confirmation before
running a plan that reuses persistent choices.

```python
from pathlib import Path

execute_interactively(state_path=Path.home() / ".local/state/home-install/state.yaml")
```
