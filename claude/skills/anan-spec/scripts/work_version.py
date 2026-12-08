"""Print a read-only Git worktree fingerprint for comparing review evidence."""

import argparse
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


def sample(directory, excludes=()):
    root = Path(os.fsdecode(git(directory, "rev-parse", "--show-toplevel").rstrip(b"\r\n")))
    head = git(root, "rev-parse", "--verify", "HEAD").strip()
    digest = hashlib.sha256()

    def field(value):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    # Excluded paths (e.g. the shared issue folder) stay out of the fingerprint,
    # so appending handoff notes does not change the sampled code version.
    pathspec = ["--", *([".", *(f":(exclude){path}" for path in excludes)] if excludes else [])]
    field(head)
    diff = ["diff", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none"]
    field(git(root, *diff, "--cached", "HEAD", *pathspec))
    field(git(root, *diff, *pathspec))
    names = git(root, "ls-files", "--others", "--exclude-standard", "-z", *pathspec)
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
    result = {"head": head.decode("ascii"), "worktree_sha256": digest.hexdigest()}
    if excludes:
        result["excluded"] = list(excludes)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", default=".")
    parser.add_argument("--exclude", action="append", default=[], metavar="PATH",
                        help="repo-relative path to leave out of the fingerprint; repeatable")
    args = parser.parse_args()
    try:
        print(json.dumps(sample(args.directory, args.exclude)))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Version unavailable: {error}")
