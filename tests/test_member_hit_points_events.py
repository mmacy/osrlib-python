"""The players see the hit points events about the creatures whose hit points their view states (#787).

The kernel marks every `HitPointsReportedEvent` for the referee. The player's view states each party member's current
and maximum hit points, so `GameSession.execute` gives player visibility to the events about party members and leaves
every other one with the referee: a monster's and an NPC adventurer's. One function, `_states_hit_points`, decides it,
and the view builds its member sheets from the same list.

The tests cover the rule and its agreement with the view, each path that changes a member's hit points, the monsters'
free round that the issue reports, `player_copy` in both of its forms, and what the change leaves alone: the kernel, a
refused command, a listener's own events, and a log that an earlier osrlib saved.
"""

import json
import re
from collections.abc import Iterable, Sequence

import pytest

import positions_fixtures as pf
from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import Character
from osrlib.core.combat import DamageSource, deal_damage
from osrlib.core.effects import ActiveCondition, Condition, has_condition
from osrlib.core.events import (
    DamageDealtEvent,
    DeathEvent,
    Event,
    HealingAppliedEvent,
    HitPointsReportedEvent,
    LevelDrainedEvent,
    Visibility,
)
from osrlib.core.monsters import MonsterInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl._stated_hit_points import _creatures_with_stated_hit_points, _states_hit_points
from osrlib.crawl.commands import (
    AddMember,
    CastSpell,
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    EnterDungeon,
    GrantItem,
    HealMember,
    MoveParty,
    RemoveMember,
    Rest,
    SessionMode,
    SetMemberCondition,
    SpawnMonsters,
    SpawnNpcParty,
    UseItem,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import parse_any_event, player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import MemberView, PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_battle import battle_session, spell_declaration
from test_tactical_attacks import act, armed_session, goblin, stand, toughen
from test_tactical_battle import ALL_RULESETS, FIGHTER, RULESET_IDS

TACTICAL = Ruleset(combat_mode="tactical")
BOTH_MODES = pytest.mark.parametrize("ruleset", [Ruleset(), TACTICAL], ids=["abstract", "tactical"])


def reports(events: Iterable[Event]) -> list[HitPointsReportedEvent]:
    return [event for event in events if isinstance(event, HitPointsReportedEvent)]


def member_ids(session: GameSession) -> set[str]:
    return {member.id for member in session.party.members}


def check_settled(session: GameSession, events: Iterable[Event]) -> list[HitPointsReportedEvent]:
    """Check that each hit points event is a player event exactly when it's about a party member, and return them."""
    found = reports(events)
    members = member_ids(session)
    for event in found:
        expected = Visibility.PLAYER if event.target_id in members else Visibility.REFEREE
        assert event.visibility is expected, event
    return found


def about(events: Iterable[Event], prefix: str) -> list[HitPointsReportedEvent]:
    return [event for event in reports(events) if event.target_id.startswith(prefix)]


def players_events(events: Iterable[Event]) -> list[Event]:
    return [copy for event in events if (copy := player_copy(event)) is not None]


def town_session(seed: int = 3) -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed)


def delve_session(seed: int = 3) -> GameSession:
    session = town_session(seed)
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    return session


def fight(game: GameSession, rounds: int) -> list[Event]:
    """Play rounds of an abstract battle in which every able member strikes, or holds when a strike is refused."""
    events: list[Event] = []
    for _ in range(rounds):
        if game.mode is not SessionMode.BATTLE:
            break
        result = pf.round_(game, *(pf.strike(game, member_id) for member_id in pf.able(game)))
        if not result.accepted:
            result = pf.round_(game)
        assert result.accepted, result.rejections
        events.extend(result.events)
    return events


# ---------------------------------------------------------------------- the rule and the view


def hit_points_stated_in(view: PlayerView) -> set[str]:
    """The ids of the creatures that a player's view gives hit points for, found by walking the whole view."""
    found: set[str] = set()

    def walk(value) -> None:
        if isinstance(value, dict):
            if "current_hp" in value or "max_hp" in value:
                found.add(value["id"])
            for inner in value.values():
                walk(inner)
        elif isinstance(value, (list, tuple)):
            for inner in value:
                walk(inner)

    walk(view.model_dump())
    return found


