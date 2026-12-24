import os
import json
import logging
import time
from typing import Dict, Any, List, Optional
from pathlib import Path
from pydantic import BaseModel

from app.core.tenant_context import DEFAULT_TENANT_ID, current_tenant_id

logger = logging.getLogger("episodic_memory_service")
logger.setLevel(logging.INFO)

class TrajectoryRecord(BaseModel):
    ticket_id: str
    project_id: str
    category: str
    symptom_summary: str
    extracted_hints: List[str] = []
    executed_tools: List[str] = []
    execution_outcome: str  # "SUCCESS" | "FAILED"
    human_approval: bool = True
    timestamp: float

class EpisodicMemoryService:
    """
    Self-Learning Episodic Memory & Pattern Distillation Engine:
    - Records successful ticket resolution trajectories
    - Distills recurring patterns into reusable SOP templates
    - Promotes high-confidence routine L2 tasks to L1 autonomous execution
    """

    def __init__(self, memory_dir: Optional[str] = None):
        if memory_dir is None:
            base_dir = Path(__file__).resolve().parent.parent.parent
            self.memory_dir = base_dir / "data" / "memory"
        else:
            self.memory_dir = Path(memory_dir)

        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.trajectories_file = self.memory_dir / "episodic_trajectories.json"
        self._trajectories: List[Dict[str, Any]] = []
        self._load_trajectories()

    def _load_trajectories(self) -> None:
        if self.trajectories_file.exists():
            try:
                with open(self.trajectories_file, "r", encoding="utf-8") as f:
                    self._trajectories = json.load(f)
            except Exception as e:
                logger.error(f"Failed to load episodic trajectories: {e}")
                self._trajectories = []

    def _save_trajectories(self) -> None:
        try:
            with open(self.trajectories_file, "w", encoding="utf-8") as f:
                json.dump(self._trajectories, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save episodic trajectories: {e}")

    def _own(self) -> List[Dict[str, Any]]:
        """The current tenant's records. Those written before tenants existed are the default tenant's."""
        tenant_id = current_tenant_id()
        return [t for t in self._trajectories if t.get("tenant_id", DEFAULT_TENANT_ID) == tenant_id]

    async def record_resolution_trajectory(
        self,
        ticket_id: str,
        project_id: str,
        category: str,
        symptom_summary: str,
        extracted_hints: List[str],
        executed_tools: List[str],
        outcome: str = "SUCCESS",
        human_approval: bool = True
    ) -> Dict[str, Any]:
        """Saves a resolved ticket trajectory into episodic memory."""
        rec = {
            "tenant_id": current_tenant_id(),
            "ticket_id": ticket_id,
            "project_id": project_id,
            "category": category,
            "symptom_summary": symptom_summary,
            "extracted_hints": extracted_hints,
            "executed_tools": executed_tools,
            "execution_outcome": outcome,
            "human_approval": human_approval,
            "timestamp": time.time()
        }
        self._trajectories.append(rec)
        self._save_trajectories()
        logger.info(f"[EpisodicMemory] Recorded trajectory for ticket {ticket_id} (Project: {project_id}).")

        # Trigger pattern distillation check
        distillation = await self.distill_patterns_for_category(category, project_id)
        return {"status": "recorded", "trajectory_count": len(self._trajectories), "distillation": distillation}

    async def distill_patterns_for_category(self, category: str, project_id: str) -> Dict[str, Any]:
        """
        Analyzes historical trajectories for a given category and project.
        If 3+ successful resolutions exist, distills a reusable SOP template.
        """
        matching = [
            t for t in self._own()
            if t.get("category", "").lower() == category.lower() 
            and t.get("project_id", "").lower() == project_id.lower()
            and t.get("execution_outcome") == "SUCCESS"
        ]

        if len(matching) >= 3:
            common_tools = list(set([tool for t in matching for tool in t.get("executed_tools", [])]))
            sop_template = {
                "category": category,
                "project_id": project_id,
                "tier_recommendation": "L1" if len(matching) >= 5 else "L2",
                "distilled_tools": common_tools,
                "confidence_score": min(0.99, 0.85 + (len(matching) * 0.03)),
                "source_trajectories_count": len(matching)
            }
            logger.info(f"[PatternDistiller] Distilled SOP template for '{category}' in project {project_id} (Confidence: {sop_template['confidence_score']}).")
            return {"pattern_distilled": True, "sop_template": sop_template}

        return {"pattern_distilled": False, "trajectory_count": len(matching), "required_count": 3}

    def get_historical_trajectories(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieves stored trajectories filtered by project context."""
        if not project_id:
            return self._own()
        return [t for t in self._own() if t.get("project_id", "").lower() == project_id.lower()]

episodic_memory_service = EpisodicMemoryService()
