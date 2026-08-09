"""User config: API keys, Kindle address, SMTP credentials.

Lives at ``~/.config/bookconv/config.toml`` (override with ``$BOOKCONV_CONFIG``).
Nothing here is ever written into the repo. Environment variables win over the
file, so you can keep keys in a shell profile or a secret manager if you prefer.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path.home() / ".config" / "bookconv" / "config.toml"

TEMPLATE = """\
# bookconv configuration
# Nothing here is required. The default OCR path (Tesseract) is free, offline
# and needs no keys at all. Fill in only what you want.

[ocr]
# Preferred backend: "auto" | "tesseract" | "mistral" | "claude" | "gemini"
# "auto" uses a cloud backend if the matching key below is set, else Tesseract.
backend = "auto"
# Tesseract language packs, e.g. "eng", "eng+fra", "deu", "chi_sim".
language = "eng"
# Rasterizing resolution for scanned pages. 300 is standard; 400 helps small type.
dpi = 300

[keys]
# Optional. Only used to improve OCR on poor scans.
# mistral = "..."      # or set MISTRAL_API_KEY
# anthropic = "..."    # or set ANTHROPIC_API_KEY
# gemini = "..."       # or set GOOGLE_API_KEY

[kindle]
# Your Send-to-Kindle address, e.g. "yourname@kindle.com".
# address = ""
# The sender must be on your Amazon "Approved Personal Document E-mail List".
# from_address = ""
# smtp_host = "smtp.gmail.com"
# smtp_port = 587
# smtp_user = ""
# smtp_password = ""   # a Gmail *app password*, not your account password
"""


@dataclass
class Config:
    ocr_backend: str = "auto"
    ocr_language: str = "eng"
    ocr_dpi: int = 300
    keys: dict[str, str] = field(default_factory=dict)
    kindle_address: str = ""
    from_address: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    path: Path | None = None

    def key(self, name: str) -> str:
        """API key for ``name``, environment first, then the config file."""
        env_names = {
            "mistral": "MISTRAL_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "claude": "ANTHROPIC_API_KEY",
            "gemini": "GOOGLE_API_KEY",
        }
        env = env_names.get(name)
        if env and os.environ.get(env):
            return os.environ[env].strip()
        lookup = "anthropic" if name == "claude" else name
        return str(self.keys.get(lookup, "")).strip()

    def can_send_to_kindle(self) -> tuple[bool, str]:
        if not self.kindle_address:
            return False, "no Kindle address configured (run: bookconv config --init)"
        if not self.smtp_user or not self.smtp_password:
            return False, "no SMTP credentials configured (run: bookconv config --init)"
        return True, ""


def config_path() -> Path:
    override = os.environ.get("BOOKCONV_CONFIG")
    return Path(override) if override else DEFAULT_PATH


def load(path: Path | None = None) -> Config:
    path = path or config_path()
    if not path.exists():
        return Config(path=path)

    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    ocr = raw.get("ocr", {})
    kindle = raw.get("kindle", {})
    return Config(
        ocr_backend=str(ocr.get("backend", "auto")),
        ocr_language=str(ocr.get("language", "eng")),
        ocr_dpi=int(ocr.get("dpi", 300)),
        keys={k: str(v) for k, v in raw.get("keys", {}).items()},
        kindle_address=str(kindle.get("address", "")),
        from_address=str(kindle.get("from_address", "")),
        smtp_host=str(kindle.get("smtp_host", "smtp.gmail.com")),
        smtp_port=int(kindle.get("smtp_port", 587)),
        smtp_user=str(kindle.get("smtp_user", "")),
        smtp_password=str(kindle.get("smtp_password", "")),
        path=path,
    )


def write_template(path: Path | None = None) -> Path:
    """Create the config file if absent. Returns the path either way."""
    path = path or config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8")
        path.chmod(0o600)  # it will hold an SMTP password
    return path