def crowded_session() -> tuple[GameSession, dict[str, str]]:
    """A session that holds every kind of creature a session can hold, with the id of one of each kind.

    The party has a living member, a dead one, one turned to stone, one asleep, one invisible, and a hireling added
    during play. The open encounter has a group of monsters and a party of NPC adventurers. One character has left the
    party.
    """
    game = pf.session(0, pf.WALK)
    living, dead, stone, asleep, leaver, unseen = (member.id for member in game.party.members)
    assert game.execute(DamageMember(character_id=dead, amount=1_000)).accepted
    assert game.execute(SetMemberCondition(character_id=stone, condition=Condition.PETRIFIED)).accepted
    assert game.execute(SetMemberCondition(character_id=asleep, condition=Condition.ASLEEP)).accepted
    assert game.execute(SetMemberCondition(character_id=unseen, condition=Condition.INVISIBLE)).accepted
    assert game.execute(RemoveMember(character_id=leaver)).accepted
    assert game.execute(AddMember(character=pf.character("Ylva", "fighter"))).accepted
    hireling = game.party.members[-1].id
    assert game.execute(SpawnNpcParty(party_kind="basic", distance_feet=30)).accepted
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
    monster = next(creature for creature in game.monsters.values() if isinstance(creature, MonsterInstance))
    npc = next(iter(game.npcs.values()))
    assert has_condition(game.member(dead), Condition.DEAD), "precondition: a dead member"
    assert has_condition(game.member(stone), Condition.PETRIFIED), "precondition: a petrified member"
    assert isinstance(npc, Character), "precondition: an NPC adventurer is a character, as a member is"
    return game, {
        "living member": living,
        "dead member": dead,
        "petrified member": stone,
        "sleeping member": asleep,
        "invisible member": unseen,
        "hireling added with AddMember": hireling,
        "character who left the party": leaver,
        "monster": monster.id,
        "npc adventurer": npc.id,
        "nobody": "character-9999",
    }


class TestTheRule:
    def test_it_agrees_with_the_view_for_every_kind_of_creature_a_session_holds(self):
        game, kinds = crowded_session()
        stated = hit_points_stated_in(game.view(Visibility.PLAYER))
        # Every creature in the session is asked, beside the one named for each kind.
        for creature_id in {*game.registry(), *kinds.values()}:
            assert _states_hit_points(game, creature_id) == (creature_id in stated), creature_id
        assert {kind for kind, creature_id in kinds.items() if _states_hit_points(game, creature_id)} == {
            "living member",
            "dead member",
            "petrified member",
            "sleeping member",
            "invisible member",
            "hireling added with AddMember",
        }

    def test_the_registry_holds_no_kind_of_creature_the_test_above_leaves_out(self):
        """A session's creatures are its party's members, its monsters, and its NPC adventurers, and nothing else."""
        game, _ = crowded_session()
        assert set(game.registry()) == member_ids(game) | set(game.monsters) | set(game.npcs)
        assert member_ids(game) and game.monsters and game.npcs

    def test_the_view_builds_its_member_sheets_from_the_rules_list(self):
        game, _ = crowded_session()
        view = game.view(Visibility.PLAYER)
        assert [member.id for member in view.party] == [
            creature.id for creature in _creatures_with_stated_hit_points(game)
        ]

    def test_the_member_sheet_is_the_only_model_of_the_players_view_with_hit_points(self):
        """A guard: a hit points field added to another model of the view has to come under the rule too."""
        named = re.compile(r"(^|_)hp($|_)|hit_points")
        definitions = PlayerView.model_json_schema()["$defs"]
        with_hit_points = {
            name: sorted(field for field in definition.get("properties", {}) if named.search(field))
            for name, definition in definitions.items()
        }
        assert {name: fields for name, fields in with_hit_points.items() if fields} == {
            MemberView.__name__: ["current_hp", "max_hp"]
        }
        assert not [field for field in PlayerView.model_fields if named.search(field)]

    def test_a_member_who_leaves_the_party_stops_counting(self):
        game = pf.session(0, pf.WALK)
        leaver = game.party.members[-1].id
        assert _states_hit_points(game, leaver)
        assert game.execute(RemoveMember(character_id=leaver)).accepted
        assert not _states_hit_points(game, leaver)
        assert leaver not in hit_points_stated_in(game.view(Visibility.PLAYER))


