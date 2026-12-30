"""Package a deterministic, self-contained source Skill from a pinned Git commit."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "skills/origo-source-builder/"
READER_FILES = (
    "SKILL.md",
    "references/reader-rules.md",
    "references/reader-orsp.md",
)
SKILL_FILES = (
    *READER_FILES,
    "scripts/prepare_reader.py",
    "agents/openai.yaml",
    "references/architecture.md",
    "references/contract-files.json",
    "scripts/create_source.py",
    "assets/library.py",
    "assets/server.py",
)


def build(*, ref="HEAD", worktree=False, reader=False):
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", ref + "^{commit}"], cwd=ROOT, text=True
    ).strip()

    def read(path):
        if worktree:
            return (ROOT / path).read_bytes().replace(b"\r\n", b"\n")
        return subprocess.check_output(
            ["git", "show", commit + ":" + path], cwd=ROOT
        ).replace(b"\r\n", b"\n")

    files = {
        name: read(PREFIX + name) for name in (READER_FILES if reader else SKILL_FILES)
    }
    if reader:
        # App imports accept only Markdown. Share routing and references with desktop.
        intro, marker, _ = files["SKILL.md"].partition(b"## Developer tools")
        if (
            not marker
            or len(intro) + sum(len(files[key]) for key in READER_FILES[1:]) > 12 * 1024
        ):
            raise ValueError("Invalid Skill boundary or reader tool budget")
        files["SKILL.md"] = intro.rstrip() + b"\n"
    else:
        paths = json.loads(files["references/contract-files.json"])
        for path in paths:
            if path.startswith("/") or ".." in Path(path).parts:
                raise ValueError("Invalid contract resource path")
            files["references/orsp/" + path] = read(path)
    version = json.loads(read("examples/origo-source.json"))["protocolVersion"]
    starter_version = re.search(
        rb'PROTOCOL_VERSION = "([0-9]+\.[0-9]+)"', read(PREFIX + "assets/server.py")
    )[1].decode()
    if starter_version != version:
        raise ValueError("Starter and canonical protocol versions differ")
    receipt = {
        "schemaVersion": 1,
        "name": "origo-source-builder",
        "brand": "Origo Source",
        "product": "Origo Reader",
        "target": "reader" if reader else "desktop",
        "chineseName": "元源",
        "protocol": "origo-source",
        "protocolVersion": version,
        "protocolStatus": "candidate",
        "sourceRepository": "https://github.com/miloquinn/origo-source-protocol",
        "sourceCommit": commit,
        "developmentSnapshot": worktree,
        "files": {
            path: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            for path, data in sorted(files.items())
        },
    }
    if not reader:
        files["references/bundle-manifest.json"] = (
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
        ).encode()
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for path, data in sorted(files.items()):
            info = ZipInfo(
                "origo-source-builder/" + path, date_time=(1980, 1, 1, 0, 0, 0)
            )
            info.create_system = 3
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    data = stream.getvalue()
    return data, {
        **receipt,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument(
        "--worktree", action="store_true", help="Local validation only; not publishable"
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "dist/origo-source-builder.zip"
    )
    args = parser.parse_args()
    write_packages(args.output, args.ref, args.worktree)


def write_packages(output, ref, worktree):
    data, receipt = build(ref=ref, worktree=worktree)
    output.parent.mkdir(parents=True, exist_ok=True)
    mobile = output.with_name(output.stem + "-reader.zip")
    reader_data, reader_receipt = build(
        ref=receipt["sourceCommit"], worktree=worktree, reader=True
    )
    mobile.write_bytes(reader_data)
    mobile.with_suffix(".json").write_text(
        json.dumps(reader_receipt, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output.write_bytes(data)
    output.with_suffix(".json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Built {len(data)} bytes; SHA-256 {receipt['sha256']}; source {receipt['sourceCommit']}"
    )


if __name__ == "__main__":
    main()
