"""A member's revival spell cast in a battle brings a dead member back as the same cast outside one does (#746).

The OSE SRD's Raise Dead page: "The caster can raise a person that has been dead for no longer than four days per
level of the caster above 7th", and the subject then has "1 hit point, move at half the normal rate, cannot carry
heavy items, and cannot attack, cast spells, or use other class abilities". The Neutralize Poison page: "A character
who has died from poisoning can be revived, if neutralize poison is cast within ten rounds".

A battle's cast, from memory or from a scroll, in an abstract battle or on the grid, reads the session's death records
as `CastSpell` does, so the time limit, the hit points, and the weakness are the same. The tests kill a member with the
referee's `DamageMember`, which records the death, and move a record back in time where a test needs an older death.
"""

import pytest

from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import AttackRolledEvent, SpellCastEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl import battle as battle_module
from osrlib.crawl.commands import (
    BattleDeclaration,
    DamageMember,
    ResolveBattleRound,
    TacticalDeclaration,
)
from osrlib.crawl.events import CombatantPlacedEvent, PartyRanksChangedEvent
from osrlib.crawl.session import DeathRecord, GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from test_battle import battle_session, group_id, hold_all
from test_tactical_battle import CLERIC, FIGHTER, THIEF, put
from test_tactical_magic import act, cast, magic_session, open_round, until_acting

VICTIM = THIEF
"""The member who dies. The fighter carries the party's light, which a scroll's reader needs."""

WEAKNESS_DAYS = 14
"""The `weakness_days` param of *raise dead*'s `restore_life` usage in the catalog."""


def _cleric(session: GameSession, level: int = 9):
    cleric = session.member(CLERIC)
    cleric.level = level
    return cleric


def _memorize(session: GameSession, spell_id: str, level: int = 9) -> None:
    cleric = _cleric(session, level)
    result = memorize_spells(cleric, cleric.definition, session.effective_spells, [MemorizedSpell(spell_id=spell_id)])
    assert result.accepted, result.rejections


def _scroll(session: GameSession, spell_id: str) -> MagicItemInstance:
    scroll = MagicItemInstance(
        instance_id="magic-item-9001",
        template_id="spell_scroll_1",
        identified=True,
        state={"spell_list": "cleric", "spells": (spell_id,)},
    )
    session.member(CLERIC).inventory.items.append(scroll)
    return scroll


def _kill(session: GameSession, member_id: str = VICTIM, *, days_ago: int = 0, cause: str | None = None) -> None:
    """Kill the member with `DamageMember`, then move the death record `days_ago` days back, or give it `cause`."""
    result = session.execute(DamageMember(character_id=member_id, amount=1000))
    assert result.accepted, result.rejections
    assert has_condition(session.member(member_id), Condition.DEAD)
    record = session.death_records[member_id]
    session.death_records[member_id] = DeathRecord(
        round=record.round - days_ago * ROUNDS_PER_DAY, cause=cause or record.cause
    )


def _cast_codes(events, spell_id: str) -> list[str]:
    return [event.code for event in events if isinstance(event, SpellCastEvent) and event.spell_id == spell_id]


def _assert_raised(session: GameSession, member_id: str = VICTIM, *, caster_level: int = 9) -> None:
    member = session.member(member_id)
    assert not has_condition(member, Condition.DEAD)
    assert member.current_hp == 1
    assert has_condition(member, Condition.WEAKENED)
    (weakness,) = session.ledger.active_on(member_id, "raise_dead_weakness")
    assert weakness.caster_level == caster_level
    assert weakness.expires_round - weakness.attached_round == WEAKNESS_DAYS * ROUNDS_PER_DAY


def _assert_still_dead(session: GameSession, member_id: str = VICTIM) -> None:
    member = session.member(member_id)
    assert has_condition(member, Condition.DEAD)
    assert not session.ledger.active_on(member_id, "raise_dead_weakness")


# ---------------------------------------------------------------------- the abstract battle


def _abstract(*, hold: bool = True, seed: int = 5, distance: int = 40) -> GameSession:
    session = battle_session(seed=seed, distance=distance)
    if hold:
        session.battle.monsters_hold_rounds = 1
    return session


