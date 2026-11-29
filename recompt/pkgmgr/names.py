import re

_NAME = r"[A-Za-z0-9][A-Za-z0-9+._:-]*"
_VERSION = r"[A-Za-z0-9][A-Za-z0-9+._:~-]*"
SAFE_NAME = re.compile(rf"{_NAME}", re.ASCII)
SAFE_VERSIONED_NAME = re.compile(rf"{_NAME}(?:>?={_VERSION})?", re.ASCII)


def is_safe_name(name: str, *, versioned: bool = False) -> bool:
    pattern = SAFE_VERSIONED_NAME if versioned else SAFE_NAME
    return pattern.fullmatch(name) is not None


def version_operator(name: str) -> str | None:
    match = re.search(r">?=", name)
    return match.group(0) if match else None


def split_safe(names: list[str], *, versioned: bool = False) -> tuple[list[str], list[str]]:
    safe = [n for n in names if is_safe_name(n, versioned=versioned)]
    refused = [n for n in names if not is_safe_name(n, versioned=versioned)]
    return safe, refused


def refused_message(refused: list[str]) -> str:
    return "refused unsafe package name(s): " + ", ".join(refused)
