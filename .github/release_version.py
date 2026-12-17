"""Set the package version from the pushed tag, even with multiple tags on HEAD."""

import re
import sys

number = r"(?:0|[1-9][0-9]*)"
match = re.fullmatch(
    rf"v({number}\.{number}\.{number})(?:-?((?:a|b|rc){number}))?", sys.argv[1]
)
if not match:
    sys.exit("Expected vX.Y.Z with optional aN, bN or rcN suffix (e.g. v1.2.3-rc1)")

base, suffix = match.groups(default="")
print(f"SETUPTOOLS_SCM_PRETEND_VERSION_FOR_PPYY={base}{suffix}")
