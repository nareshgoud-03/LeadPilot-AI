"""Code-enforced lead lifecycle state machine (Phase 2-4)."""

from enum import Enum


class LeadStatus(str, Enum):
    """Defined lead statuses enforced in application code."""

    NEW = "NEW"
    QUALIFYING = "QUALIFYING"
    AWAITING_INFORMATION = "AWAITING_INFORMATION"
    QUALIFIED = "QUALIFIED"
    INCOMPLETE = "INCOMPLETE"
    SCORED = "SCORED"
    FOLLOW_UP_SCHEDULED = "FOLLOW_UP_SCHEDULED"
    FOLLOW_UP_SENT = "FOLLOW_UP_SENT"
    AWAITING_BOOKING = "AWAITING_BOOKING"
    MEETING_BOOKED = "MEETING_BOOKED"
    HANDED_OVER = "HANDED_OVER"
    PARKED = "PARKED"
    CONVERTED = "CONVERTED"
    CLOSED = "CLOSED"
    OPTED_OUT = "OPTED_OUT"
    ERROR = "ERROR"
    PROCESSING_ERROR = "PROCESSING_ERROR"


_COMMON_SAFETY_TARGETS = {
    LeadStatus.HANDED_OVER,
    LeadStatus.OPTED_OUT,
    LeadStatus.ERROR,
    LeadStatus.PROCESSING_ERROR,
    LeadStatus.CLOSED,
}

ALLOWED_STATUS_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.AWAITING_INFORMATION,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.QUALIFYING,
        LeadStatus.AWAITING_INFORMATION,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.AWAITING_INFORMATION: {
        LeadStatus.QUALIFYING,
        LeadStatus.AWAITING_INFORMATION,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.QUALIFIED: {
        LeadStatus.QUALIFYING,
        LeadStatus.QUALIFIED,
        LeadStatus.SCORED,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.INCOMPLETE: {
        LeadStatus.QUALIFYING,
        LeadStatus.AWAITING_INFORMATION,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.SCORED: {
        LeadStatus.SCORED,
        LeadStatus.QUALIFYING,
        LeadStatus.AWAITING_INFORMATION,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.MEETING_BOOKED,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.FOLLOW_UP_SCHEDULED: {
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.MEETING_BOOKED,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.FOLLOW_UP_SENT: {
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.MEETING_BOOKED,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.AWAITING_BOOKING: {
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.MEETING_BOOKED,
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.PARKED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.MEETING_BOOKED: {
        LeadStatus.MEETING_BOOKED,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.CONVERTED,
        LeadStatus.QUALIFYING,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.PARKED: {
        LeadStatus.PARKED,
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.AWAITING_BOOKING,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.HANDED_OVER,
        LeadStatus.QUALIFYING,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        LeadStatus.AWAITING_BOOKING,
        LeadStatus.FOLLOW_UP_SCHEDULED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        LeadStatus.CONVERTED,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.CONVERTED: {
        LeadStatus.CONVERTED,
        LeadStatus.CLOSED,
        LeadStatus.HANDED_OVER,
    },
    LeadStatus.OPTED_OUT: {
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.ERROR: {
        LeadStatus.QUALIFYING,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.PROCESSING_ERROR: {
        LeadStatus.QUALIFYING,
        LeadStatus.QUALIFIED,
        LeadStatus.INCOMPLETE,
        LeadStatus.SCORED,
        *_COMMON_SAFETY_TARGETS,
    },
    LeadStatus.CLOSED: {
        LeadStatus.CLOSED,
    },
}


class InvalidStatusTransitionError(ValueError):
    """Raised when code attempts an illegal lead status transition."""


def transition_lead_status(current_status: str, next_status: LeadStatus) -> str:
    """Validate and return the target status string, raising on invalid transitions."""
    current = LeadStatus(current_status)
    allowed = ALLOWED_STATUS_TRANSITIONS.get(current, set())
    if next_status not in allowed:
        raise InvalidStatusTransitionError(
            f"Invalid lead status transition from {current.value} to {next_status.value}"
        )
    return next_status.value
