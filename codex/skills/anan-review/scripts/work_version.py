"""Print a read-only Git worktree fingerprint for comparing review evidence."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def git(root, *args):
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", root, *args],
        check=True, stdout=subprocess.PIPE,
    ).stdout


def sample(directory):
    root = Path(os.fsdecode(git(directory, "rev-parse", "--show-toplevel").rstrip(b"\r\n")))
    head = git(root, "rev-parse", "--verify", "HEAD").strip()
    digest = hashlib.sha256()

    def field(value):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    field(head)
    diff = ["diff", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none"]
    field(git(root, *diff, "--cached", "HEAD", "--"))
    field(git(root, *diff, "--"))
    names = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    for name in sorted(names.split(b"\0")):
        if not name:
            continue
        path = root / os.fsdecode(name)
        field(name)
        if path.is_symlink():
            field(b"link")
            field(os.fsencode(os.readlink(path)))
        elif path.is_file():
            field(b"file")
            content = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(block)
            field(content.digest())
        else:
            raise ValueError(f"Cannot fingerprint {path}")
    return {"head": head.decode("ascii"), "worktree_sha256": digest.hexdigest()}


if __name__ == "__main__":
    try:
        print(json.dumps(sample(sys.argv[1] if len(sys.argv) > 1 else ".")))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Version unavailable: {error}")