def _round(session: GameSession, declaration: BattleDeclaration):
    result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))
    assert result.accepted, result.rejections
    return result


def _raise_from_memory(session: GameSession, target: str = VICTIM):
    declaration = BattleDeclaration(
        character_id=CLERIC, action="cast", spell_id="raise_dead", spell_mode="restore_life", targets=(target,)
    )
    return _round(session, declaration)


def _raise_from_scroll(session: GameSession, scroll: MagicItemInstance, target: str = VICTIM):
    declaration = BattleDeclaration(
        character_id=CLERIC,
        action="use_item",
        item_id=scroll.instance_id,
        spell_id="raise_dead",
        spell_mode="restore_life",
        targets=(target,),
    )
    return _round(session, declaration)


class TestAbstractBattle:
    def test_raise_dead_from_memory_brings_a_member_back(self):
        session = _abstract()
        _memorize(session, "raise_dead")
        _kill(session)
        result = _raise_from_memory(session)
        assert _cast_codes(result.events, "raise_dead") == ["magic.cast.cast"]
        _assert_raised(session)

    @pytest.mark.parametrize(("level", "days_ago", "raised"), [(9, 8, True), (9, 9, False), (10, 12, True)])
    def test_raise_dead_from_memory_keeps_the_time_limit_of_the_casters_level(self, level, days_ago, raised):
        session = _abstract()
        _memorize(session, "raise_dead", level)
        _kill(session, days_ago=days_ago)
        result = _raise_from_memory(session)
        if raised:
            assert _cast_codes(result.events, "raise_dead") == ["magic.cast.cast"]
            _assert_raised(session, caster_level=level)
        else:
            assert _cast_codes(result.events, "raise_dead") == ["magic.cast.no_effect"]
            _assert_still_dead(session)

    @pytest.mark.parametrize(("days_ago", "raised"), [(0, True), (1, False)])
    def test_raise_dead_from_a_scroll_resolves_at_the_scrolls_level(self, days_ago, raised):
        # A scroll's spell resolves at the lowest level that can cast it, 7th for *raise dead*, which reaches 0 days.
        session = _abstract()
        scroll = _scroll(session, "raise_dead")
        _kill(session, days_ago=days_ago)
        result = _raise_from_scroll(session, scroll)
        if raised:
            assert _cast_codes(result.events, "raise_dead") == ["magic.cast.cast"]
            _assert_raised(session, caster_level=7)
        else:
            assert _cast_codes(result.events, "raise_dead") == ["magic.cast.no_effect"]
            _assert_still_dead(session)

    @pytest.mark.parametrize(("cause", "raised"), [("poison", True), ("damage", False)])
    def test_neutralize_poison_revives_only_a_member_poison_killed(self, cause, raised):
        session = _abstract()
        _memorize(session, "neutralize_poison")
        _kill(session, cause=cause)
        declaration = BattleDeclaration(
            character_id=CLERIC,
            action="cast",
            spell_id="neutralize_poison",
            spell_mode="neutralize",
            targets=(VICTIM,),
        )
        _round(session, declaration)
        victim = session.member(VICTIM)
        assert has_condition(victim, Condition.DEAD) is not raised
        if raised:
            assert victim.current_hp == 1

    def test_the_living_target_of_raise_dead_gets_no_effect(self):
        session = _abstract()
        _memorize(session, "raise_dead")
        result = _raise_from_memory(session, FIGHTER)
        assert _cast_codes(result.events, "raise_dead") == ["magic.cast.no_effect"]

    def test_a_raised_member_takes_their_place_in_the_ranks_at_once(self):
        session = _abstract()
        _memorize(session, "raise_dead")
        _kill(session)
        assert VICTIM not in session.view(Visibility.PLAYER).encounter.ranks[0]
        result = _raise_from_memory(session)
        changed = [event for event in result.events if isinstance(event, PartyRanksChangedEvent)]
        assert changed and VICTIM in changed[-1].front_rank
        cast_at = next(index for index, event in enumerate(result.events) if isinstance(event, SpellCastEvent))
        assert result.events.index(changed[-1]) > cast_at
        assert VICTIM in session.view(Visibility.PLAYER).encounter.ranks[0]
        group = session.encounter.groups[0]
        assert VICTIM in battle_module._ranks_toward(group, battle_module._placement(session))[0]

    def test_a_raised_member_declares_next_round_and_the_weakness_refuses_an_attack(self):
        session = _abstract()
        _memorize(session, "raise_dead")
        _kill(session)
        _raise_from_memory(session)
        assert VICTIM in session.view(Visibility.PLAYER).encounter.declarers
        without = session.execute(ResolveBattleRound(declarations=hold_all(session, except_ids=(VICTIM,))))
        assert [rejection.code for rejection in without.rejections] == ["battle.declaration.roster_mismatch"]
        attack = BattleDeclaration(
            character_id=VICTIM, action="attack", target_group_id=group_id(session), weapon_id="crossbow"
        )
        refused = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
        assert [rejection.code for rejection in refused.rejections] == ["combat.attack.attacker_incapacitated"]
        _round(session, BattleDeclaration(character_id=VICTIM, action="hold"))

    def test_the_monsters_can_strike_a_member_raised_before_they_act(self):
        # When the party acts first, the goblins in melee pick from the front rank as it stands after the raise.
        for seed in range(1, 40):
            session = _abstract(hold=False, seed=seed, distance=5)
            _memorize(session, "raise_dead")
            _kill(session)
            events = list(_raise_from_memory(session).events)
            raised_at = next(
                (
                    index
                    for index, event in enumerate(events)
                    if _cast_codes([event], "raise_dead") == ["magic.cast.cast"]
                ),
                None,
            )
            assert raised_at is not None
            if any(
                isinstance(event, AttackRolledEvent) and event.defender_id == VICTIM for event in events[raised_at:]
            ):
                return
        pytest.fail("precondition: no seed gave a goblin's attack on the raised member after the raise")


