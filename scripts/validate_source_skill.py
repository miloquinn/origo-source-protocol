"""Exercise the downloadable Skill: scaffold, real HTTP, updates and provenance."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from build_source_skill import ROOT, build
from probe_source import Transport, probe
from reading_contracts import Contracts


def main():
    data, receipt = build(worktree=True)
    assert data == build(worktree=True)[0], "Bundle must be deterministic"
    contracts = Contracts()
    checks = 0

    def check(value, label):
        nonlocal checks
        checks += 1
        if not value:
            raise AssertionError(label)

    temporary_root = ROOT / "build"
    temporary_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="source-skill-", dir=temporary_root
    ) as directory:
        root = Path(directory)
        with ZipFile(io.BytesIO(data)) as archive:
            for member in archive.infolist():
                assert (root / member.filename).resolve().is_relative_to(root.resolve())
            archive.extractall(root)
        skill = root / "origo-source-builder"
        manifest = json.loads(
            (skill / "references/bundle-manifest.json").read_text(encoding="utf-8")
        )
        for filename, expected in manifest["files"].items():
            check(
                hashlib.sha256((skill / filename).read_bytes()).hexdigest()
                == expected["sha256"],
                "Bundled resource integrity",
            )
        check(
            manifest["protocolVersion"] == receipt["protocolVersion"],
            "Bundle version provenance",
        )
        reader, reader_meta = build(worktree=True, reader=True)
        check(reader == build(worktree=True, reader=True)[0], "Deterministic app ZIP")
        check(reader_meta["sourceCommit"] == receipt["sourceCommit"], "Single source")
        with ZipFile(io.BytesIO(reader)) as mobile:
            names = mobile.namelist()
            check(names[0] == "origo-source-builder/SKILL.md", "App entry first")
            check(
                len(names) == 3 and all(n.endswith(".md") for n in names),
                "Markdown only",
            )
            check(
                sum(len(mobile.read(n)) for n in names) < 12 * 1024,
                "Shared tool budget",
            )
            check(
                (root / names[0]).read_bytes().startswith(mobile.read(names[0])),
                "Shared routing",
            )
            for name in names[1:]:
                check(
                    mobile.read(name) == (root / name).read_bytes(), "Shared reference"
                )
                check(
                    Path(name).name.encode() in mobile.read(names[0]),
                    "Reference linked",
                )
        rules = (skill / "references/reader-rules.md").read_text(encoding="utf-8")
        example = json.loads(re.search(r"```json\n(.*?)\n```", rules, re.DOTALL)[1])
        converter = [sys.executable, str(skill / "scripts/prepare_reader.py")]

        def convert(value, *, valid=True):
            src, dest = root / "in.json", root / "out.json"
            src.write_text(json.dumps(value), encoding="utf-8")
            command = [*converter, str(src), "--output", str(dest)]
            result = subprocess.run(command, capture_output=True, check=False)
            if not valid:
                check(
                    result.returncode != 0 and not dest.exists(),
                    "Reject malformed input",
                )
                return
            check(result.returncode == 0, "Convert offline")
            saved = dest.read_bytes()
            check(
                subprocess.run(command, capture_output=True, check=False).returncode
                != 0
                and dest.read_bytes() == saved,
                "Never overwrite output",
            )
            dest.unlink()
            return json.loads(saved)

        encoded = {**example, "ruleSearch": json.dumps(example["ruleSearch"])}
        check(
            convert(encoded) == example and convert([encoded]) == [example],
            "Rules round trip",
        )
        convert([{**example, "ruleToc": {}}], valid=False)
        convert(
            {**example, "bookSourceUrl": "https://user:pass@example.org"}, valid=False
        )
        convert({"protocol": "origo-source", "id": "source"}, valid=False)
        stale = {**example, "_openReadingReadingChainVerifiedAt": 123}
        check(convert(stale) == example, "Clear previous verification")
        browse = {
            **example,
            "exploreUrl": "Featured::/browse",
            "ruleSearch": {"bookList": ".item", "name": "a@text"},
        }
        del browse["searchUrl"]
        check(convert(browse) == browse, "Discovery fallback without explicit book URL")
        convert({**browse, "enabledExplore": False}, valid=False)
        for extra in (
            {"sourceUrls": ["https://example.org"]},
            {"header": "Cookie: hidden"},
            {"bookSourceType": 2},
            {"jsLib": "example"},
            {"searchUrl": "/?token=x"},
        ):
            convert({**example, **extra}, valid=False)
        project = root / "my-source"
        command = [
            sys.executable,
            str(skill / "scripts/create_source.py"),
            str(project),
            "--id",
            "org.example.skill-test",
            "--name",
            "原创试验书源",
        ]
        subprocess.run(command, check=True, capture_output=True)
        before = (project / "library.json").read_bytes()
        existing = subprocess.run(command, capture_output=True, check=False)
        check(
            existing.returncode != 0
            and (project / "library.json").read_bytes() == before,
            "Existing projects are never overwritten",
        )
        sys.path.insert(0, str(project))
        spec = importlib.util.spec_from_file_location(
            "skill_starter_server", project / "server.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        server = module.create_server(project / "library.json", port=0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def get(path, status=200, headers=None):
            try:
                response = urlopen(
                    Request(base + path, headers=headers or {}), timeout=5
                )
            except HTTPError as error:
                response = error
            with response:
                check(response.status == status, "Expected HTTP status")
                raw = response.read()
                return json.loads(raw) if raw else None, response.headers

        def get_bytes(path, status=200):
            try:
                response = urlopen(Request(base + path), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                check(response.status == status, "Expected image HTTP status")
                return response.read(), response.headers

        def replace(value):
            incoming = project / "library.incoming"
            incoming.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            incoming.replace(project / "library.json")

        try:
            discovery, _ = get("/.well-known/origo-source.json")
            contracts.validator("discovery").validate(discovery)
            check(
                discovery["protocol"] == "origo-source",
                "Canonical Origo Source identity",
            )
            legacy, legacy_headers = get("/.well-known/open-reading-source.json")
            check(
                convert(discovery) == legacy,
                "Convert real discovery for installed readers",
            )
            check(convert(legacy) == legacy, "Keep existing discovery intact")
            convert({**discovery, "capabilities": ["search"]}, valid=False)
            contracts.validator("discovery").validate(legacy)
            convert({**discovery, "languages": "en"}, valid=False)
            convert({**discovery, "description": {}}, valid=False)
            check(
                legacy["protocol"] == "open-reading-source",
                "Legacy readers receive legacy identifier",
            )
            check(
                {**legacy, "protocol": "origo-source"} == discovery,
                "Both discovery entries describe the same source",
            )
            check(
                legacy_headers["X-Origo-Source-Protocol"]
                == legacy_headers["X-Open-Reading-Protocol"],
                "Equivalent migration headers",
            )
            report = probe(
                base + "/.well-known/origo-source.json",
                transport=Transport(allow_loopback=True),
            )
            check(
                not report["issues"]
                and all(not item["issues"] for item in report["checks"]),
                "Generated source passes actual HTTP probe",
            )
            book = "/api/v1/books/original-book"
            listing, _ = get("/api/v1/search?q=Give")
            entry = listing["items"][0]
            artwork = entry["cover"]
            check(
                artwork["url"] == base + "/assets/covers/sample-cover.png"
                and entry["coverUrl"] == artwork["url"],
                "Search advertises an absolute compatible cover",
            )
            check(
                artwork["type"] == "image/png"
                and artwork["width"] == artwork["height"] == 96,
                "Cover declares its media type and dimensions",
            )
            raw, headers = get_bytes("/assets/covers/sample-cover.png")
            check(
                raw[:8] == b"\x89PNG\r\n\x1a\n"
                and len(raw) > 64
                and headers["Content-Type"] == "image/png"
                and headers.get("Set-Cookie") is None,
                "Cover bytes are anonymously served as the declared image",
            )
            detail, _ = get(book)
            check(
                detail["cover"] == artwork,
                "Search and detail agree on the cover",
            )
            library = json.loads(before)
            library["books"][0]["cover"]["width"] = 95
            replace(library)
            get("/api/v1/search?q=Give", 503)
            library["books"][0]["cover"]["width"] = 96
            replace(library)
            first, etags = get(book + "/updates")
            contracts.validator("updates", "UpdateState").validate(first)
            get(book + "/updates", 304, {"If-None-Match": etags["ETag"]})
            library = json.loads(before)
            library["books"][0]["chapters"][0]["content"] = (
                "修订后的原创文字，章节数量保持不变。"
            )
            replace(library)
            changed, _ = get(book + "/updates")
            check(
                changed["chapterCount"] == first["chapterCount"]
                and changed["catalogVersion"] != first["catalogVersion"],
                "Same-count body edit invalidates snapshot",
            )
            get(
                book + "/chapters?catalogVersion=" + first["catalogVersion"],
                409,
                {"If-None-Match": "*"},
            )
            content, _ = get(book + "/chapters/first-page")
            check(
                content["contentVersion"]
                == hashlib.sha256(content["content"].encode()).hexdigest(),
                "Exact Unicode UTF-8 text version",
            )
            library["books"][0]["chapters"].append(
                {
                    "id": "third-page",
                    "title": "Third",
                    "content": "An original third chapter.",
                }
            )
            replace(library)
            added, _ = get(book + "/updates")
            check(
                added["chapterCount"] == 3
                and added["latestChapter"]["id"] == "third-page",
                "Appended chapter appears",
            )
            page, _ = get(
                book
                + "/chapters?page=2&pageSize=1&catalogVersion="
                + added["catalogVersion"]
            )
            contracts.validator("updates", "Catalog").validate(page)
            check(
                page["items"][0]["id"] == "second-page", "Pinned pagination is ordered"
            )
            library["books"][0]["chapters"].pop(0)
            replace(library)
            deleted, _ = get(book + "/updates")
            check(
                deleted["chapterCount"] == 2
                and deleted["catalogVersion"] != added["catalogVersion"],
                "Deletion invalidates catalog",
            )
            get(book + "/chapters?pageSize=201", 400)
            get(book + "/chapters/absent", 404)
            check(
                module.public_origin("https://books.example.org/")
                == "https://books.example.org",
                "Configured public origin",
            )
            for invalid_origin in (
                "https://secret@books.example.org",
                "file:///private",
                "https://books.example.org/private",
                "https://books.example.org?token=secret",
            ):
                try:
                    module.public_origin(invalid_origin)
                except ValueError:
                    check(True, "Unsafe public origin rejected")
                else:
                    raise AssertionError("Invalid public origin accepted")
            openssl = (
                shutil.which("openssl") or "C:/Program Files/Git/usr/bin/openssl.exe"
            )
            cert, key = project / "test-cert.pem", project / "test-key.pem"
            subprocess.run(
                [
                    openssl,
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-keyout",
                    str(key),
                    "-out",
                    str(cert),
                    "-days",
                    "1",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1,DNS:localhost",
                ],
                check=True,
                capture_output=True,
            )
            secure = module.create_server(
                project / "library.json", port=0, tls_cert=cert, tls_key=key
            )
            secure_thread = Thread(target=secure.serve_forever, daemon=True)
            secure_thread.start()
            secure_base = f"https://127.0.0.1:{secure.server_port}"
            try:
                trusted = ssl.create_default_context(cafile=str(cert))
                with urlopen(
                    secure_base + "/.well-known/origo-source.json",
                    context=trusted,
                    timeout=5,
                ) as response:
                    secured = json.load(response)
                    check(
                        secured["apiBaseUrl"] == secure_base + "/api/",
                        "Direct TLS advertises HTTPS",
                    )
                    contracts.validator("discovery").validate(secured)
                with urlopen(
                    secure_base + book + "/chapters/second-page",
                    context=trusted,
                    timeout=5,
                ) as response:
                    check(
                        response.status == 200,
                        "Chapter content works over verified HTTPS",
                    )
                try:
                    urlopen(secure_base + "/.well-known/origo-source.json", timeout=5)
                except OSError:
                    check(True, "Untrusted certificate is rejected")
                else:
                    raise AssertionError("Untrusted certificate accepted")
                wrong_host = ssl.create_default_context(cafile=str(cert))
                try:
                    with wrong_host.wrap_socket(
                        socket.create_connection(
                            ("127.0.0.1", secure.server_port), timeout=5
                        ),
                        server_hostname="wrong.example.org",
                    ):
                        pass
                except ssl.SSLCertVerificationError:
                    check(True, "Incorrect TLS hostname is rejected")
                else:
                    raise AssertionError("Incorrect hostname accepted")
            finally:
                secure.shutdown()
                secure.server_close()
                secure_thread.join(timeout=2)
            try:
                module.create_server(project / "library.json", port=0, tls_cert=cert)
            except ValueError:
                check(True, "Partial TLS configuration is rejected")
            else:
                raise AssertionError("Partial TLS configuration accepted")
            library["id"] = "changed-source-id"
            replace(library)
            get("/.well-known/origo-source.json", 503)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            sys.path.pop(0)
    print(
        f"Source builder Skill validation passed: {checks} checks; scaffold and actual HTTP verified"
    )


if __name__ == "__main__":
    main()