# ---------------------------------------------------------------------- battles


class TestAnAbstractBattle:
    def test_a_members_event_goes_to_the_players_and_a_monsters_stays_with_the_referee(self):
        game = pf.battle((pf.HILD, pf.OSRIC), template_id="skeleton", count=4, distance=5)
        events = fight(game, 6)
        found = check_settled(game, events)
        members, monsters = about(found, "character-"), about(found, "monster-")
        assert members and monsters, "precondition: both sides were hurt"
        assert all(event.visibility is Visibility.PLAYER for event in members)
        assert all(event.visibility is Visibility.REFEREE for event in monsters)
        # The log holds the same events with the same visibility.
        assert reports(game.event_log) == found

    def test_each_members_event_states_the_hit_points_the_view_then_states(self):
        game = pf.battle((pf.HILD, pf.OSRIC), template_id="skeleton", count=4, distance=5)
        hurt = False
        for _ in range(6):
            if game.mode is not SessionMode.BATTLE:
                break
            events = fight(game, 1)
            last = {event.target_id: event for event in about(events, "character-")}
            sheets = {member.id: member for member in game.view(Visibility.PLAYER).party}
            for member_id, event in last.items():
                hurt = True
                assert (event.current_hp, event.max_hp) == (sheets[member_id].current_hp, sheets[member_id].max_hp)
        assert hurt, "precondition: a member was hurt"

    def test_an_npc_adventurers_event_stays_with_the_referee(self):
        game = pf.battle((pf.HILD, pf.OSRIC), npc_party=True, distance=5)
        events = fight(game, 8)
        found = check_settled(game, events)
        npcs = [event for event in found if event.target_id in game.npcs]
        assert npcs, "precondition: an NPC adventurer was hurt"
        assert all(isinstance(game.npcs[event.target_id], Character) for event in npcs)
        assert all(event.visibility is Visibility.REFEREE for event in npcs)
        assert all(player_copy(event) is None for event in npcs)
        assert about(found, "character-"), "precondition: a member was hurt in the same battle"

    def test_a_charmed_monsters_event_stays_with_the_referee(self):
        """A charm puts no monster in the party, so the view states no hit points for it."""
        # A second ogre keeps the fight open. Aim a spell at the charmed ogre since an unnamed
        # attack now goes to its uncharmed companion.
        game = battle_session("ogre", count=2, distance=40)
        game.battle.monsters_hold_rounds = 1
        ogre, _ = game.monsters.values()
        ogre.conditions = (*ogre.conditions, ActiveCondition(condition=Condition.CHARMED, effect_id="effect-9001"))
        events = pf.play(game, spell_declaration(game, ogre.id))
        about_the_ogre = [event for event in check_settled(game, events) if event.target_id == ogre.id]
        assert about_the_ogre, "precondition: the ogre was hurt"
        assert all(event.visibility is Visibility.REFEREE for event in about_the_ogre)
        assert ogre.id not in hit_points_stated_in(game.view(Visibility.PLAYER))

    def test_energy_drain_reports_a_members_new_maximum_to_the_players(self):
        game = pf.battle((pf.HILD, pf.OSRIC), template_id="wight", count=2, distance=5)
        events: list[Event] = []
        for _ in range(12):
            if game.mode is not SessionMode.BATTLE or any(isinstance(event, LevelDrainedEvent) for event in events):
                break
            events.extend(pf.play(game))
        drained = next(event for event in events if isinstance(event, LevelDrainedEvent))
        report = events[events.index(drained) + 1]
        assert isinstance(report, HitPointsReportedEvent) and report.target_id == drained.target_id
        assert report.visibility is Visibility.PLAYER
        assert report.max_hp == game.member(drained.target_id).max_hp < 400
        check_settled(game, events)


