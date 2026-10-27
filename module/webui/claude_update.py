"""
"Update by Claude" button on the Updater page (macOS only).

Opens a new Claude Code session in the Claude desktop app, in this checkout,
asking it to run the `alas-upstream-update` skill
(~/.claude/skills/alas-upstream-update/SKILL.md).
"""
import os
import subprocess
import sys
from urllib.parse import urlencode

from module.logger import logger
from module.webui import lang

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CLAUDE_APP = "/Applications/Claude.app"
PROMPT = "Run the alas-upstream-update skill for this ALAS checkout."
LABEL = {
    "zh-CN": "由 Claude 更新",
    "zh-TW": "由 Claude 更新",
    "ja-JP": "Claude で更新",
    "en-US": "Update by Claude",
}


def is_available() -> bool:
    return sys.platform == "darwin" and os.path.isdir(CLAUDE_APP)


def label() -> str:
    return LABEL.get(lang.LANG, LABEL["en-US"])


def deep_link() -> str:
    query = urlencode({"q": PROMPT, "folder": ROOT})
    return f"claude://code/new?{query}"


def open_claude_update() -> bool:
    """
    Returns:
        bool: If the link was handed to macOS.
    """
    url = deep_link()
    logger.info(f"Open Claude update session: {url}")
    try:
        subprocess.run(["/usr/bin/open", url], check=True, timeout=10,
                       capture_output=True)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"Cannot open Claude app: {getattr(e, 'stderr', None) or e}")
        return False
