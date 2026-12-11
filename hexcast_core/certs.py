"""Root certificates on a Mac.

Python from python.org ships on macOS WITHOUT any root certificates until the user runs its
"Install Certificates.command". Until then every https / wss connection made through Python's
own ssl defaults fails with "CERTIFICATE_VERIFY_FAILED ... unable to get local issuer
certificate": Twitch's chat and event sockets, the GitHub version check, yt-dlp ... (httpx is
the exception, it brings its own list - which is why signing in to Twitch worked and
connecting did not).

ensure() points Python at the list that comes with the certifi package (already installed,
httpx needs it) when - and only when - this Python has none of its own. It only sets
SSL_CERT_FILE for this process and the programs it starts; nothing on the Mac is changed.
"""

from __future__ import annotations

import os
import ssl
import sys


def ensure() -> str:
    """Returns the certificate file now in use, or "" when nothing had to be done."""
    if sys.platform != "darwin":
        return ""
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return ""
    try:
        found = ssl.get_default_verify_paths()
        if found.cafile and os.path.isfile(found.cafile):
            return ""
        if found.capath and os.path.isdir(found.capath) and any(os.scandir(found.capath)):
            return ""
        import certifi
        bundle = certifi.where()
    except Exception:
        return ""
    if not os.path.isfile(bundle):
        return ""
    os.environ["SSL_CERT_FILE"] = bundle
    return bundle