class TestATacticalBattle:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_members_event_goes_to_the_players_and_a_monsters_stays_with_the_referee(self, ruleset):
        session = armed_session(ruleset, count=2, hold=False)
        for creature in session.registry().values():
            toughen(creature, 40)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session, 0), (6, 1))
        stand(session, goblin(session, 1), (6, 2))
        events: list[Event] = []
        for _ in range(60):
            if session.mode is not SessionMode.TACTICAL:
                break
            if about(events, "character-") and about(events, "monster-"):
                break
            if session.battle.grid.round is None:
                result = session.execute(DeclareTacticalRound())
            else:
                result = None
                if FIGHTER in session.view(Visibility.PLAYER).encounter.tactical.acting:
                    struck = act(session, FIGHTER, targets=(goblin(session, 0),))
                    result = struck if struck.accepted else None
                if result is None:
                    result = session.execute(EndTacticalTurn())
            assert result.accepted, result.rejections
            events.extend(result.events)
        found = check_settled(session, events)
        members, monsters = about(found, "character-"), about(found, "monster-")
        assert members and monsters, "precondition: both sides were hurt"
        assert all(event.visibility is Visibility.PLAYER for event in members)
        assert all(event.visibility is Visibility.REFEREE for event in monsters)


# ---------------------------------------------------------------------- the monsters' free round


AMBUSH = SpawnMonsters(template_id="gnoll", count_fixed=3, distance_feet=5, stance=ReactionResult.ATTACKS)
"""Gnolls that attack at once, so when they surprise the party their free round runs inside this command."""

START_HP, MAX_HP = 5, 8


def ambushed(ruleset: Ruleset, wanted) -> tuple[GameSession, PlayerView, tuple[Event, ...], str]:
    """The first ambush in which the gnolls' free round does to some member what `wanted` describes.

    Returns the session after the command, the player's view before it, the command's events, and the member's id.
    `wanted` takes the damage amounts the member took in the free round, in order.
    """
    for seed in pf.SEEDS:
        game = pf.session(seed, (pf.HILD, pf.OSRIC), ruleset=ruleset)
        for member in game.party.members:
            member.current_hp = START_HP
            member.max_hp = MAX_HP
        before = game.view(Visibility.PLAYER)
        result = game.execute(AMBUSH)
        assert result.accepted, result.rejections
        surprised = {
            event.side: event.surprised for event in result.events if event.code == "encounter.surprise.rolled"
        }
        if surprised != {"party": True, "monsters": False}:
            continue
        for member in game.party.members:
            blows = [
                event.amount
                for event in result.events
                if isinstance(event, DamageDealtEvent) and event.target_id == member.id
            ]
            if wanted(blows):
                return game, before, result.events, member.id
    raise AssertionError("precondition: no seed gave the free round wanted")


def killed_by_the_second_blow(blows: list[int]) -> bool:
    """Two blows: the first leaves the member standing, and the second is for more than the member has left."""
    return len(blows) == 2 and blows[0] < START_HP and blows[1] > START_HP - blows[0]


def killed_by_one_blow_past_zero(blows: list[int]) -> bool:
    return len(blows) == 1 and blows[0] > START_HP


