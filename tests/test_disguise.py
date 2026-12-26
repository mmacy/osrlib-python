"""A disguised creature shows the players what it appears to be until it dies (#302, #580).

A template that sets `appears_as` shows the players another template's name, family, and categories, while the rules
act on its own. In 2.18.0 a disguise was a template's `display_name` and `family_id` alone, and the player view still
showed the creature's own `categories`, so a doppelganger seen as a goblin showed no `"person"`, and a wight seen as a
bandit showed `"undead"`, which a client reads to offer *turn undead*.

The tests compare two worlds: one with the real creature, one with the disguised one, the same seed and commands.
They can't share a dice stream once the fight starts, because the disguised creature's own Hit Dice roll its hit
points when it spawns, so they compare what the players are shown before they act: the whole player view in the
encounter and in the battle, lit and in the dark, before and after a save and a load, and the candidate judgements
of every member's attack and spells at every creature. What the players see happen once they act, such as a charm
that doesn't take or a turning that does, can give the creature away, as it can at a table. So can how a creature
behaves, which a disguise doesn't hide: a zombie disguised as a goblin still attacks on sight, so its encounter opens
with a stance real goblins would roll for. The pairs here behave alike.
"""

import json
from pathlib import Path

import pytest

import positions_fixtures as pf
from osrlib.core.effects import kill
from osrlib.core.events import ConditionGainedEvent, Visibility
from osrlib.core.monsters import MonsterTemplate
from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
    TurnUndead,
)
from osrlib.crawl.events import MonsterDefeatedEvent, MonsterRevealedEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from pair_worlds import player_view

MONSTERS = load_monsters()

DOPPELGANGER = MonsterTemplate.model_validate(
    {**MONSTERS.get("doppelganger").model_dump(), "id": "goblin_doppelganger", "appears_as": "goblin"}
)
"""A doppelganger the players see as a goblin. It keeps its own name, family, and categories."""

WIGHT = MonsterTemplate.model_validate(
    {**MONSTERS.get("wight").model_dump(), "id": "pale_bandit", "appears_as": "bandit"}
)
"""A wight the players see as a bandit."""

GHOULISH = MonsterTemplate.model_validate(
    {
        **MONSTERS.get("goblin").model_dump(),
        "id": "ghoulish",
        "family_id": "ghoulish",
        "display_name": "ghoulish",
        "display_name_plural": "ghoulishes",
        "categories": ("undead",),
        "appears_as": "goblin",
    }
)
"""An undead creature of 1 Hit Die the players see as a goblin, which a cleric's turning destroys."""

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
SPELLS = {"Wren": ("sleep", "charm_person"), "Tam": ()}
LEVELS = {"Tam": 3}


def adventure(*templates: MonsterTemplate) -> Adventure:
    base = pf.corridor()
    return Adventure.model_validate({**base.model_dump(), "monsters": tuple(t.model_dump() for t in templates)})


ADVENTURE = adventure(DOPPELGANGER, WIGHT, GHOULISH)


def world(template_id: str, *, seed: int = 1, light: bool = True, engage: bool = True, count: int = 2, levels=LEVELS):
    """The party in the corridor with `count` of `template_id` spawned 20' away, aware of each other."""
    game = pf.session(seed, ROSTER, spells=SPELLS, levels=levels, light=light, adventure=ADVENTURE)
    spawned = game.execute(
        SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=20, aware=True, party_aware=True)
    )
    assert spawned.accepted, spawned.rejections
    if engage and game.mode is SessionMode.ENCOUNTER:
        assert game.execute(EngageBattle()).accepted
    return game


def group_view(game: GameSession):
    return game.view(Visibility.PLAYER).encounter.groups[0]


def judgements(game: GameSession) -> list[dict]:
    """The candidate judgements of every member's attack, spells, and turning at every creature of the encounter."""
    view = game.view(Visibility.PLAYER)
    if view.encounter is None or not view.encounter.in_battle:
        return []
    creatures = tuple(member.id for group in view.encounter.groups for member in group.members)
    group_ids = tuple(group.id for group in view.encounter.groups)
    asked = []
    for member_id in view.encounter.declarers:
        asked.append(
            BattleCandidate(
                declaration=BattleDeclaration(character_id=member_id, action="attack", move="close"),
                target_field="target_group_id",
                target_ids=group_ids,
            )
        )
        for spell_id, mode in (("sleep", "single_4_plus"), ("charm_person", "charm"), ("hold_person_mu", "individual")):
            asked.append(
                BattleCandidate(
                    declaration=BattleDeclaration(
                        character_id=member_id, action="cast", spell_id=spell_id, spell_mode=mode
                    ),
                    target_field="targets",
                    target_ids=creatures,
                )
            )
    preview = preview_battle_round(game, [], asked)
    return [judgement.model_dump(mode="json") for judgement in preview.candidates]


