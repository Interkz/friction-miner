"""Conservative, recursive masking at the report boundary, before any rendering."""

import getpass
import os
import re
from pathlib import Path


def redact_text(text: str, usernames: tuple[str, ...] = ()) -> str:
    # Entire query URLs are removed: even their path can contain a credential.
    text = re.sub(r"https?://[^\s<>\"']+", lambda m: "[URL_WITH_QUERY]" if "?" in m[0] else m[0], text, flags=re.I)
    text = re.sub(r"https?://[^\s/@]+:[^\s/@]+@[^\s<>\"']+", "[URL_WITH_CREDENTIALS]", text, flags=re.I)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[EMAIL]", text, flags=re.I)
    # Windows, WSL, POSIX and Claude's encoded project-directory home paths.
    text = re.sub(r"(?i)(?:[a-z]:[\\/]+Users[\\/]+|/(?:home|Users)/|/mnt/[a-z]/Users/)[^\s\\/<>\"']+", "[HOME]", text)
    text = re.sub(r"(?i)\b[a-z]--Users-[A-Za-z0-9_]+", "[HOME]", text)
    text = re.sub(r"(?i)\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{12,})\b", "[TOKEN]", text)
    text = re.sub(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b", "[TOKEN]", text)
    text = re.sub(r"(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|password|secret)\b[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+", r"\1[TOKEN]", text)
    text = re.sub(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[TOKEN]", text)
    text = re.sub(r"(?i)(\b(?:username|user_name|login)\b[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+", r"\1[USER]", text)
    text = re.sub(r"-----BEGIN (?:[A-Z ]+)?PRIVATE KEY-----.*?-----END (?:[A-Z ]+)?PRIVATE KEY-----", "[PRIVATE_KEY]", text, flags=re.S)
    # Unlabelled long credential-like strings; preserve episode ids and UUIDs.
    text = re.sub(r"\b(?=[A-Za-z0-9_+/=-]{40,}\b)(?=[A-Za-z0-9_+/=-]*[A-Za-z])(?=[A-Za-z0-9_+/=-]*\d)[A-Za-z0-9_+/=-]{40,}\b", "[TOKEN]", text)
    for username in sorted(set(usernames), key=len, reverse=True):
        if len(username) > 1:
            text = re.sub(r"(?<!\w)" + re.escape(username) + r"(?!\w)", "[USER]", text, flags=re.I)
    return text


def redact(data, usernames: tuple[str, ...] = ()):
    """Return a new object, retaining shape and leaving cached verdicts untouched."""
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                yield str(key)
                yield from strings(item)
    # A copied/exported home can belong to someone other than the current login.
    discovered = set()
    for value in strings(data):
        discovered.update(re.findall(r"(?i)(?:[a-z]:[\\/]+Users[\\/]+|/(?:home|Users)/|/mnt/[a-z]/Users/)([^\s\\/<>\"']+)", value))
    names = tuple(set(usernames + (getpass.getuser(), Path.home().name, os.environ.get("USERNAME", ""))) | discovered)
    def walk(value):
        if isinstance(value, str):
            return redact_text(value, names)
        if isinstance(value, list):
            return [walk(x) for x in value]
        if isinstance(value, dict):
            return {redact_text(str(k), names): walk(v) for k, v in value.items()}
        return value
    return walk(data)