class TestTheMonstersFreeRound:
    """The party is surprised, so the monsters act inside the command that opens the encounter."""

    @BOTH_MODES
    def test_the_players_events_alone_give_the_members_hit_points_before_the_blow_that_kills(self, ruleset):
        game, _, events, member_id = ambushed(ruleset, killed_by_the_second_blow)
        mine = [event for event in players_events(events) if getattr(event, "target_id", None) == member_id]
        blows = [event for event in mine if isinstance(event, DamageDealtEvent)]
        stated = [event for event in mine if isinstance(event, HitPointsReportedEvent)]
        assert [mine.index(blow) + 1 for blow in blows] == [mine.index(report) for report in stated[:2]], (
            "each blow is followed by the member's hit points"
        )
        first, second = stated[0], stated[1]
        assert has_condition(game.member(member_id), Condition.DEAD), "precondition: the member died in the free round"
        # The second blow was for more than the member had, so the damage alone can't give what the member had.
        assert blows[1].amount > first.current_hp and second.current_hp == 0
        # The hit points before the killing blow are the ones the event before it states.
        assert first.current_hp == START_HP - blows[0].amount
        # The first blow left the member above 0, so its event and its damage give the hit points at the start.
        assert first.current_hp + blows[0].amount == START_HP
        assert (first.max_hp, second.max_hp) == (MAX_HP, MAX_HP)
        # Adding the damage back to the view after the command, capped at the maximum, is wrong here.
        after = next(member for member in game.view(Visibility.PLAYER).party if member.id == member_id)
        assert min(after.max_hp, after.current_hp + sum(blow.amount for blow in blows)) != START_HP

    @BOTH_MODES
    def test_one_blow_past_zero_reports_zero_and_the_view_before_the_command_gives_the_start(self, ruleset):
        """The event states the hit points after the blow, so a first blow that kills needs the last ones stated."""
        game, before, events, member_id = ambushed(ruleset, killed_by_one_blow_past_zero)
        mine = [event for event in players_events(events) if getattr(event, "target_id", None) == member_id]
        (blow,) = [event for event in mine if isinstance(event, DamageDealtEvent)]
        report = mine[mine.index(blow) + 1]
        assert isinstance(report, HitPointsReportedEvent)
        assert (report.current_hp, report.max_hp, report.visibility) == (0, MAX_HP, Visibility.PLAYER)
        assert blow.amount > START_HP
        assert next(member for member in before.party if member.id == member_id).current_hp == START_HP
        check_settled(game, events)

    @BOTH_MODES
    def test_following_the_players_events_from_the_view_before_keeps_every_members_hit_points(self, ruleset):
        game, before, events, _ = ambushed(ruleset, killed_by_the_second_blow)
        followed = {member.id: (member.current_hp, member.max_hp) for member in before.party}
        for event in players_events(events):
            if isinstance(event, HitPointsReportedEvent):
                assert event.target_id in followed, "the players get no hit points for anyone but a member"
                followed[event.target_id] = (event.current_hp, event.max_hp)
        after = game.view(Visibility.PLAYER)
        assert followed == {member.id: (member.current_hp, member.max_hp) for member in after.party}


# ---------------------------------------------------------------------- outside a battle