@pytest.mark.parametrize(("real", "disguised"), [("goblin", "goblin_doppelganger"), ("bandit", "pale_bandit")])
@pytest.mark.parametrize("light", [True, False])
@pytest.mark.parametrize("engage", [True, False])
def test_the_players_see_a_disguised_creature_as_what_it_appears_to_be(real, disguised, light, engage):
    plain, masked = world(real, light=light, engage=engage), world(disguised, light=light, engage=engage)

    assert player_view(masked) == player_view(plain)
    assert judgements(masked) == judgements(plain)
    plain, masked = load_game(save_game(plain)), load_game(save_game(masked))
    assert player_view(masked) == player_view(plain)
    assert judgements(masked) == judgements(plain)


def test_the_view_shows_the_apparent_categories():
    """The doppelganger is a goblin to the players, a person, and a wight disguised as a bandit isn't undead."""
    doppelganger, wight = group_view(world("goblin_doppelganger")), group_view(world("pale_bandit"))

    assert (doppelganger.label, doppelganger.family_id, doppelganger.categories) == ("goblin", "goblin", ("person",))
    assert (wight.label, wight.family_id, wight.categories) == ("bandit", "bandit", ("person",))


def test_a_turning_still_acts_on_the_true_creature():
    """The cleric is offered the same turning either way, and only the wight under the disguise is reached.

    The players learn from the result that the "bandit" was undead, as they would at a table.
    """
    reached = {}
    for template_id in ("bandit", "pale_bandit"):
        game = world(template_id, engage=False)
        tam = pf.named(game, "Tam")
        assert game.view(Visibility.PLAYER).encounter.turn_undead_rejections[tam] == ()
        result = game.execute(TurnUndead(character_id=tam))
        assert result.accepted, result.rejections
        (turning,) = [copy for copy in player_events_of(result) if copy.event_type == "undead_turned"]
        reached[template_id] = [(outcome.family_id, outcome.outcome != "unaffected") for outcome in turning.types]
    assert reached == {"bandit": [("bandit", False)], "pale_bandit": [("bandit", True)]}


@pytest.mark.parametrize("engage", [False, True])
def test_a_turning_that_destroys_disguised_undead_names_them_as_they_appeared(engage):
    """Every event before the reveal shows the disguise, the turning's outcome among them, as the
    `MonsterRevealedEvent` docstring says. The reveal names the true family after it. A 5th-level cleric destroys
    undead of 1 Hit Die."""
    game = world("ghoulish", engage=engage, levels={"Tam": 5})
    tam = pf.named(game, "Tam")
    if engage:
        result = game.execute(
            ResolveBattleRound(
                declarations=tuple(
                    BattleDeclaration(character_id=member.id, action="turn_undead" if member.id == tam else "hold")
                    for member in game.party.living_members()
                )
            )
        )
    else:
        result = game.execute(TurnUndead(character_id=tam))
    assert result.accepted, result.rejections

    copies = player_events_of(result)
    (turning,) = [copy for copy in copies if copy.event_type == "undead_turned"]
    assert [(outcome.family_id, outcome.outcome) for outcome in turning.types] == [("goblin", "destroy")]
    first_reveal = next(index for index, copy in enumerate(copies) if isinstance(copy, MonsterRevealedEvent))
    assert copies.index(turning) < first_reveal
    before = [copy for copy in copies[:first_reveal] if getattr(copy, "family_id", None) is not None]
    assert {copy.family_id for copy in before} <= {"goblin"}
    assert {copy.family_id for copy in copies if isinstance(copy, MonsterRevealedEvent)} == {"ghoulish"}


def test_the_disguise_ends_when_the_creature_dies():
    """The SRD's Doppelgänger page: "Reversion: If killed, reverts to its original form." """
    game = world("goblin_doppelganger", count=1)
    pf.hold_monsters(game)
    monster_id = game.encounter.groups[0].monster_ids[0]
    game.combatant(monster_id).current_hp = 1
    hild = pf.named(game, "Hild")
    for _ in range(30):
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="attack", target_group_id="group-0001", move="close")
            if member.id == hild
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )
        result = game.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, result.rejections
        if any(isinstance(event, MonsterRevealedEvent) for event in result.events):
            break
    else:
        raise AssertionError("precondition: Hild killed the doppelganger")

    events = list(result.events)
    (reveal,) = [event for event in events if isinstance(event, MonsterRevealedEvent)]
    death = next(
        index
        for index, event in enumerate(events)
        if isinstance(event, ConditionGainedEvent) and event.target_id == monster_id and event.condition == "dead"
    )
    assert events.index(reveal) == death + 1, "the reveal comes right after the death"
    assert (reveal.monster_id, reveal.family_id, reveal.apparent_family_id, reveal.display_name) == (
        monster_id,
        "doppelganger",
        "goblin",
        "doppelgänger",
    )
    assert player_copy(reveal) is reveal
    assert format_message(reveal) == f"{monster_id} dies and reverts to its true form: doppelgänger."
    defeated = [event for event in events if isinstance(event, MonsterDefeatedEvent)]
    assert [event.family_id for event in defeated] == ["doppelganger"]
    assert events.index(defeated[0]) > events.index(reveal)
    assert game.combatant(monster_id).disguise_ended
    restored = load_game(save_game(game))
    assert restored.combatant(monster_id).disguise_ended


