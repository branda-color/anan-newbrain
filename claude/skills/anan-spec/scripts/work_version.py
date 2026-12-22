"""Print a read-only Git worktree fingerprint for comparing review evidence."""

import argparse
import hashlib
import json
import os
import stat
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
    tracked = git(root, "ls-files", "--stage", "-z", *pathspec)
    entries = {}
    for record in tracked.split(b"\0"):
        if record:
            metadata, name = record.split(b"\t", 1)
            mode, _, stage = metadata.split()
            if stage != b"0":
                raise ValueError(f"Unmerged path: {os.fsdecode(name)}")
            entries[name] = mode
    others = git(root, "ls-files", "--others", "--exclude-standard", "-z", *pathspec)
    for name in others.split(b"\0"):
        if name:
            entries.setdefault(name, None)

    for name, index_mode in sorted(entries.items()):
        relative = Path(os.fsdecode(name))
        path = root / relative
        # Git can still list indexed descendants of a replaced directory.
        if any((root / parent).is_symlink() for parent in relative.parents if parent.parts):
            continue
        try:
            mode = path.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISDIR(mode):
            if index_mode != b"160000":
                if index_mode is None:
                    raise ValueError(f"Cannot fingerprint embedded repository {path}")
                continue
            if not (path / ".git").exists():
                raise ValueError(f"Submodule unavailable: {path}")
            field(name)
            field(b"submodule")
            field(git(path, "rev-parse", "--verify", "HEAD").strip())
        elif stat.S_ISLNK(mode):
            field(name)
            field(b"link")
            field(os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(mode):
            field(name)
            field(b"executable" if mode & stat.S_IXUSR else b"file")
            content = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(block)
            field(content.digest())
        else:
            raise ValueError(f"Cannot fingerprint {path}")
    result = {"head": head.decode("ascii"), "content_sha256": digest.hexdigest()}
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
