"""A confused party member can't be told to act, and a party of them can't choose to run or fight (#388).

`Confusion.md`: the subjects "are stricken with delusions and become unable to control their actions", and each
round the Subject Behaviour table decides what a subject does.
"""

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import (
    EngageBattle,
    Evade,
    GiveItems,
    MoveParty,
    Parley,
    SetMemberCondition,
    Wait,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import save_game
from test_encounter import quiet_session, start

MEMBERS = ("character-0001", "character-0002", "character-0003", "character-0004")


def confuse(session: GameSession, member_id: str) -> None:
    """Attach the *confusion* spell's effect to one member, as the spell's cast attaches it."""
    definition = EffectDefinition(
        kind="confusion",
        condition=Condition.CONFUSED,
        duration_unit=TimeUnit.ROUND,
        duration_amount=12,
        dispellable=True,
        params={
            "behaviour_dice": "2d6",
            "behaviour_table": ("2-5:attack_caster_group", "6-8:no_action", "9-12:attack_own_group"),
            "resave_category": "spells",
            "resave_hd_min_count": 3,
            "resave_at_hd_count_2_with_bonus": True,
        },
    )
    session.ledger.attach(
        definition, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def _codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def _refused(session, command, codes) -> None:
    before = save_game(session)
    result = session.execute(command)
    assert _codes(result) == codes, type(command).__name__
    assert save_game(session) == before


def _encounter(members=MEMBERS, *, helpless: str | None = None) -> GameSession:
    session = quiet_session()
    for member_id in members:
        if helpless is None:
            confuse(session, member_id)
        else:
            session.execute(SetMemberCondition(character_id=member_id, condition=helpless))
    start(session, pinned_stance=ReactionResult.UNCERTAIN, party_aware=True)
    assert session.mode is SessionMode.ENCOUNTER
    return session


class TestAPartyNobodyCanSteer:
    def test_an_all_confused_party_can_only_wait(self):
        session = _encounter()
        _refused(session, Evade(), ["encounter.evade.nobody_able_to_act"])
        _refused(session, EngageBattle(), ["encounter.engage.nobody_able_to_act"])
        _refused(session, Parley(character_id="character-0001"), ["session.command.member_confused"])
        view = session.view(Visibility.PLAYER).encounter
        assert view.engage_rejections[0].code == "encounter.engage.nobody_able_to_act"
        assert {drop: [r.code for r in rejections] for drop, rejections in view.evade_rejections.items()} == {
            drop: ["encounter.evade.nobody_able_to_act"] for drop in ("none", "treasure", "food")
        }
        assert session.execute(Wait()).accepted

    @pytest.mark.parametrize("condition", ["asleep", "paralysed"])
    def test_an_all_helpless_party_cant_engage_either(self, condition):
        session = _encounter(helpless=condition)
        _refused(session, EngageBattle(), ["encounter.engage.nobody_able_to_act"])
        assert session.execute(Wait()).accepted

    def test_one_member_who_can_act_steers_the_party(self):
        session = _encounter(members=MEMBERS[1:])
        assert session.view(Visibility.PLAYER).encounter.engage_rejections == ()
        _refused(session, Parley(character_id="character-0002"), ["session.command.member_confused"])
        result = session.execute(Evade())
        assert result.accepted, _codes(result)

    def test_a_party_that_can_act_engages_as_before(self):
        session = _encounter(members=())
        assert session.view(Visibility.PLAYER).encounter.engage_rejections == ()
        assert session.execute(EngageBattle()).accepted


class TestExploring:
    def test_a_confused_member_cant_be_told_to_act(self):
        session = quiet_session()
        confuse(session, "character-0002")
        _refused(
            session,
            GiveItems(character_id="character-0002", recipient_id="character-0001", item_ids=("torch",)),
            ["session.command.member_confused"],
        )
        _refused(
            session,
            GiveItems(character_id="character-0001", recipient_id="character-0002", item_ids=("torch",)),
            ["session.command.member_confused"],
        )

    def test_an_all_confused_party_goes_nowhere(self):
        session = quiet_session()
        for member_id in MEMBERS:
            confuse(session, member_id)
        before = save_game(session)
        result = session.execute(MoveParty(direction=Direction.EAST))
        assert [(r.code, dict(r.params)) for r in result.rejections] == [
            ("exploration.move.cannot_move", {"reason": "confused"})
        ]
        assert save_game(session) == before

    def test_the_confused_are_led_along_by_one_who_can_act(self):
        session = quiet_session()
        for member_id in MEMBERS[1:]:
            confuse(session, member_id)
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
