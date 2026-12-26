"""
Ticket Routing (REQ-68, D-8)

A new ticket goes to the team given to the Admin above the requester. Without one, or when that
team is switched off, it goes to its category's default team; with no default team, or when that
one is switched off too, it waits in the Super Admin's unassigned pool (team None). Inside a team
the Manager or a Ticket Assigner picks the person.

Python 3.13+
"""

from __future__ import annotations

from app.modules.support.domain.entities import SupportTeam


def route_team(admin_team: SupportTeam | None, category_team: SupportTeam | None) -> SupportTeam | None:
    """The team a new ticket starts in, or None for the unassigned pool."""
    for team in (admin_team, category_team):
        if team is not None and team.is_active:
            return team
    return None
