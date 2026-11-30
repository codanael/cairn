"""Give the running uid a passwd entry (PostgreSQL's initdb needs one), then exec the command."""

import os
import pwd
import sys


def main() -> None:
    uid = os.getuid()
    try:
        pwd.getpwuid(uid)
    except KeyError:
        with open("/etc/passwd", "a", encoding="utf-8") as f:
            f.write(f"check:x:{uid}:{os.getgid()}::/tmp:/bin/sh\n")
    if len(sys.argv) > 1:
        os.execvp(sys.argv[1], sys.argv[1:])  # noqa: S606


if __name__ == "__main__":
    main()
