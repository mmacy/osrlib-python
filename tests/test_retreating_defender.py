"""Acceptance tests for the attack on a retreating defender, and its marker on the attack event (#437).

The OSE SRD's Combat page says of a retreat: "This round: the retreating combatant may not attack; the opponent gains a
+2 bonus to all attacks against the retreating combatant and ignores any AC bonus due to the combatant's shield (if
applicable)." osrlib reads a monster group that runs as a retreating combatant, whether it failed morale or its living
monsters are all turned or afraid. A member who stood within 5' of the group when the round was accepted still strikes
it after it runs, with the +2.

When the group wins initiative, it runs in the monsters' half of the round, and the member's attack resolves in the
party's half after it. The session reports events in the order it resolves them, so the attack's `AttackRolledEvent`
arrives after the group's `GroupMovedEvent`. `AttackRolledEvent.defender_retreating` tells a client that the attack
was made on a retreating defender, so it can word the blow as one struck as the group turned to run (#437).

Every member here has ability scores of 10, so an ordinary melee attack's `modifier` is 0 and an attack on a retreating
defender's is 2.
"""

import pytest

from crawl_fixtures import build_barrow_adventure
from osrlib.core.combat import melee_modifier_for
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell, SpellTemplate, memorize_spells
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.events import GroupMovedEvent, MemberMovedEvent, MonsterFledEvent
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_spells
from positions_fixtures import (
    HILD,
    TAM,
    attach,
    attacks_by,
    battle,
    character,
    corridor,
    declare,
    group_id,
    monster_attacks,
    named,
    play,
    strike,
)

RETREAT_BONUS = 2


def _smite() -> SpellTemplate:
    """An adventure's own cleric spell whose normal form is the touch attack of *cause light wounds*.

    The built-in touch spells are all reversed forms, and neither a scroll nor an NPC adventurer casts a reversed form.
    """
    document = load_spells().get("cure_light_wounds").model_dump()
    reversed_form = document["reversed_form"]
    return SpellTemplate.model_validate(
        {**document, "id": "smite", "name": "Smite", "modes": reversed_form["modes"], "reversed_form": None}
    )


SMITE_ADVENTURE = Adventure.model_validate({**corridor().model_dump(), "spells": [_smite().model_dump()]})
"""The positions corridor, with `smite` bundled."""

CONFUSED_STRIKES_ITS_FOES = EffectDefinition(
    kind="confusion",
    condition=Condition.CONFUSED,
    permanent=True,
    params={
        "behaviour_dice": "1d6",
        "behaviour_table": ("1-6:attack_caster_group",),
        "resave_category": "spells",
        "resave_hd_min_count": 99,
    },
)
"""A confusion whose every behaviour roll attacks the nearest group, and which never lets its victim re-save."""


def frighten(game: GameSession) -> None:
    """Make every monster of the first group afraid, so the group runs."""
    for index, monster_id in enumerate(game.encounter.groups[0].monster_ids):
        game.combatant(monster_id).conditions = (
            ActiveCondition(condition=Condition.AFRAID, effect_id=f"effect-990{index}"),
        )


