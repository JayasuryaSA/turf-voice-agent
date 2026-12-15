"""Importing this package registers every table on Base.metadata. Alembic needs that."""

from app.db.models.agent_config import AgentConfig
from app.db.models.booking import Booking, BookingStatus
from app.db.models.escalation_request import EscalationRequest, EscalationStatus
from app.db.models.facility import Facility, FacilityKind
from app.db.models.facility_sport import FacilitySport
from app.db.models.knowledge_chunk import EMBEDDING_DIMENSIONS, KnowledgeChunk
from app.db.models.knowledge_document import DocumentStatus, DocumentTag, KnowledgeDocument
from app.db.models.payment import Payment, PaymentStatus
from app.db.models.refund_request import RefundRequest, RefundStatus
from app.db.models.slot import Slot
from app.db.models.sport import Sport

__all__ = [
    "EMBEDDING_DIMENSIONS",
    "AgentConfig",
    "Booking",
    "BookingStatus",
    "DocumentStatus",
    "DocumentTag",
    "EscalationRequest",
    "EscalationStatus",
    "Facility",
    "FacilityKind",
    "FacilitySport",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "Payment",
    "PaymentStatus",
    "RefundRequest",
    "RefundStatus",
    "Slot",
    "Sport",
]
