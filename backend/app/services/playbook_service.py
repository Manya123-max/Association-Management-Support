"""
Playbook Service.
Loads, validates, and provides fast in-memory access to operational playbooks.
"""
import os
import glob
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional
import yaml

from app.models.playbook_models import PlaybookDefinition

logger = logging.getLogger("playbook_service")
logger.setLevel(logging.INFO)


class PlaybookService:
    """
    Playbook Registry & Operational Guide Engine:
    - Loads versioned YAML playbooks from backend/app/kb/playbooks/
    - Validates schemas with Pydantic PlaybookDefinition
    - Maps incoming tickets to verified operational playbooks
    """

    def __init__(self, playbooks_dir: Optional[str] = None):
        if playbooks_dir is None:
            base_dir = Path(__file__).resolve().parent.parent
            self.playbooks_dir = base_dir / "kb" / "playbooks"
        else:
            self.playbooks_dir = Path(playbooks_dir)

        self._playbooks_by_id: Dict[str, PlaybookDefinition] = {}
        self._playbooks_by_category: Dict[str, List[PlaybookDefinition]] = {}
        self.reload_playbooks()

    def reload_playbooks(self) -> None:
        """Loads and validates all YAML playbooks from disk."""
        self._playbooks_by_id.clear()
        self._playbooks_by_category.clear()

        if not self.playbooks_dir.exists():
            logger.warning(f"Playbooks directory {self.playbooks_dir} does not exist.")
            return

        yaml_files = sorted(glob.glob(str(self.playbooks_dir / "*.yaml"))) + sorted(
            glob.glob(str(self.playbooks_dir / "*.yml"))
        )

        for file_path in yaml_files:
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    raw_data = yaml.safe_load(f)
                
                if not raw_data or not isinstance(raw_data, dict):
                    continue

                playbook = PlaybookDefinition(**raw_data)
                self._playbooks_by_id[playbook.playbook_id] = playbook

                cat_key = playbook.task_category.strip().lower()
                if cat_key not in self._playbooks_by_category:
                    self._playbooks_by_category[cat_key] = []
                self._playbooks_by_category[cat_key].append(playbook)

                logger.debug(f"Loaded playbook: {playbook.playbook_id} ({playbook.name})")
            except Exception as e:
                logger.error(f"Failed to load playbook from {file_path}: {e}")

        logger.info(f"Loaded and validated {len(self._playbooks_by_id)} operational playbooks.")

    def get_playbook(self, playbook_id: str) -> Optional[PlaybookDefinition]:
        """Returns a playbook by its exact ID."""
        return self._playbooks_by_id.get(playbook_id)

    def list_playbooks(self) -> List[Dict[str, Any]]:
        """Returns metadata summary for all active playbooks."""
        return [pb.model_dump() for pb in self._playbooks_by_id.values()]

    def find_playbook(
        self,
        task_category: str = "",
        query_text: str = ""
    ) -> Optional[PlaybookDefinition]:
        """
        Matches a ticket to the most specific verified operational playbook
        using task category and trigger keyword matching.
        """
        cat_key = (task_category or "").strip().lower()
        candidates = self._playbooks_by_category.get(cat_key, [])
        query_lower = (query_text or "").lower()

        # 1. If category matches, check trigger keywords
        if candidates:
            for pb in candidates:
                for trigger in pb.trigger_matches:
                    if trigger.lower() in query_lower:
                        return pb
            # Fall back to first candidate in that category
            return candidates[0]

        # 2. Check across all playbooks if category was ambiguous
        for pb in self._playbooks_by_id.values():
            for trigger in pb.trigger_matches:
                if trigger.lower() in query_lower:
                    return pb

        return None


playbook_service = PlaybookService()