class TestAGroupThatRunsIsARetreatingDefender:
    """A group whose living monsters are all turned or afraid runs, and an attack on it gets the retreat's +2."""

    @pytest.mark.parametrize("condition", [Condition.AFRAID, Condition.TURNED], ids=["afraid", "turned"])
    def test_a_member_within_5_feet_strikes_the_running_group_with_the_bonus(self, condition):
        game = battle(distance=5)
        group = game.encounter.groups[0]
        for index, monster_id in enumerate(group.monster_ids):
            game.combatant(monster_id).conditions = (
                ActiveCondition(condition=condition, effect_id=f"effect-990{index}"),
            )
        hild = named(game, HILD[0])

        events = play(game, strike(game, hild))

        assert any(isinstance(event, GroupMovedEvent) for event in events), "precondition: the group ran"
        (attack,) = attacks_by(events, hild)
        assert isinstance(attack, AttackRolledEvent)
        assert attack.modifier == RETREAT_BONUS
        assert attack.defender_retreating is True

    @pytest.mark.parametrize("runs", [True, False], ids=["afraid", "standing"])
    def test_a_touch_spell_on_the_running_group_gets_the_bonus(self, runs):
        """A cleric in the front rank casts the reversed *cure light wounds* at a goblin 5' away."""
        game = battle(roster=(TAM, HILD), distance=5, spells={TAM[0]: ("cure_light_wounds",)})
        group = game.encounter.groups[0]
        if runs:
            frighten(game)
        tam = named(game, TAM[0])
        cast = declare(
            tam, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(group.monster_ids[0],)
        )

        events = play(game, cast)

        (touch,) = attacks_by(events, tam)
        assert touch.attack_name == "cure_light_wounds"
        assert touch.defender_retreating is runs
        assert touch.modifier == (RETREAT_BONUS if runs else 0)

    @pytest.mark.parametrize("runs", [True, False], ids=["afraid", "standing"])
    @pytest.mark.parametrize("item_id", ["oil_flask", "holy_water"])
    def test_a_thrown_flask_at_the_running_group_gets_the_bonus(self, item_id, runs):
        """Hild throws a flask at goblins 20' away, and the party acts before they run (seed 0)."""
        game = battle(distance=20)
        hild = named(game, HILD[0])
        assert game.execute(GrantItem(character_id=hild, item_id=item_id)).accepted
        if runs:
            frighten(game)

        events = play(game, declare(hild, "use_item", item_id=item_id, target_group_id=group_id(game)))

        (throw,) = attacks_by(events, hild)
        assert throw.defender_retreating is runs
        assert throw.modifier == (RETREAT_BONUS if runs else 0)

    @pytest.mark.parametrize("runs", [True, False], ids=["afraid", "standing"])
    def test_a_confused_members_blow_at_the_running_group_gets_the_bonus(self, runs):
        """Hild, confused, attacks the goblins 5' away with her sword before they run (seed 0)."""
        game = battle(distance=5)
        hild = named(game, HILD[0])
        attach(game, CONFUSED_STRIKES_ITS_FOES, hild)
        if runs:
            frighten(game)

        events = play(game)

        (blow,) = attacks_by(events, hild)
        assert blow.attack_name == "Sword"
        assert blow.defender_retreating is runs
        assert blow.modifier == (RETREAT_BONUS if runs else 0)

    @pytest.mark.parametrize("runs", [True, False], ids=["afraid", "standing"])
    def test_a_scrolls_touch_attack_on_the_running_group_gets_the_bonus(self, runs):
        """Tam reads an adventure's touch spell off a scroll at a goblin 5' away. Reading needs light."""
        game = battle(roster=(TAM, HILD), distance=5, adventure=SMITE_ADVENTURE, light=True)
        tam = named(game, TAM[0])
        scroll = MagicItemInstance(
            instance_id="magic-item-9001",
            template_id="spell_scroll_1",
            state={"spell_list": "cleric", "spells": ("smite",)},
            identified=True,
        )
        game.member(tam).inventory.items.append(scroll)
        goblin_id = game.encounter.groups[0].monster_ids[0]
        if runs:
            frighten(game)
        read = declare(
            tam,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="smite",
            spell_mode="harm",
            targets=(goblin_id,),
            target_group_id=group_id(game),
        )

        events = play(game, read)

        (touch,) = attacks_by(events, tam)
        assert touch.attack_name == "smite"
        assert touch.defender_retreating is runs
        assert touch.modifier == (RETREAT_BONUS if runs else 0)


# ---------------------------------------------------------------------- the issue's battle


ISSUE_SEED = 13
"""The issue's seed. The goblins fail morale at the start of round 2 and run before the fighters' attacks."""


