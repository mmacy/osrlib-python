"""What a monster template tells the players, and when (#817, #819).

The contract these tests hold:

- An adventure's own template never shows the players its `intro`, on any surface: the view, the players' copy of an
  event, and an event's message. They read its `player_intro`, or nothing when the author wrote none.
- A built-in template shows its `player_intro`, or its `intro` when it has none.
- A group whose label isn't one of the names of the creature the text describes has no text, so a label that disguises
  bandits as pilgrims isn't undone.
- Every built-in template with the `person` category has a `player_intro`, in osrlib's words, that names no class,
  level, or rule.
- A template without a `player_intro` serializes as it did before the field existed, and documents and saves from
  before it load.
"""

import json
import re
from pathlib import Path

import pytest

import positions_fixtures as pf
from osrlib.core.character import party_to_document
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.core.monsters import MonsterTemplate, spawn_monster
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MAGIC_STREAM
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry, ReactionResult
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
    SpawnNpcParty,
)
from osrlib.crawl.dungeon import WanderingSpec
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.events import EncounterGroupJoinedEvent, EncounterStartedEvent, player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

MONSTERS = load_monsters()
SECRET = "The bandits' bookkeeper, a hedge-wizard who passes for a clerk."
SEEN = "A stooped clerk with ink on both cuffs."
BANDITS = MONSTERS.get("bandit").player_intro
OVERRIDES = Path(__file__).parents[1] / "tools" / "srd_compile" / "overrides" / "monsters.json"
SAVE_2_18_0 = Path(__file__).parent / "saves" / "goblin_battle_2.18.0.json"
"""A battle against two goblins, saved by osrlib 2.18.0, whose copies of the template have no `player_intro`."""


def template(base: str, **changes) -> MonsterTemplate:
    """A template made as an author makes one: a copy of a built-in document with `changes`."""
    return MonsterTemplate.model_validate({**MONSTERS.get(base).model_dump(), **changes})


def clerk(**changes) -> MonsterTemplate:
    """An adventure's own template, copied from the goblin, whose `intro` is a secret."""
    fields = {"id": "clerk", "name": "Clerk", "display_name": "clerk", "display_name_plural": "", "family_id": "clerk"}
    return template("goblin", **{**fields, "intro": SECRET, "player_intro": "", **changes})


def adventure(*monsters: MonsterTemplate) -> Adventure:
    return Adventure.model_validate({**pf.corridor().model_dump(), "monsters": [m.model_dump() for m in monsters]})


def new_game(*monsters: MonsterTemplate, ruleset: Ruleset | None = None) -> GameSession:
    return pf.session(1, (pf.HILD, pf.WREN, pf.TAM), light=True, adventure=adventure(*monsters), ruleset=ruleset)


def spawn(game: GameSession, template_id: str, count: int = 2):
    result = game.execute(
        SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=30, aware=True, party_aware=True)
    )
    assert result.accepted, result.rejections
    return result.events


def meet(game: GameSession, instances: list, label: str):
    """Open an encounter with `instances` under a label of the caller's own."""
    return start_encounter(
        game,
        groups=[(label, instances)],
        kind="spawned",
        distance_feet=30,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.INDIFFERENT,
    )


def intros(game: GameSession) -> list[str]:
    return [group.intro for group in game.view(Visibility.PLAYER).encounter.groups]


def one(events, event_class):
    (event,) = [event for event in events if isinstance(event, event_class)]
    return event


def player_text(game: GameSession) -> str:
    """Everything the players are shown: the view, their copy of every event so far, and each event's message."""
    copies = [copy for event in game.event_log if (copy := player_copy(event)) is not None]
    shown = [game.view(Visibility.PLAYER).model_dump_json(), *(copy.model_dump_json() for copy in copies)]
    return "\n".join([*shown, *(format_message(copy) for copy in copies)])


# ---------------------------------------------------------------------- an adventure's own template


