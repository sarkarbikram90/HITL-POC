"""
SOP Mapper — maps LLM-identified issue type to a predefined playbook.
"""
import json
import logging
from pathlib import Path
from models import NormalizedTicket, LLMAnalysis

logger = logging.getLogger(__name__)

_PLAYBOOKS_PATH = Path(__file__).parent.parent / "data" / "playbooks.json"
_playbooks: dict | None = None


def _load_playbooks() -> dict:
    global _playbooks
    if _playbooks is None:
        with open(_PLAYBOOKS_PATH) as f:
            _playbooks = json.load(f)
        logger.info("Loaded %d playbooks", len(_playbooks))
    return _playbooks


def get_playbook_commands(sop_key: str, service: str = "") -> tuple[list[str], str]:
    """
    Returns (commands, playbook_display_name) for a given SOP key.
    Substitutes {service} placeholder if service name is available.
    """
    playbooks = _load_playbooks()

    if sop_key not in playbooks:
        logger.warning("No playbook found for sop_key='%s'", sop_key)
        return [], "No Playbook Matched"

    pb        = playbooks[sop_key]
    commands  = [cmd.replace("{service}", service or sop_key) for cmd in pb["commands"]]
    name      = pb.get("display_name", sop_key)
    return commands, name


def merge_commands(llm_commands: list[str], sop_commands: list[str]) -> list[str]:
    """
    Merge LLM-suggested commands with SOP commands.
    SOP commands take precedence; LLM commands that add new context are appended.
    Deduplication preserves order.
    """
    seen   = set()
    merged = []

    for cmd in sop_commands + llm_commands:
        key = cmd.strip().lower()
        if key and key not in seen:
            seen.add(key)
            merged.append(cmd.strip())

    return merged


def map_to_playbook(ticket: NormalizedTicket, analysis: LLMAnalysis) -> tuple[list[str], list[str], str]:
    """
    Returns (sop_commands, merged_commands, playbook_name).
    Uses LLM's sop_key if available, falls back to ticket.issue_type.
    """
    sop_key = analysis.sop_key or ticket.issue_type.value
    sop_commands, playbook_name = get_playbook_commands(sop_key, ticket.service)
    merged = merge_commands(analysis.commands, sop_commands)

    logger.info(
        "SOP mapped: key=%s playbook='%s' sop_cmds=%d llm_cmds=%d merged=%d",
        sop_key, playbook_name, len(sop_commands), len(analysis.commands), len(merged)
    )

    return sop_commands, merged, playbook_name