class TestOutsideABattle:
    def test_a_referees_damage_and_healing(self):
        session = delve_session()
        hurt = session.execute(DamageMember(character_id=FIGHTER, amount=2))
        (report,) = check_settled(session, hurt.events)
        assert (report.target_id, report.visibility) == (FIGHTER, Visibility.PLAYER)
        healed = session.execute(HealMember(character_id=FIGHTER, amount=1))
        assert [type(event) for event in healed.events] == [HealingAppliedEvent, HitPointsReportedEvent]
        (report,) = check_settled(session, healed.events)
        assert report.visibility is Visibility.PLAYER
        assert report.current_hp == session.member(FIGHTER).current_hp

    def test_a_hireling_added_during_play_is_a_member(self):
        session = delve_session()
        assert session.execute(AddMember(character=pf.character("Ylva", "fighter"))).accepted
        hireling = session.party.members[-1].id
        hurt = session.execute(DamageMember(character_id=hireling, amount=1))
        (report,) = check_settled(session, hurt.events)
        assert (report.target_id, report.visibility) == (hireling, Visibility.PLAYER)

    def test_a_cure_spell_and_a_potion(self):
        game = pf.session(1, (pf.HILD, pf.TAM), spells={"Tam": ("cure_light_wounds",)})
        hild, tam = pf.named(game, "Hild"), pf.named(game, "Tam")
        assert game.execute(DamageMember(character_id=hild, amount=30)).accepted
        cast = game.execute(CastSpell(character_id=tam, spell_id="cure_light_wounds", mode="heal", targets=(hild,)))
        assert cast.accepted, cast.rejections
        (report,) = check_settled(game, cast.events)
        assert (report.target_id, report.visibility) == (hild, Visibility.PLAYER)
        assert game.execute(GrantItem(character_id=hild, item_id="potion_of_healing")).accepted
        potion = next(
            item.instance_id
            for item in game.member(hild).inventory.items
            if getattr(item, "template_id", None) == "potion_of_healing"
        )
        drunk = game.execute(UseItem(character_id=hild, item_id=potion))
        assert drunk.accepted, drunk.rejections
        (report,) = check_settled(game, drunk.events)
        assert (report.target_id, report.visibility) == (hild, Visibility.PLAYER)
        assert report.current_hp == game.member(hild).current_hp

    def test_a_days_rest_in_town(self):
        session = town_session()
        assert session.execute(DamageMember(character_id=FIGHTER, amount=2)).accepted
        rested = session.execute(Rest(kind="day"))
        assert rested.accepted, rested.rejections
        found = check_settled(session, rested.events)
        healed = [event for event in rested.events if isinstance(event, HealingAppliedEvent) and event.amount]
        assert [event.target_id for event in healed] == [FIGHTER], "precondition: the rest healed the one hurt member"
        report = next(event for event in found if event.target_id == FIGHTER)
        assert report.visibility is Visibility.PLAYER
        assert report.current_hp == session.member(FIGHTER).current_hp

    def test_a_trap(self):
        for seed in range(60):
            session = delve_session(seed)
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
            fell = session.execute(MoveParty(direction=Direction.SOUTH))
            if any(event.code == "exploration.trap.sprung" for event in fell.events):
                break
        else:
            raise AssertionError("precondition: no seed sprang the pit")
        found = check_settled(session, fell.events)
        assert found, "precondition: the fall hurt a member"
        assert all(event.visibility is Visibility.PLAYER for event in found)

    def test_a_death_and_the_dead_members_report(self):
        session = delve_session()
        killed = session.execute(DamageMember(character_id=FIGHTER, amount=1_000))
        assert any(isinstance(event, DeathEvent) for event in killed.events)
        found = check_settled(session, killed.events)
        # The damage reports the hit points, and the death reports them again.
        assert [(event.target_id, event.current_hp, event.visibility) for event in found] == [
            (FIGHTER, 0, Visibility.PLAYER),
            (FIGHTER, 0, Visibility.PLAYER),
        ]
        sheet = next(member for member in session.view(Visibility.PLAYER).party if member.id == FIGHTER)
        assert (sheet.current_hp, "dead" in sheet.conditions) == (0, True)


# ---------------------------------------------------------------------- the players' copy


def hurt_on_both_sides() -> tuple[GameSession, list[Event]]:
    game = pf.battle((pf.HILD, pf.OSRIC), template_id="skeleton", count=4, distance=5)
    events = fight(game, 6)
    assert about(events, "character-") and about(events, "monster-"), "precondition: both sides were hurt"
    return game, events


class TestThePlayersCopy:
    def test_the_copy_of_a_members_event_is_the_event_and_a_monsters_has_none(self):
        _, events = hurt_on_both_sides()
        for event in about(events, "character-"):
            assert player_copy(event) is event, "the event has nothing to blank"
        for event in about(events, "monster-"):
            assert player_copy(event) is None

    def test_the_copy_of_a_serialized_members_event_is_a_record_and_a_monsters_has_none(self):
        _, events = hurt_on_both_sides()
        for event in about(events, "character-"):
            record = json.loads(json.dumps(event.model_dump(mode="json")))
            assert player_copy(record) == {
                "event_type": "hit_points_reported",
                "code": "combat.state.hit_points",
                "visibility": "player",
            }
            assert player_copy(parse_any_event(record)) == event
        for event in about(events, "monster-"):
            assert player_copy(event.model_dump(mode="json")) is None

    def test_there_is_a_copy_for_exactly_the_events_whose_visibility_is_player(self):
        _, events = hurt_on_both_sides()
        for form in (lambda event: event, lambda event: event.model_dump(mode="json")):
            copies = [player_copy(form(event)) for event in events]
            assert [copy is not None for copy in copies] == [event.visibility is Visibility.PLAYER for event in events]

    def test_the_copy_formats_as_the_default_line(self):
        _, events = hurt_on_both_sides()
        event = about(events, "character-")[0]
        assert format_message(player_copy(event)) == (
            f"{event.target_id} is at {event.current_hp}/{event.max_hp} hit points."
        )

    def test_a_saved_and_loaded_log_gives_the_same_copies(self):
        game, _ = hurt_on_both_sides()
        loaded = load_game(json.loads(json.dumps(save_game(game))))
        assert [player_copy(entry) for entry in loaded.event_log] == [player_copy(entry) for entry in game.event_log]
        assert about(loaded.event_log, "character-")
        check_settled(loaded, loaded.event_log)