def test_a_dead_member_of_a_disguised_group_shows_its_own_family():
    """Two doppelgangers seen as goblins: once one dies, the group's members show two families."""
    game = world("goblin_doppelganger", count=2)
    first = game.encounter.groups[0].monster_ids[0]
    kill(game.combatant(first))
    view = group_view(game)

    assert (view.label, view.family_id, view.categories) == ("goblin", None, ())


def test_a_disguise_that_names_nothing_is_refused_when_the_adventure_loads():
    cases = {
        "nothing": {"appears_as": "no_such_monster"},
        "itself": {"appears_as": "goblin_doppelganger"},
        "a disguise": {"appears_as": "pale_bandit"},
    }
    for update in cases.values():
        broken = MonsterTemplate.model_validate({**DOPPELGANGER.model_dump(), **update})
        document = adventure(broken, WIGHT)
        with pytest.raises(ContentValidationError, match="appears as"):
            validate_adventure(document, load_monsters(), load_equipment())
        with pytest.raises(ContentValidationError, match="appears as"):
            pf.session(1, ROSTER, adventure=document)


def test_a_disguise_written_with_names_alone_shows_what_it_did():
    """A template that sets `display_name` and `family_id` and no `appears_as` still shows its own categories."""
    old_style = MonsterTemplate.model_validate(
        {**MONSTERS.get("doppelganger").model_dump(), "id": "visitor", "display_name": "goblin", "family_id": "goblin"}
    )
    game = pf.session(1, ROSTER, adventure=adventure(old_style), light=True)
    assert game.execute(SpawnMonsters(template_id="visitor", count_fixed=1, distance_feet=20)).accepted
    view = group_view(game)

    assert (view.label, view.family_id, view.categories) == ("goblin", "goblin", ())


def test_the_rules_read_the_true_categories():
    """*Charm person* takes a real goblin, a person, and has no effect on the doppelganger, which isn't one."""
    outcomes = {}
    for template_id in ("goblin", "goblin_doppelganger"):
        game = world(template_id, count=1)
        pf.hold_monsters(game)
        wren = pf.named(game, "Wren")
        target = game.encounter.groups[0].monster_ids[0]
        declarations = tuple(
            BattleDeclaration(
                character_id=wren, action="cast", spell_id="charm_person", spell_mode="charm", targets=(target,)
            )
            if member.id == wren
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )
        result = game.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, result.rejections
        outcomes[template_id] = [event.code for event in player_events_of(result)]
    assert "magic.cast.no_effect" in outcomes["goblin_doppelganger"]


def player_events_of(result):
    copies = (player_copy(event) for event in result.events)
    return [copy for copy in copies if copy is not None]


SAVE_2_18_0 = Path(__file__).parent / "saves" / "goblin_battle_2.18.0.json"
"""A battle against two goblins, saved by the source of osrlib 2.18.0, whose monsters have no `disguise_ended`."""


def test_a_save_from_2_18_0_loads_with_no_disguise_ended():
    game = load_game(json.loads(SAVE_2_18_0.read_text(encoding="utf-8")))

    assert [game.combatant(monster_id).disguise_ended for monster_id in game.encounter.groups[0].monster_ids] == [
        False,
        False,
    ]
    assert group_view(game).family_id == "goblin"


@pytest.mark.parametrize(
    ("appears_as", "message"),
    [
        ("no_such_monster", "appears as unknown monster 'no_such_monster'"),
        ("goblin_doppelganger", "appears as itself"),
        ("pale_bandit", "appears as 'pale_bandit', which is disguised as 'bandit' itself"),
    ],
)
def test_a_save_whose_monster_breaks_the_disguise_rules_is_refused(appears_as, message):
    """The template stored in a saved monster is checked as the adventure's templates are."""
    document = save_game(world("goblin_doppelganger", count=1))
    document["payload"]["adventure_state"]["monsters"]["monster-0001"]["template"]["appears_as"] = appears_as

    with pytest.raises(ContentValidationError, match=message):
        load_game(document)


def test_a_save_whose_monsters_keep_the_disguise_rules_loads():
    game = world("goblin_doppelganger", count=1)

    assert group_view(load_game(save_game(game))).family_id == "goblin"