# ---------------------------------------------------------------------- the tactical battle


def _grid(spells=("raise_dead",)) -> GameSession:
    session = magic_session()
    _cleric(session)
    session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id=spell_id) for spell_id in spells]
    return session


class TestTacticalBattle:
    def test_raise_dead_from_memory_brings_a_member_back(self):
        session = _grid()
        _kill(session)
        open_round(session, TacticalDeclaration(character_id=CLERIC, spell_id="raise_dead"))
        until_acting(session, CLERIC)
        result = cast(session, "raise_dead", "restore_life", member_id=CLERIC, targets=(VICTIM,))
        assert result.accepted, result.rejections
        assert _cast_codes(result.events, "raise_dead") == ["magic.cast.cast"]
        _assert_raised(session)

    @pytest.mark.parametrize(("days_ago", "raised"), [(8, True), (9, False)])
    def test_raise_dead_keeps_the_time_limit_on_the_grid(self, days_ago, raised):
        session = _grid()
        _kill(session, days_ago=days_ago)
        open_round(session, TacticalDeclaration(character_id=CLERIC, spell_id="raise_dead"))
        until_acting(session, CLERIC)
        result = cast(session, "raise_dead", "restore_life", member_id=CLERIC, targets=(VICTIM,))
        assert result.accepted, result.rejections
        if raised:
            _assert_raised(session)
        else:
            assert _cast_codes(result.events, "raise_dead") == ["magic.cast.no_effect"]
            _assert_still_dead(session)

    def test_raise_dead_from_a_scroll_brings_a_member_back(self):
        session = _grid(spells=())
        scroll = _scroll(session, "raise_dead")
        _kill(session)
        open_round(session, TacticalDeclaration(character_id=CLERIC, item_id=scroll.instance_id, spell_id="raise_dead"))
        until_acting(session, CLERIC)
        result = act(
            session,
            CLERIC,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="raise_dead",
            spell_mode="restore_life",
            targets=(VICTIM,),
        )
        assert result.accepted, result.rejections
        assert _cast_codes(result.events, "raise_dead") == ["magic.cast.cast"]
        _assert_raised(session, caster_level=7)

    def test_a_member_raised_under_another_combatant_stands_on_a_free_square(self):
        session = _grid()
        _kill(session)
        body = session.battle.grid.positions[VICTIM].square
        # A body fills no square, so the fighter can stand where the thief fell.
        put(session, fighter=body)
        open_round(session, TacticalDeclaration(character_id=CLERIC, spell_id="raise_dead"))
        until_acting(session, CLERIC)
        result = cast(session, "raise_dead", "restore_life", member_id=CLERIC, targets=(VICTIM,))
        assert result.accepted, result.rejections
        _assert_raised(session)
        placed = [event for event in result.events if isinstance(event, CombatantPlacedEvent)]
        assert [event.combatant_id for event in placed] == [VICTIM]
        positions = session.battle.grid.positions
        assert positions[FIGHTER].square == body
        assert positions[VICTIM].square == placed[0].square != body
        squares = [where.square for combatant_id, where in positions.items() if combatant_id != VICTIM]
        assert positions[VICTIM].square not in squares

    def test_the_turn_preview_offers_the_body_that_the_cast_then_raises(self):
        session = _grid()
        _kill(session)
        open_round(session, TacticalDeclaration(character_id=CLERIC, spell_id="raise_dead"))
        until_acting(session, CLERIC)
        (option,) = [
            option
            for option in preview_tactical_turn(session, CLERIC).magic
            if option.action == "cast" and option.spell_mode == "restore_life"
        ]
        assert VICTIM in option.targets
        result = cast(session, "raise_dead", "restore_life", member_id=CLERIC, targets=(VICTIM,))
        assert result.accepted, result.rejections
        _assert_raised(session)