# ---------------------------------------------------------------------- what the change leaves alone


class Echo:
    """A listener that returns two hit points events of its own for each one it's shown, and nothing otherwise."""

    key = "echo"

    def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
        if state.get("done") or not reports(events):
            return [], state
        member = reports(events)[0].target_id
        return [
            HitPointsReportedEvent(target_id=member, current_hp=1, max_hp=1),
            HitPointsReportedEvent(target_id="monster-0001", current_hp=1, max_hp=1, visibility=Visibility.PLAYER),
        ], {"done": True}


class TestWhatStaysAsItWas:
    def test_the_kernel_marks_a_members_event_for_the_referee(self):
        session = delve_session()
        events = deal_damage(session.member(FIGHTER), 1, source=DamageSource(kind="trap"))
        (report,) = reports(events)
        assert report.visibility is Visibility.REFEREE
        assert HitPointsReportedEvent.model_fields["visibility"].default is Visibility.REFEREE
        assert player_copy(report) is None

    @pytest.mark.parametrize(
        "command",
        [
            DamageMember(character_id="character-9999", amount=2),
            HealMember(character_id="character-9999", amount=2),
        ],
        ids=["damage", "healing"],
    )
    def test_a_refused_command_changes_nothing(self, command):
        session = delve_session()
        before = session_state(session)
        log = list(session.event_log)
        result = session.execute(command)
        assert not result.accepted and result.events == ()
        assert session_state(session) == before
        assert session.event_log == log

    def test_a_refused_command_on_a_dead_member_changes_nothing(self):
        session = delve_session()
        assert session.execute(DamageMember(character_id=FIGHTER, amount=1_000)).accepted
        before = session_state(session)
        result = session.execute(HealMember(character_id=FIGHTER, amount=2))
        assert [rejection.code for rejection in result.rejections] == ["party.member.dead"]
        assert result.events == () and session_state(session) == before

    def test_an_event_a_listener_returns_keeps_the_visibility_the_listener_gave_it(self):
        session = delve_session()
        session.register_listener(Echo())
        result = session.execute(DamageMember(character_id=FIGHTER, amount=1))
        own, about_member, about_monster = reports(result.events)
        assert (own.target_id, own.visibility) == (FIGHTER, Visibility.PLAYER), "the command's own event is settled"
        assert (about_member.target_id, about_member.visibility) == (FIGHTER, Visibility.REFEREE)
        assert (about_monster.target_id, about_monster.visibility) == ("monster-0001", Visibility.PLAYER)
        assert reports(session.event_log) == [own, about_member, about_monster]

    def test_a_log_an_earlier_osrlib_saved_keeps_the_visibility_it_was_saved_with(self):
        session = delve_session()
        assert session.execute(DamageMember(character_id=FIGHTER, amount=1)).accepted
        document = json.loads(json.dumps(save_game(session)))
        saved = [
            entry for entry in document["payload"]["run"]["event_log"] if entry["event_type"] == "hit_points_reported"
        ]
        assert [entry["visibility"] for entry in saved] == ["player"]
        saved[0]["visibility"] = "referee"  # as osrlib 2.27.0 wrote it
        loaded = load_game(document)
        (report,) = reports(loaded.event_log)
        assert (report.target_id, report.visibility) == (FIGHTER, Visibility.REFEREE)
        assert player_copy(report) is None
