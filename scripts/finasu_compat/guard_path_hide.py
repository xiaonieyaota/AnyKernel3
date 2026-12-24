"""Use FinaSU's unsupported-feature fallback when kernel prerequisites are absent."""

import os
import re
from pathlib import Path


SOURCE = Path("KernelSU/kernel/feature/path_hide.c")
SUSFS = Path("common/fs/susfs.c")
GUARD = "#if defined(__aarch64__)\n"


def main() -> None:
    if not SOURCE.is_file():  # FinaSU before v2.2.0
        return
    text = SOURCE.read_text(encoding="utf-8")
    if GUARD not in text:
        return

    checks = []
    # Check the actual headers at compile time. Android backports vary within 5.10.
    if "how->resolve & RESOLVE_CACHED" in text and "lookup |= LOOKUP_CACHED;" in text:
        checks.extend(("defined(RESOLVE_CACHED)", "defined(LOOKUP_CACHED)"))

    # Only the SUSFS integration needs this optional external symbol.
    if os.environ.get("ENABLE_SUSFS") == "true" and "return susfs_is_fuse_dirent_sus_path(" in text:
        susfs = SUSFS.read_text(encoding="utf-8")
        if not re.search(r"^bool\s+susfs_is_fuse_dirent_sus_path\s*\([^;{}]*\)\s*\{", susfs, re.M):
            checks.append("!defined(CONFIG_KSU_SUSFS_SUS_PATH)")
            print("::warning::SUSFS lacks susfs_is_fuse_dirent_sus_path. "
                  "FinaSU's standalone Path Hide will report unsupported with SUS_PATH enabled.")

    if not checks:
        return
    if text.count(GUARD) != 1 or "cmd->supported = 0;" not in text.partition(GUARD)[2]:
        raise SystemExit("::error::Unexpected FinaSU path_hide.c fallback layout")

    # Keep the original status API, init and exit functions from the #else branch.
    guard = GUARD.rstrip() + " && " + " && ".join(checks) + "\n"
    SOURCE.write_text(text.replace(GUARD, guard, 1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
