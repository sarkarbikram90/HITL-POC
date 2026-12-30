"""
Command Validator — guardrails before any command reaches the executor.

Two layers:
1. BLOCKLIST  — regex patterns that are always rejected (destructive ops)
2. WHITELIST  — prefix/exact patterns that are explicitly allowed
"""
import re
import shlex
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Shell metacharacters that allow command chaining, substitution, or redirection
SHELL_METACHAR_PATTERN = re.compile(r"[;&|`$()><\n\r\x00]")

# ── Blocklist (highest priority) ────────────────────────────────────────────
# If any pattern matches, the command is ALWAYS blocked.
BLOCKED_PATTERNS: list[re.Pattern] = [
    re.compile(r"rm\s+-[^\s]*r[^\s]*\s+/\s*$"),          # rm -rf /
    re.compile(r"rm\s+-[^\s]*r[^\s]*\s+/(?!tmp|var/log)"),# rm -r on non-tmp paths
    re.compile(r">\s*/dev/sd[a-z]"),                       # overwrite disk device
    re.compile(r"dd\s+if="),                               # dd commands
    re.compile(r"mkfs"),                                   # format filesystem
    re.compile(r"fdisk|parted\s"),                         # partition editing
    re.compile(r"shutdown|reboot|halt|poweroff"),          # system power ops
    re.compile(r"passwd\s"),                               # password change
    re.compile(r"userdel|usermod|useradd"),                # user management
    re.compile(r"chmod\s+[0-9]*7[0-9]*\s+/"),             # world-writable root
    re.compile(r"iptables\s+-F"),                          # flush all firewall rules
    re.compile(r"crontab\s+-r"),                           # remove all cron jobs
    re.compile(r">\s*/etc/(?!resolv\.conf)"),              # overwrite /etc/* files
    re.compile(r"curl.*\|\s*(?:bash|sh|python)"),          # remote code execution
    re.compile(r"wget.*\|\s*(?:bash|sh|python)"),          # remote code execution
]

# ── Whitelist (command must start with one of these) ─────────────────────────
ALLOWED_PREFIXES: list[str] = [
    # Diagnostics
    "df ", "df -",
    "du ", "du -",
    "free ", "free -",
    "top ", "top -",
    "ps ", "ps -",
    "uptime",
    "uname",
    "hostname",
    "cat /proc/",
    "cat /etc/resolv",
    "netstat",
    "ss -",
    "ip addr",
    "ip route",
    "ping ",
    "traceroute ",
    "nslookup ",
    "dig ",
    # Log viewing
    "journalctl",
    "tail ",
    "head ",
    "grep ",
    "cat /var/log/",
    # Service management (safe subset)
    "systemctl status",
    "systemctl restart",
    "systemctl start",
    "systemctl stop",
    # Cleanup (scoped)
    "find /tmp",
    "find /var/log",
    # Process info
    "lsof ",
    "strace ",
]


@dataclass
class ValidationResult:
    command: str
    is_allowed: bool
    reason: str


def validate_command(cmd: str) -> ValidationResult:
    """Validate a single command against shell metacharacters, blocklist, and whitelist."""
    stripped = cmd.strip()

    if not stripped:
        return ValidationResult(cmd, False, "Empty command")

    # 0. Block shell metacharacters to prevent command chaining/injection
    if SHELL_METACHAR_PATTERN.search(stripped):
        logger.warning("BLOCKED command with shell metacharacters: %s", stripped)
        return ValidationResult(cmd, False, "Blocked — shell metacharacters are not permitted")

    # Ensure command parses cleanly into argv tokens without shell expansion
    try:
        tokens = shlex.split(stripped)
    except ValueError as e:
        logger.warning("BLOCKED malformed command: %s (%s)", stripped, e)
        return ValidationResult(cmd, False, f"Blocked — invalid command syntax: {e}")
    if not tokens:
        return ValidationResult(cmd, False, "Empty command")

    # 1. Check blocklist first
    for pattern in BLOCKED_PATTERNS:
        if pattern.search(stripped):
            logger.warning("BLOCKED command: %s (matched pattern: %s)", stripped, pattern.pattern)
            return ValidationResult(cmd, False, f"Blocked — matched dangerous pattern: {pattern.pattern}")

    # 2. Check whitelist
    for prefix in ALLOWED_PREFIXES:
        if stripped.lower().startswith(prefix.lower()):
            return ValidationResult(cmd, True, "Whitelisted")

    # 3. Default deny
    logger.warning("DENIED (not whitelisted): %s", stripped)
    return ValidationResult(cmd, False, "Denied — command not in whitelist")


def validate_commands(commands: list[str]) -> tuple[list[str], list[str]]:
    """
    Validate a list of commands.
    Returns (approved_commands, warnings).
    """
    approved  = []
    warnings  = []

    for cmd in commands:
        result = validate_command(cmd)
        if result.is_allowed:
            approved.append(cmd)
        else:
            warnings.append(f"Blocked: `{cmd}` — {result.reason}")
            logger.info("Command blocked during validation: %s", cmd)

    return approved, warnings
