"""Download a file and check its SHA-256 (the check image build: the vcsim toolchain and sources).

Usage: python3 fetch_checked.py <https url> <sha256> <output file>

The file is written only when its SHA-256 is the one given; else the build stops. Standard library only.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

MAX_BYTES = 512 * 1024**2


def main(url: str, sha256: str, out: str) -> int:
    if not url.startswith("https://"):
        print(f"not an https address: {url}", file=sys.stderr)
        return 2
    digest = hashlib.sha256()
    data = bytearray()
    with urllib.request.urlopen(url, timeout=300) as reply:  # noqa: S310 (https only, checked above)
        while chunk := reply.read(1024**2):
            digest.update(chunk)
            data += chunk
            if len(data) > MAX_BYTES:
                print(f"{url} is larger than {MAX_BYTES} bytes", file=sys.stderr)
                return 1
    if digest.hexdigest() != sha256.lower():
        print(f"{url}: SHA-256 {digest.hexdigest()}, expected {sha256}", file=sys.stderr)
        return 1
    Path(out).write_bytes(bytes(data))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