class TestNeutralizePoisonOnTheGrid:
    """*Neutralize poison* can name the body of a member, and revives one whom poison killed in time (#837)."""

    def neutralize(self, session: GameSession, scroll: MagicItemInstance | None = None):
        fields = {"spell_id": "neutralize_poison"} | ({"item_id": scroll.instance_id} if scroll else {})
        open_round(session, TacticalDeclaration(character_id=CLERIC, **fields))
        until_acting(session, CLERIC)
        action = "use_item" if scroll else "cast"
        (option,) = [
            option
            for option in preview_tactical_turn(session, CLERIC).magic
            if option.action == action and option.spell_mode == "neutralize"
        ]
        assert VICTIM in option.targets
        result = act(session, CLERIC, action, spell_mode="neutralize", targets=(VICTIM,), **fields)
        assert result.accepted, result.rejections
        return result

    @pytest.mark.parametrize("from_scroll", [False, True])
    def test_it_revives_a_member_whom_poison_killed(self, from_scroll):
        session = _grid(spells=() if from_scroll else ("neutralize_poison",))
        scroll = _scroll(session, "neutralize_poison") if from_scroll else None
        _kill(session, cause="poison")
        result = self.neutralize(session, scroll)
        assert _cast_codes(result.events, "neutralize_poison") == ["magic.cast.cast"]
        assert not has_condition(session.member(VICTIM), Condition.DEAD)
        # The revived member is on the field again and takes part in it.
        assert VICTIM in session.battle.grid.positions

    @pytest.mark.parametrize(("cause", "rounds_ago"), [("damage", 0), ("poison", 11)])
    def test_a_death_it_cant_undo_leaves_the_cast_without_effect(self, cause, rounds_ago):
        session = _grid(spells=("neutralize_poison",))
        _kill(session, cause=cause)
        record = session.death_records[VICTIM]
        session.death_records[VICTIM] = DeathRecord(round=record.round - rounds_ago, cause=record.cause)
        result = self.neutralize(session)
        assert _cast_codes(result.events, "neutralize_poison") == ["magic.cast.no_effect"]
        assert has_condition(session.member(VICTIM), Condition.DEAD)

    def test_a_cure_that_revives_nobody_still_cant_name_a_body(self):
        session = _grid(spells=("cure_light_wounds",))
        _kill(session, cause="poison")
        open_round(session, TacticalDeclaration(character_id=CLERIC, spell_id="cure_light_wounds"))
        until_acting(session, CLERIC)
        result = cast(session, "cure_light_wounds", "heal", member_id=CLERIC, targets=(VICTIM,))
        assert [rejection.code for rejection in result.rejections] == ["tactical.target.unknown"]