@pytest.mark.parametrize("text", ["", SEEN])
def test_a_bundled_template_shows_the_players_only_its_player_text(text):
    game = new_game(clerk(player_intro=text))
    started = one(spawn(game, "clerk"), EncounterStartedEvent)
    joined = one(spawn(game, "clerk", 1), EncounterGroupJoinedEvent)
    assert started.group_intros == player_copy(started).group_intros == (text,)
    assert joined.intro == player_copy(joined).intro == text
    assert intros(game) == [text, text]
    assert SECRET not in player_text(game)
    restored = load_game(save_game(game))
    assert intros(restored) == [text, text]
    # The referee still reads the author's text.
    (bundled,) = game.view(Visibility.REFEREE).adventure.monsters
    assert bundled.intro == SECRET


@pytest.mark.parametrize("combat_mode", ["abstract", "tactical"])
def test_a_battle_never_shows_the_players_a_bundled_templates_intro(combat_mode):
    game = new_game(clerk(), ruleset=Ruleset(combat_mode=combat_mode))
    spawn(game, "clerk")
    if game.mode is SessionMode.ENCOUNTER:
        assert game.execute(EngageBattle()).accepted
    assert (game.battle.grid is not None) is (combat_mode == "tactical")
    spawn(game, "clerk", 1)
    groups = game.view(Visibility.PLAYER).encounter.groups
    assert [group.intro for group in groups] == ["", ""]
    if combat_mode == "abstract":
        declarers = game.view(Visibility.PLAYER).encounter.declarers
        stand = tuple(BattleDeclaration(character_id=member, action="hold") for member in declarers)
        assert game.execute(ResolveBattleRound(declarations=stand)).accepted
    else:
        assert game.view(Visibility.PLAYER).encounter.tactical is not None
    assert SECRET not in player_text(game)


def test_an_adventure_cant_reuse_a_built_in_id():
    reused = adventure(clerk(id="goblin"))
    with pytest.raises(ContentValidationError, match="'goblin' collides with the catalog"):
        validate_adventure(reused, MONSTERS, load_equipment())
    with pytest.raises(ContentValidationError, match="'goblin' collides with the catalog"):
        GameSession.new(new_game().party, reused, seed=1)


def test_a_template_your_code_changed_under_a_built_in_id_never_shows_its_intro():
    """`spawn_monster` takes any template, so a creature can have a built-in id and an intro that isn't built in."""
    for display_name, expected in (("goblin", MONSTERS.get("goblin").player_intro), ("clerk", "")):
        game = new_game()
        changed = clerk(id="goblin", name=display_name.title(), display_name=display_name)
        creature = spawn_monster(changed, id=game.allocator.allocate("monster"), stream=game.streams.get(MAGIC_STREAM))
        game.monsters[creature.id] = creature
        started = one(meet(game, [creature], display_name), EncounterStartedEvent)
        assert started.group_intros == (expected,)
        assert intros(game) == [expected]


# ---------------------------------------------------------------------- a built-in template


def test_a_built_in_template_shows_its_player_text_or_else_its_intro():
    game = new_game()
    spawn(game, "bandit")
    spawn(game, "stirge", 1)
    assert MONSTERS.get("stirge").player_intro == ""
    assert intros(game) == [BANDITS, MONSTERS.get("stirge").intro]
    assert "NPC thieves" not in player_text(game)


def test_a_party_of_npc_adventurers_has_no_text():
    game = new_game()
    assert game.execute(SpawnNpcParty(party_kind="basic", count_fixed=3, distance_feet=30)).accepted
    assert intros(game) == [""]


# ---------------------------------------------------------------------- a group under another name


@pytest.mark.parametrize("label", ["pilgrim", "Pilgrims on the road", "bandit chief"])
def test_a_label_of_your_own_hides_the_text(label):
    game = new_game()
    started = one(meet(game, game.spawn("bandit", 2), label), EncounterStartedEvent)
    assert started.group_intros == ("",)
    assert intros(game) == [""]
    game = new_game(clerk(player_intro=SEEN))
    meet(game, game.spawn("clerk", 2), label)
    assert intros(game) == [""]


@pytest.mark.parametrize("label", ["veteran", "Veterans", "veteran_2", "Veteran (2)"])
def test_a_label_that_is_one_of_the_creatures_names_keeps_the_text(label):
    game = new_game()
    meet(game, game.spawn("veteran_2", 2), label)
    assert intros(game) == [MONSTERS.get("veteran_2").player_intro]


