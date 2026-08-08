"""Send a finished EPUB to a Kindle by email.

Amazon's Send-to-Kindle accepts EPUB and converts it to its own format on
receipt. Two things trip people up and are checked for here: the sending
address has to be on the Approved Personal Document E-mail List in your Amazon
account, and there is a hard size limit per message.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from ..config import Config

#: Amazon rejects attachments above roughly this size.
MAX_ATTACHMENT_BYTES = 200 * 1024 * 1024


def send(path: Path, cfg: Config, subject: str = "") -> None:
    """Email ``path`` to the configured Kindle address."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"nothing to send: {path}")

    ok, reason = cfg.can_send_to_kindle()
    if not ok:
        raise RuntimeError(reason)

    size = path.stat().st_size
    if size > MAX_ATTACHMENT_BYTES:
        raise RuntimeError(
            f"{path.name} is {size / 1_048_576:.0f} MB, over Amazon's ~200 MB limit. "
            "Convert with a lower --dpi, or split the book."
        )

    sender = cfg.from_address or cfg.smtp_user

    message = EmailMessage()
    message["From"] = sender
    message["To"] = cfg.kindle_address
    # Amazon keys off the attachment, not the subject; "convert" here is a
    # legacy hint that is harmless to leave in place.
    message["Subject"] = subject or path.stem
    message.set_content(
        "Sent by bookconv.\n\n"
        "If this does not arrive, check that the sending address is on your "
        "Amazon Approved Personal Document E-mail List."
    )
    message.add_attachment(
        path.read_bytes(),
        maintype="application",
        subtype="epub+zip",
        filename=path.name,
    )

    context = ssl.create_default_context()

    if cfg.smtp_port == 465:
        with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, context=context, timeout=120) as server:
            server.login(cfg.smtp_user, cfg.smtp_password)
            server.send_message(message)
        return

    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=120) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(cfg.smtp_user, cfg.smtp_password)
        server.send_message(message)