def barrow_battle() -> GameSession:
    """The issue's steps: four fighters in the barrow, two goblins spawned 30' away, and the battle engaged.

    The fighters wear leather, so their 30' close reaches the goblins in round 1.
    """
    members = [character(name, "fighter", level=1, hp=8) for name in ("Flarg", "Brann", "Corwin", "Dagny")]
    game = GameSession.new(Party(members=members), build_barrow_adventure(), seed=ISSUE_SEED)
    for member in game.party.members:
        for item_id in ("leather", "shield", "sword"):
            assert game.execute(GrantItem(character_id=member.id, item_id=item_id)).accepted
            assert game.execute(EquipItem(character_id=member.id, item_id=item_id)).accepted
    assert game.execute(EnterDungeon(dungeon_id="barrow")).accepted
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
    assert game.execute(EngageBattle()).accepted
    assert game.mode is SessionMode.BATTLE, "precondition: the battle opened"
    return game


def front_attack_round(game: GameSession) -> list:
    """The front fighters attack the goblins with a close, and the other two hold."""
    group_id = game.encounter.groups[0].id
    first, second, *rest = game.party.members
    declarations = [
        BattleDeclaration(character_id=member.id, action="attack", move="close", target_group_id=group_id)
        for member in (first, second)
    ] + [BattleDeclaration(character_id=member.id, action="hold") for member in rest]
    result = game.execute(ResolveBattleRound(declarations=tuple(declarations)))
    assert result.accepted, [(rejection.code, dict(rejection.params)) for rejection in result.rejections]
    return list(result.events)


def party_attacks(game: GameSession, events) -> list[AttackRolledEvent]:
    party = {member.id for member in game.party.members}
    return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id in party]


class TestTheIssuesBattle:
    """The issue's steps and seed: the goblins break in round 2 and run 70' before the fighters strike them."""

    def test_the_attacks_on_the_goblins_that_ran_are_marked_retreating(self):
        game = barrow_battle()
        first_round = front_attack_round(game)
        second_round = front_attack_round(game)

        ordinary = party_attacks(game, first_round)
        assert ordinary, "precondition: the fighters struck in round 1"
        assert all(not attack.defender_retreating and attack.modifier == 0 for attack in ordinary)

        fled = next(index for index, event in enumerate(second_round) if isinstance(event, MonsterFledEvent))
        moved = next(index for index, event in enumerate(second_round) if isinstance(event, GroupMovedEvent))
        assert second_round[moved].distance_feet == 70, "precondition: the goblins ran 70'"
        on_runners = party_attacks(game, second_round)
        assert len(on_runners) == 2, "precondition: both front fighters struck the goblins after they ran"
        assert fled < moved < min(second_round.index(attack) for attack in on_runners)
        for attack in on_runners:
            assert attack.defender_retreating is True
            assert attack.modifier == RETREAT_BONUS
            assert attack.visibility is Visibility.PLAYER

    def test_an_event_from_2_13_0_validates_with_the_field_false(self):
        game = barrow_battle()
        (attack, *_) = party_attacks(game, front_attack_round(game))
        recorded = attack.model_dump(mode="json")
        del recorded["defender_retreating"]

        assert AttackRolledEvent.model_validate(recorded).defender_retreating is False


# ---------------------------------------------------------------------- a member who retreats