def test_a_copy_of_a_built_in_template_shows_the_copied_text_only_under_the_built_in_name():
    """An author who copies the bandit's whole document to make pilgrims copies the bandits' text with it."""
    pilgrim = template("bandit", id="false_pilgrim", name="Pilgrim", display_name="pilgrim", display_name_plural="")
    assert pilgrim.player_intro == BANDITS
    bandit = template("bandit", id="road_bandit")
    robed = pilgrim.model_copy(update={"id": "robed_pilgrim", "player_intro": SEEN})
    game = new_game(pilgrim, bandit, robed)
    for template_id in ("false_pilgrim", "road_bandit", "robed_pilgrim"):
        spawn(game, template_id, 1)
    assert [group.label for group in game.encounter.groups] == ["pilgrim", "bandit", "pilgrim"]
    assert intros(game) == ["", BANDITS, SEEN]


def wandering_group(*monster_ids: str, name: str, seed: int) -> GameSession:
    """An encounter with four creatures that a wandering table's only row, `name`, drew from `monster_ids`."""
    entry = MonsterEncounterEntry(monster_ids=monster_ids)
    rows = tuple(EncounterTableRow(roll=roll, name=name, entry=entry, count_fixed=4) for roll in range(1, 21))
    table = EncounterTable(id="always", label="Always", min_level=1, rows=rows)
    document = pf.corridor().model_dump()
    document["dungeons"][0]["levels"][0]["wandering"] = WanderingSpec(chance_in_six=6, table=table).model_dump()
    game = pf.session(seed, (pf.HILD, pf.WREN), light=True, adventure=Adventure.model_validate(document))
    if game.encounter is None:
        assert exploration.wandering_check(game)[1]
    return game


@pytest.mark.parametrize("name", ["Pilgrims", "Bandit", "Acolytes"])
def test_a_wandering_group_of_several_families_has_no_text(name):
    """The row's name can be one of the creatures' names, and whichever creature comes first, the text is empty."""
    first = set()
    for seed in range(1, 40):
        game = wandering_group("bandit", "acolyte", name=name, seed=seed)
        (group,) = game.encounter.groups
        drawn = [game.combatant(monster_id).template.id for monster_id in group.monster_ids]
        if len(set(drawn)) > 1:
            assert group.label == name
            assert intros(game) == [""], drawn
            first.add(drawn[0])
        if first == {"bandit", "acolyte"}:
            return
    pytest.fail(f"mixed groups began only with {first}")


def test_a_wandering_group_of_one_family_keeps_its_text():
    game = wandering_group("veteran_1", "veteran_2", "veteran_3", name="Pilgrims", seed=1)
    assert intros(game) == [MONSTERS.get("veteran_1").player_intro]


# ---------------------------------------------------------------------- a disguised creature


@pytest.mark.parametrize("text", ["", SEEN])
def test_a_disguised_creature_shows_the_text_of_what_it_appears_as_until_it_dies(text):
    own = "A tall grey figure with no face."
    clerk_template = clerk(player_intro=text)
    masked = template("doppelganger", id="masked", appears_as="clerk", intro=SECRET, player_intro=own)
    unwritten = template("doppelganger", id="unwritten", appears_as="goblin", intro=SECRET)
    game = new_game(clerk_template, masked, unwritten)
    spawn(game, "masked", 1)
    spawn(game, "unwritten", 1)
    assert intros(game) == [text, MONSTERS.get("goblin").player_intro]
    for group in game.encounter.groups:
        kill(game.combatant(group.monster_ids[0]))
    # The group keeps the label it got from the disguise, and the creature the players now see gives the text.
    assert [group.label for group in game.encounter.groups] == ["clerk", "goblin"]
    assert intros(game) == [own, ""]
    assert SECRET not in player_text(game)


