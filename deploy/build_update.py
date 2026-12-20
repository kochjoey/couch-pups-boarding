"""Build a Boarding update from committed application files, never from BOARD_DATA."""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desk import maintenance, releases  # noqa: E402


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def build():
    commit = git("rev-parse", "HEAD").strip().decode()
    tag = "v" + git("show", commit + ":VERSION").decode().strip()
    maintenance.version(tag)
    approved = set(git("show", commit + ":deploy/runtime-files").decode().splitlines())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for entry in git("ls-tree", "-r", "-z", commit).split(b"\0"):
            if not entry:
                continue
            meta, path = entry.decode().split("\t", 1)
            if not releases.allowed(path) or path.startswith("desk/test"):
                continue
            if path not in approved:
                raise ValueError(
                    f"Review {path} before adding it to deploy/runtime-files"
                )
            approved.remove(path)
            mode, kind, oid = meta.split()
            if kind != "blob" or mode not in {"100644", "100755"}:
                raise ValueError(f"Unexpected entry at {path}")
            info = zipfile.ZipInfo(path)
            info.external_attr = 0o100644 << 16
            out.writestr(
                info, git("cat-file", "blob", oid), compress_type=zipfile.ZIP_STORED
            )
    if approved:
        raise ValueError(f"Missing approved paths: {sorted(approved)}")
    return tag, buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--signature",
        type=Path,
        help="Sigstore bundle from the pinned GitHub Actions signer",
    )
    args = parser.parse_args()
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Commit or set aside changes before building.")
    tag, archive = build()
    digest = hashlib.sha256(archive).hexdigest()
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    statement = releases.message(tag, digest)
    (directory / "release.txt").write_bytes(statement)
    print(statement.decode().strip())
    if args.signature:
        signature = args.signature.read_text("utf-8")
        header = (
            json.dumps(
                {"version": tag, "sha256": digest, "signature": signature}
            ).encode()
            + b"\n"
        )
        bundle = header + archive
        releases.inspect_bundle(bundle, "v0.0.0")
        (directory / releases.BUNDLE).write_bytes(bundle)
        (directory / "update.json").write_bytes(header)
        print("Verified signed package and update feed.")


if __name__ == "__main__":
    main()