class TestAMemberWhoRetreats:
    """Every attack on a member who declared a retreat that round is marked, and an attack on anyone else isn't."""

    @pytest.mark.parametrize(
        "battle_args",
        [
            pytest.param({"count": 4, "first_seed": 20}, id="monsters"),
            pytest.param({"npc_party": True, "first_seed": 16}, id="npc_adventurers"),
        ],
    )
    def test_the_attack_on_the_retreating_member_is_marked(self, battle_args):
        game = battle(distance=5, **battle_args)
        hild = named(game, HILD[0])

        events = play(game, declare(hild, "move", move="retreat"))

        attacks = monster_attacks(game, events)
        on_hild = [attack for attack in attacks if attack.defender_id == hild]
        on_others = [attack for attack in attacks if attack.defender_id != hild]
        assert on_hild and on_others, "precondition: the other side struck Hild and another member"
        assert all(attack.defender_retreating for attack in on_hild)
        assert not any(attack.defender_retreating for attack in on_others)

    def test_an_npc_adventurers_touch_spell_on_the_retreating_member_is_marked(self):
        """An NPC cleric of 3rd level touches Hild with the adventure's `smite` before Hild moves off (seed 26)."""
        game = battle(distance=5, npc_party=True, adventure=SMITE_ADVENTURE, first_seed=26)
        group = game.encounter.groups[0]
        npcs = [game.combatant(npc_id) for npc_id in group.monster_ids]
        cleric = max((npc for npc in npcs if npc.class_id == "cleric"), key=lambda npc: npc.level)
        assert cleric.level >= 2, "precondition: a cleric with a 1st-level slot"
        assert memorize_spells(
            cleric, cleric.definition, game.effective_spells, [MemorizedSpell(spell_id="smite")]
        ).accepted
        hild = named(game, HILD[0])
        game.action_policies[group.id] = _CastSmiteAt(cleric.id, hild)

        events = play(game, declare(hild, "move", move="retreat"))

        (touch,) = [attack for attack in monster_attacks(game, events) if attack.attacker_id == cleric.id]
        assert (touch.attack_name, touch.defender_id) == ("smite", hild)
        assert touch.defender_retreating is True
        assert touch.modifier == melee_modifier_for(cleric) + RETREAT_BONUS


class _CastSmiteAt:
    """A policy in which one NPC casts `smite` at one member and the others do nothing."""

    def __init__(self, npc_id: str, target_id: str):
        self.npc_id, self.target_id = npc_id, target_id

    def choose(self, session, group, stream):
        return [
            MonsterAction(
                monster_id=self.npc_id, kind="npc_cast", target_id=self.target_id, spell_id="smite", spell_mode="harm"
            )
        ]


INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)

MONSTERS_STRIKE_HILD_AND_OSRIC_SEED = 20
"""A seed on which four goblins 5' away strike both Hild, who retreats, and another member in the first round."""


class TestTheMarkerRevealsNothingNew:
    """The field says only that the defender was retreating, which the players already know."""

    def _retreat_round(self, *, invisible: bool) -> tuple[GameSession, str, list]:
        game = battle(distance=5, count=4, first_seed=MONSTERS_STRIKE_HILD_AND_OSRIC_SEED)
        if invisible:
            for monster_id in game.encounter.groups[0].monster_ids:
                attach(game, INVISIBLE, monster_id)
                assert has_condition(game.combatant(monster_id), Condition.INVISIBLE), "precondition: unseen goblins"
        hild = named(game, HILD[0])
        return game, hild, play(game, declare(hild, "move", move="retreat"))

    def test_an_invisible_attacker_changes_nothing_the_field_says(self):
        """The marker follows the defender's declared retreat alone, whether or not the players can see the attacker."""
        game, hild, events = self._retreat_round(invisible=True)
        _, _, seen_events = self._retreat_round(invisible=False)
        player_events = [event for event in events if event.visibility is Visibility.PLAYER]

        attacks = monster_attacks(game, player_events)
        assert {attack.defender_id == hild for attack in attacks} == {True, False}, "precondition: both kinds struck"
        # The players declared Hild's retreat, and the same stream shows Hild's move.
        assert any(isinstance(event, MemberMovedEvent) and event.character_id == hild for event in player_events)
        assert all(attack.defender_retreating is (attack.defender_id == hild) for attack in attacks)
        # The field is the same as when the players can see the goblins: it says nothing about the attacker.
        marked = [(attack.defender_id, attack.defender_retreating) for attack in attacks]
        seen = [(attack.defender_id, attack.defender_retreating) for attack in monster_attacks(game, seen_events)]
        assert marked == seen
