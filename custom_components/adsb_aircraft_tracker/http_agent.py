"""The User-Agent every outbound API request of this integration carries."""
from __future__ import annotations

import re

# Where an API operator can find out what is calling them
PROJECT_URL = "https://github.com/hook-365/adsb-aircraft-tracker"


def build_user_agent(version: str, contact: str = "") -> str:
    """Return the User-Agent for requests to third-party APIs.

    "<name>/<version> (+<repo>; <operator contact>)". Public APIs (adsb.im,
    planespotters.net, adsb.fi, airplanes.live) ask for, or outright require,
    a client that says what it is. The contact is the operator's (options →
    "Route lookup contact"), never a hardcoded address: every install must
    identify as its own operator. Without one, only the project is named.
    """
    contact = re.sub(r"[\r\n;()\"\\]", "", contact or "").strip()
    if contact:
        return f"adsb-aircraft-tracker/{version} (+{PROJECT_URL}; {contact})"
    return f"adsb-aircraft-tracker/{version} (+{PROJECT_URL})"
