"""OpenCode v2: sessions register through a server plugin, the Daemon pushes over HTTP.

A message goes to `POST /api/session/:id/synthetic` with `delivery: "steer"`, which
starts an idle session and reaches a working one before its next model call. The
message ID rides along as the request `id`, so a retry is ignored by OpenCode.
Only OpenCode v2 is claimed; v1 has no such route.
"""

import base64
import json
import urllib.error
import urllib.request
from importlib import resources
from pathlib import Path

from vox.agents import Agent
from vox.protocol import InboxMessage

SERVER_URL = "OPENCODE_SERVER_URL"
"""The agent env key the plugin fills with OpenCode's server URL."""
SERVER_PASSWORD = "OPENCODE_SERVER_PASSWORD"  # an env var's name, not a secret
"""The agent env key holding the server password, if it has one."""
_USERNAME = "opencode"
_TIMEOUT_SECONDS = 10.0
PLUGIN_FILE = "vox.js"


class OpenCodeAdapter:
    """Delivers to OpenCode v2 sessions; the plugin registers them."""

    name = "opencode"
    wakes_idle = True
    mid_turn = True
    wait_only = False

    def register(self, agent: Agent) -> None:
        """Nothing to prepare: the session's server URL arrived with its registration."""

    def unregister(self, agent: Agent) -> None:
        """Nothing to release: pushes are stateless."""

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:
        """Push `message` into the session; False leaves it in the Inbox."""
        base = agent.env.get(SERVER_URL)
        if not agent.session or not base:
            return False
        request = urllib.request.Request(  # the URL is OpenCode's local server
            f"{base.rstrip('/')}/api/session/{agent.session}/synthetic",
            data=json.dumps(
                {
                    "text": message.heard,
                    "delivery": "steer",
                    "resume": True,
                    "id": message.id,
                }
            ).encode(),
            headers={"Content-Type": "application/json", **_auth(agent.env)},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS):
                return True
        except (
            urllib.error.URLError,
            OSError,
        ):  # an HTTP error status is a URLError too
            return False


def _auth(env: dict[str, str]) -> dict[str, str]:
    password = env.get(SERVER_PASSWORD)
    if not password:
        return {}
    token = base64.b64encode(f"{_USERNAME}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def install_plugin(config_dir: Path) -> Path:
    """Write the server plugin into OpenCode's plugin folder under `config_dir`."""
    target = config_dir / "plugins" / PLUGIN_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    source = resources.files("vox.adapters").joinpath("opencode_plugin.js")
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return target
