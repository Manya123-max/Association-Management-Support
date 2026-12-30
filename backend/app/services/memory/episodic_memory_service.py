import json
import logging
import time
from typing import Dict, Any, List, Optional
from pathlib import Path
from pydantic import BaseModel
from app.core.company_files import company_dir
from app.core.tenant_context import PerTenant, is_default_tenant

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
        self._use_db = memory_dir is None
        if memory_dir is None:
            base_dir = Path(__file__).resolve().parent.parent.parent
            self.memory_dir = base_dir / "data" / "memory" if is_default_tenant() else Path(company_dir("memory"))
        else:
            self.memory_dir = Path(memory_dir)

        self.trajectories_file = self.memory_dir / "episodic_trajectories.json"
        if not self._use_db:
            self.memory_dir.mkdir(parents=True, exist_ok=True)
        self._trajectories: List[Dict[str, Any]] = []
        self._load_trajectories()

    def _load_trajectories(self) -> None:
        if self._use_db:
            try:
                from sqlalchemy import select
                from app.db.session import SyncSessionLocal
                from app.models.db_models import EpisodicTrajectoryRecord

                with SyncSessionLocal() as session:
                    rows = session.execute(
                        select(EpisodicTrajectoryRecord).order_by(EpisodicTrajectoryRecord.recorded_at_ts.asc())
                    ).scalars().all()
                    if not rows and self.trajectories_file.exists():
                        from app.db.json_state_migration import migrate_json_state_to_db
                        migrate_json_state_to_db(episodic_path=str(self.trajectories_file))
                        rows = session.execute(
                            select(EpisodicTrajectoryRecord).order_by(EpisodicTrajectoryRecord.recorded_at_ts.asc())
                        ).scalars().all()
                    self._trajectories = [
                        {
                            "id": r.id,
                            "ticket_id": r.ticket_id,
                            "project_id": r.project_id,
                            "category": r.category,
                            "symptom_summary": r.symptom_summary,
                            "extracted_hints": r.extracted_hints or [],
                            "executed_tools": r.executed_tools or [],
                            "execution_outcome": r.execution_outcome,
                            "human_approval": bool(r.human_approval),
                            "timestamp": r.recorded_at_ts,
                        }
                        for r in rows
                    ]
                    return
            except Exception as e:
                logger.debug(f"PostgreSQL episodic trajectories load fallback: {e}")

        if self.trajectories_file.exists():
            try:
                with open(self.trajectories_file, "r", encoding="utf-8") as f:
                    self._trajectories = json.load(f)
            except Exception as e:
                logger.error(f"Failed to load episodic trajectories: {e}")
                self._trajectories = []

    def _save_trajectories(self) -> None:
        if self._use_db:
            try:
                import uuid
                from sqlalchemy.dialects.postgresql import insert as pg_insert
                from app.db.session import SyncSessionLocal
                from app.models.db_models import EpisodicTrajectoryRecord

                with SyncSessionLocal() as session:
                    for item in self._trajectories:
                        rec_id = item.get("id") or f"ep_{uuid.uuid4().hex[:12]}"
                        item["id"] = rec_id
                        stmt = pg_insert(EpisodicTrajectoryRecord).values(
                            id=rec_id,
                            ticket_id=str(item.get("ticket_id") or ""),
                            project_id=str(item.get("project_id") or ""),
                            category=str(item.get("category") or "general"),
                            symptom_summary=str(item.get("symptom_summary") or ""),
                            extracted_hints=item.get("extracted_hints") or [],
                            executed_tools=item.get("executed_tools") or [],
                            execution_outcome=str(item.get("execution_outcome") or "SUCCESS"),
                            human_approval=bool(item.get("human_approval", True)),
                            recorded_at_ts=float(item.get("timestamp") or time.time()),
                        ).on_conflict_do_nothing(index_elements=["id"])
                        session.execute(stmt)
                    session.commit()
                return
            except Exception as e:
                logger.debug(f"PostgreSQL episodic trajectories save fallback: {e}")

        try:
            self.memory_dir.mkdir(parents=True, exist_ok=True)
            with open(self.trajectories_file, "w", encoding="utf-8") as f:
                json.dump(self._trajectories, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save episodic trajectories: {e}")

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
            t for t in self._trajectories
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
            return self._trajectories
        return [t for t in self._trajectories if t.get("project_id", "").lower() == project_id.lower()]

episodic_memory_service = PerTenant(EpisodicMemoryService)
