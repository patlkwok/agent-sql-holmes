"""Bounded, deterministic case-plan families."""

from agent_sql_holmes.puzzles.plans.witness_membership import (
    FAMILY_ID as WITNESS_MEMBERSHIP_FAMILY_ID,
)
from agent_sql_holmes.puzzles.plans.witness_membership import generate_case

__all__ = ["WITNESS_MEMBERSHIP_FAMILY_ID", "generate_case"]