@pytest.mark.parametrize("order", [("goblin", "masked"), ("masked", "goblin")])
def test_a_disguised_creature_that_dies_leaves_the_others_their_text(order):
    """The group was goblins to the players when it was labelled, so a death in it doesn't make it a mixed group."""
    game = new_game(template("doppelganger", id="masked", appears_as="goblin", intro=SECRET))
    creatures = [game.spawn(template_id, 1)[0] for template_id in order]
    meet(game, creatures, "goblin")
    goblins = MONSTERS.get("goblin").player_intro
    assert intros(game) == [goblins]
    kill(next(creature for creature in creatures if creature.template.id == "masked"))
    assert intros(game) == [goblins if order[0] == "goblin" else ""]


# ---------------------------------------------------------------------- the built-in text


RULES_WORDS = re.compile(
    r"\b(levels?|class|classes|npcs?|clerics?|fighters?|thieves|thief|magic-users?|wizards?|hit dice|hd|referee"
    r"|undead|person|\d-in-\d+)\b",
    re.IGNORECASE,
)


def test_every_person_has_text_for_the_players():
    persons = [monster for monster in MONSTERS.monsters if "person" in monster.categories]
    assert len(persons) == 35
    assert [monster.id for monster in persons if not monster.player_intro] == []


def test_the_players_text_names_no_class_level_or_rule():
    for monster in MONSTERS.monsters:
        if monster.player_intro:
            assert not RULES_WORDS.search(monster.player_intro), monster.id
            assert monster.player_intro.endswith("."), monster.id


def test_the_forms_of_a_family_have_the_same_text():
    """The players can't tell a 1st-level veteran from a 3rd-level one, so the text can't tell them either."""
    texts: dict[str, set[str]] = {}
    for monster in MONSTERS.monsters:
        texts.setdefault(monster.family_id, set()).add(monster.player_intro or monster.intro)
    assert {family: found for family, found in texts.items() if len(found) > 1} == {}


def test_every_override_says_the_wording_is_osrlibs():
    entries = [entry for entry in json.loads(OVERRIDES.read_text(encoding="utf-8")) if "player_intro" in entry["set"]]
    assert {entry["id"] for entry in entries} == {monster.id for monster in MONSTERS.monsters if monster.player_intro}
    for entry in entries:
        assert "the wording is osrlib's" in entry["reason"], entry["id"]
        assert MONSTERS.get(entry["id"]).intro in entry["reason"], entry["id"]
        assert "player_intro" in MONSTERS.get(entry["id"]).overrides_applied


# ---------------------------------------------------------------------- documents and saves


def test_an_unset_player_intro_is_left_out_of_a_document():
    document = clerk().model_dump()
    assert "player_intro" not in document
    assert "player_intro" not in json.loads(clerk().model_dump_json())
    assert MonsterTemplate.model_validate(document) == clerk()
    written = clerk(player_intro=SEEN)
    assert MonsterTemplate.model_validate_json(written.model_dump_json()) == written
    for mode in ("validation", "serialization"):
        assert "player_intro" in MonsterTemplate.model_json_schema(mode=mode)["properties"]


def test_a_save_from_before_the_field_shows_the_built_in_text():
    document = json.loads(SAVE_2_18_0.read_text(encoding="utf-8"))
    assert "player_intro" not in json.dumps(document)
    game = load_game(document)
    assert game.combatant(game.encounter.groups[0].monster_ids[0]).template.player_intro == ""
    assert set(intros(game)) == {MONSTERS.get("goblin").player_intro}


def test_a_replay_gives_the_same_text():
    bundle = adventure(
        clerk(player_intro=SEEN), clerk(id="false_clerk", name="False Clerk", display_name="false clerk")
    )
    members = [pf.character(name, class_id) for name, class_id in (pf.HILD, pf.WREN)]
    party_document = party_to_document(members)
    game = GameSession.new(Party(members=members), bundle, seed=1)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    for template_id in ("clerk", "false_clerk", "bandit"):
        spawn(game, template_id, 1)
    assert intros(game) == [SEEN, "", BANDITS]
    replayed = replay_game(1, party_document, bundle, Ruleset(), game.command_log)
    assert intros(replayed) == intros(game)
    assert [event.model_dump() for event in replayed.event_log] == [event.model_dump() for event in game.event_log]
