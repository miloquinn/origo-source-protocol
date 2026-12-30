"""Offline conversion for Origo Reader. Never fetch URLs or execute input rules."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

MAX_BYTES = 2 * 1024 * 1024
GROUPS = ("ruleSearch", "ruleExplore", "ruleBookInfo", "ruleToc", "ruleContent")


def text(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or empty {key}")
    return value


def http_url(obj, key):
    value = text(obj, key)
    url = urlsplit(value)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or any(c.isspace() for c in value)
    ):
        raise ValueError(f"Expected an absolute HTTP(S) {key} without credentials")
    if url.port == 0:
        raise ValueError("Invalid port")
    return url


def require_sanitized(value):
    # Defense in depth for local exports. This is not a general-purpose secret scanner.
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("sourceUrls", "bookSourceList", "sources") or (
                child
                and re.fullmatch(
                    r"header|headers|cookie|authorization|password|token|api[-_]?key|"
                    r"access[-_]?token|loginInfo|loginUrl|loginUi|loginCheckJs|jsLib|html",
                    key,
                    re.IGNORECASE,
                )
            ):
                raise ValueError(
                    "Remove subscription lists, login state and scripts first"
                )
            require_sanitized(child)
    elif isinstance(value, list):
        for child in value:
            require_sanitized(child)
    elif isinstance(value, str) and re.search(
        r"@js:|<js>|javascript:|https?://[^/\s]+@|[?&](?:api[_-]?key|token|access_token|password)="
        r'|(?:authorization|cookie)["\s]*:',
        value,
        re.IGNORECASE,
    ):
        raise ValueError("Use a sanitized, declarative source")


def prepare_rules(item):
    if not isinstance(item, dict) or "protocol" in item:
        raise ValueError("Expected a traditional rule object")
    text(item, "bookSourceName")
    http_url(item, "bookSourceUrl")
    if item.get("bookSourceType", 0) not in (0, "0"):
        raise ValueError("Only traditional text rules are supported")
    result = {k: v for k, v in item.items() if not k.startswith("_openReading")}
    for key in GROUPS:
        if key not in result:
            continue
        group = result[key]
        if isinstance(group, str):
            group = json.loads(group)
        if not isinstance(group, dict):
            raise TypeError(f"Expected a rule object for {key}")
        result[key] = group
    require_sanitized(result)
    search = result.get("ruleSearch", {})
    explore = result.get("ruleExplore", {})
    if not str(explore.get("bookList", "")).strip():
        explore = {**search, **{k: v for k, v in explore.items() if str(v).strip()}}
    entries = []
    if result.get("searchUrl"):
        text(result, "searchUrl")
        entries.append(search)
    if result.get("exploreUrl") and result.get("enabledExplore") is not False:
        text(result, "exploreUrl")
        entries.append(explore)
    if not entries:
        raise ValueError("Expected searchUrl or enabled exploreUrl")
    for rules in entries:
        for field in ("bookList", "name"):
            text(rules, field)
    for field in ("chapterList", "chapterName", "chapterUrl"):
        text(result.get("ruleToc", {}), field)
    text(result.get("ruleContent", {}), "content")
    return result


def prepare(data):
    if isinstance(data, list):
        if not data:
            raise ValueError("Empty source list")
        return [prepare_rules(item) for item in data]
    if not isinstance(data, dict) or "protocol" not in data:
        return prepare_rules(data)
    if (
        data["protocol"] not in ("origo-source", "open-reading-source")
        or "bookSourceUrl" in data
    ):
        raise ValueError("Unknown or ambiguous source protocol")
    require_sanitized(data)
    from create_source import contract_root
    from jsonschema import Draft202012Validator, FormatChecker

    schema = json.loads(
        (contract_root() / "schemas/discovery.schema.json").read_bytes()
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    if not validator.is_valid(data):
        raise ValueError("Invalid ORSP discovery document")
    text(data, "name")
    for key in ("apiBaseUrl", "iconUrl", "websiteUrl", "contactUrl"):
        if key in data:
            http_url(data, key)
    return {**data, "protocol": "open-reading-source"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        with args.input.open("rb") as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Input exceeds 2 MiB")
        result = prepare(json.loads(raw.decode("utf-8-sig")))
        payload = (
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode()
        with args.output.open("xb") as output:
            output.write(payload)
    except FileExistsError:
        parser.error("Output already exists. Choose a new path.")
    except ImportError:
        parser.error("Install jsonschema for discovery conversion")
    except (ValueError, TypeError, OSError, RecursionError) as exc:
        parser.error(
            f"Cannot prepare input ({type(exc).__name__}). Check the format and paths."
        )
    print("Import file created. Test the actual source in Origo Reader.")


if __name__ == "__main__":
    main()
