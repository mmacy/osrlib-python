"""What a player view asks about each party member, worked out once for each view.

The view answers some questions for every pair of members, such as who could take what from whom. Each answer combines
facts about one member: whether they can act, and whether any player character stands. A list in a save that belongs to
one member, such as their conditions, has no limit, so reading it for each pair would let a small save hold a server.
[`build_player_view`][osrlib.crawl.views.build_player_view] sets a `_MemberFacts` on the session while it builds, and
the checks the view shares with the command handlers read from it. Outside a view there is none, and each check reads
the session.
"""

from typing import Any

from osrlib.core.validation import Rejection
from osrlib.crawl.party import _standing_player_characters

__all__ = []


class _MemberFacts:
    """The facts about each member that the checks of one view share.

    It doesn't notice a change to the session, so it's only for a stretch in which nothing changes.

    Attributes:
        able: `_member_able`'s answer for each member asked about, keyed by the id and `afraid_may_act`.
        first_able: `_first_able_member`'s answer in a tuple of one, or `None` until it's asked for.
    """

    def __init__(self, session) -> None:
        self._session = session
        self._standing: frozenset[str] | None = None
        self.able: dict[tuple[str, bool], tuple[Any, tuple[Rejection, ...]]] = {}
        self.first_able: tuple[Any] | None = None

    @property
    def standing_player_characters(self) -> frozenset[str]:
        """The ids of the player characters who stand, read from the party the first time it's asked for."""
        if self._standing is None:
            self._standing = _standing_player_characters(self._session.party)
        return self._standing


def _player_character_stands(session, *, without: str | None = None) -> bool:
    """Whether any player character stands, not counting the member with the id `without`.

    While none does, nobody is left for a deserting retainer to leave, so the deserter stays and takes orders as a
    retainer in service does, and [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] takes any retainer or
    companion who stands. A command that takes a player character out of the party asks it `without` them.
    """
    facts = session._member_facts
    standing = _standing_player_characters(session.party) if facts is None else facts.standing_player_characters
    return len(standing) > (without in standing)
