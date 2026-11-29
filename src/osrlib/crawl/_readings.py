"""What the exploration checks read from a session, read once for one command or one player view.

The checks behind `ListenAtDoor`, `PickLock`, `Search`, `InspectTreasure`, and `RemoveTreasureTrap` each answer for
several members at once. A handler asks for the member its command names, and the player view asks for the whole
party at every door and cache of the party's cell. The parts of a check that are the same for every member, such as
the party's light, a door's state, or the caches on the cell, come from a `_Readings`, which reads each one the first
time a check asks for it and gives the same answer after that.
"""

from collections.abc import Callable, Hashable, Sequence
from typing import Any

from osrlib.core.effects import Condition, has_condition
from osrlib.core.validation import Rejection
from osrlib.crawl._feature_handles import _current_feature_candidates
from osrlib.crawl._light import _requires_light
from osrlib.crawl._party_members import _member_able


class _Readings:
    """The session state the exploration checks read, read once and reused while the state stays the same.

    Build one for each command a handler checks, or for each player view, and drop it afterwards: it doesn't notice
    a change to the session after it read something. Reading draws nothing and changes nothing.

    Attributes:
        session (osrlib.crawl.session.GameSession): The running session.
        able: `_member_able`'s answer for each id the readings were built for, keyed by the id, in the order given.
    """

    def __init__(self, session, character_ids: Sequence[str]) -> None:
        self.session = session
        self.able: dict[str, tuple[Any, tuple[Rejection, ...]]] = {}
        for character_id in character_ids:
            member, rejections = _member_able(session, character_id)
            self.able[character_id] = (member, tuple(rejections))
        self._light: tuple[bool, bool] | None = None
        self._read: dict[Hashable, Any] = {}
        self._thieves: dict[str, bool] = {}
        self._light_rejections: dict[tuple[str, bool], tuple[Rejection, ...]] = {}
        self._member_answers: dict[tuple[str, str], tuple[Any, tuple[Rejection, ...]]] = {}

    @property
    def light(self) -> tuple[bool, bool]:
        """What [`party_light`][osrlib.crawl.session.GameSession.party_light] returns, asked the first time it's read.

        A check refused before its light step, such as one whose member can't act, never asks.
        """
        light = self._light
        if light is None:
            light = self._light = self.session.party_light()
        return light

    def once(self, key: Hashable, read: Callable[[], Any]) -> Any:
        """Return what `read` returns, calling it only the first time this `key` is asked for."""
        if key not in self._read:
            self._read[key] = read()
        return self._read[key]

    def thief(self, member) -> bool:
        """Whether `member`'s class has thief skills."""
        found = self._thieves.get(member.id)
        if found is None:
            found = self._thieves[member.id] = bool(member.definition.thief_skills)
        return found

    def living_non_thief(self, character_id: str) -> Any:
        """Return the member with `character_id` when they are alive and their class has no thief skills, else `None`.

        A thief-only check asks this before it asks whether the member can act, because a class is a permanent fact
        and a sleeping fighter is no more a thief than an awake one. It answers `None` for an id that names no party
        member and for a dead member, so those keep the refusals that `_member_able` gives them: "not a thief" says
        nothing true about someone who isn't there or who has died. A paralysed, petrified, or sleeping member counts
        as alive.
        """
        try:
            member = self.session.member(character_id)
        except ValueError:
            return None
        if has_condition(member, Condition.DEAD) or self.thief(member):
            return None
        return member

    def light_rejections(self, member, *, infravision_suffices: bool) -> tuple[Rejection, ...]:
        """Return `_requires_light`'s answer for `member`, asking it once for each member and each value of the flag."""
        key = (member.id, infravision_suffices)
        found = self._light_rejections.get(key)
        if found is None:
            found = self._light_rejections[key] = tuple(
                _requires_light(self.session, member, infravision_suffices=infravision_suffices, light=self.light)
            )
        return found

    def member_answer(
        self, part: str, character_id: str, check: Callable[[_Readings, str], tuple[Any, tuple[Rejection, ...]]]
    ) -> tuple[Any, tuple[Rejection, ...]]:
        """Return `check`'s answer for one member, calling it once for each `part` and member.

        A check whose first steps read only the member, such as whether the member can act and is a thief, puts those
        steps in `check`, so they run once for each member however many doors or caches the readings answer for.
        """
        key = (part, character_id)
        found = self._member_answers.get(key)
        if found is None:
            found = self._member_answers[key] = check(self, character_id)
        return found

    def feature_candidates(self) -> list:
        """Return `_current_feature_candidates`'s answer, the features the feature commands resolve against here."""
        return self.once(("feature_candidates",), lambda: _current_feature_candidates(self.session))
