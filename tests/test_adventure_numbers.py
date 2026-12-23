"""A number an adventure or a party document supplies can't make play raise or run without end (#427).

An adventure document is client input, and so is a party document with a custom class. Many of their numbers have only
a lower bound, and play turns some of them into a loop count, a dice string, or a range over cells. The sweep here
takes an adventure with bundled monsters, items, and spells, and a party with a custom class, sets each whole number in
them to a huge value, a negative value, and zero, and checks one of two outcomes for each: the document is refused when
it's built or validated, or a session starts and plays through the code that reads the number without raising, inside
a time limit.

The sweep changes a number once for each kind of list entry that contains it, not once for each entry. Each item,
spell, and monster is its own kind, and so is each party member's class and each level's row of a class's
progression. The rows of a class's XP tiers, the cells of an area, and the levels of a dungeon have no kind, so the
sweep changes the modifier of the first tier but not the modifier of every tier.
"""

import copy
import functools
import signal
import time
from collections.abc import Iterator

import pytest
from pydantic import ValidationError

import crawl_fixtures as cf
import positions_fixtures as pf
import sweep_patterns
from osrlib.core.character import Character
from osrlib.core.classes import ClassDefinition
from osrlib.core.combat import COMBAT_STREAM, falling_damage, incapacitated
from osrlib.core.events import Visibility
from osrlib.core.monsters import MonsterTemplate
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    AwardXP,
    BattleDeclaration,
    Direction,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    LightSource,
    MoveParty,
    PlaceParty,
    PrepareSpells,
    ResolveBattleRound,
    Rest,
    SessionMode,
    SpawnMonsters,
    TakeTreasure,
    TravelToTown,
    UnequipItem,
    UseStairs,
)
from osrlib.crawl.dungeon import PartyLocation, TrapEffect
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

BUNDLED_SPELLS = {"sleep_x": "sleep", "missile_x": "magic_missile", "ball_x": "fire_ball", "bolt_x": "lightning_bolt"}
"""The spells the adventure bundles, copied from built-in ones whose numbers play reads: missiles, a hit-dice budget,
a line, and a sphere."""

BUNDLED_ITEMS = {
    "blade_x": "sword",
    "mail_x": "chainmail",
    "brand_x": "torch",
    "quiver_x": "arrows",
    "bow_x": "short_bow",
}
"""The items the adventure bundles: a melee weapon, armour, a light, ammunition, and a missile weapon."""

VALUES: tuple[int, ...] = (10**9, -1, 0)
"""The corruptions of each whole number: huge, negative, and zero."""

CASE_SECONDS = 10
"""How long one case may take before the sweep calls it a hang."""


def _adventure() -> Adventure:
    adventure = cf.build_adventure(wandering_chance=1)
    cave = load_monsters().get("goblin").model_copy(update={"id": "cave_goblin", "name": "Cave goblin"})
    equipment = load_equipment()
    items = tuple(equipment.get(source).model_copy(update={"id": item_id}) for item_id, source in BUNDLED_ITEMS.items())
    spells = tuple(
        load_spells().get(source).model_copy(update={"id": spell_id, "name": spell_id})
        for spell_id, source in BUNDLED_SPELLS.items()
    )
    return adventure.model_copy(update={"monsters": (cave,), "items": items, "spells": spells})


def _warden() -> ClassDefinition:
    return load_classes().get("fighter").model_copy(update={"id": "warden", "name": "Warden"})


def _members() -> list[dict]:
    """The party document's members: Hild of the custom class, Wren with the bundled spells memorized, and Tam."""
    warden = _warden()
    hild = pf.character("Hild", "fighter", hp=400).model_copy(update={"class_id": warden.id, "custom_class": warden})
    wren = pf.character("Wren", "magic_user", level=7, hp=400).model_copy(
        update={
            "spell_book": tuple(BUNDLED_SPELLS),
            "memorized_spells": tuple(MemorizedSpell(spell_id=spell_id) for spell_id in BUNDLED_SPELLS),
        }
    )
    tam = pf.character("Tam", "cleric", hp=400)
    return [member.model_dump(mode="json") for member in (hild, wren, tam)]


@functools.cache
def _documents() -> dict[str, object]:
    adventure = _adventure()
    validate_adventure(adventure, load_monsters(), load_equipment())
    return {"adventure": adventure.model_dump(mode="json"), "party": _members()}


def _views(game: GameSession) -> None:
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


def _round(game: GameSession, chosen: dict[str, BattleDeclaration]) -> None:
    """One round with the chosen declarations and a hold for every other able member, then a held round if the
    chosen ones are refused."""
    able = [member for member in game.party.living_members() if not incapacitated(member)]
    declared = tuple(chosen.get(m.id) or BattleDeclaration(character_id=m.id, action="hold") for m in able)
    if not game.execute(ResolveBattleRound(declarations=declared)).accepted:
        game.execute(
            ResolveBattleRound(declarations=tuple(BattleDeclaration(character_id=m.id, action="hold") for m in able))
        )
    _views(game)


def _battle(game: GameSession, spells: tuple[str, ...] = ()) -> None:
    """With the monsters holding, Wren casts each of `spells` at the first group, one a round, while Hild shoots.
    Then everyone but Wren closes and attacks for two rounds."""
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(EngageBattle())
    if game.battle is None or game.encounter is None or not game.encounter.groups:
        return
    hild, wren = game.party.members[0], game.party.members[1]
    pf.hold_monsters(game)
    for spell in spells:
        if game.battle is None or game.encounter is None or not game.encounter.groups or incapacitated(wren):
            break
        group = game.encounter.groups[0]
        aims = {"missile_x": {"targets": (group.monster_ids[0],) * 3}, "sleep_x": {"targets": (group.monster_ids[0],)}}
        mode = game.effective_spells.get(spell).modes[0].key
        cast = BattleDeclaration(
            character_id=wren.id,
            action="cast",
            spell_id=spell,
            spell_mode=mode,
            **aims.get(spell, {"target_group_id": group.id}),
        )
        shoot = BattleDeclaration(character_id=hild.id, action="attack", target_group_id=group.id)
        _round(game, {wren.id: cast, hild.id: shoot})
    pf.release_monsters(game)
    for action in ("close", "attack"):
        if game.battle is None or game.encounter is None or not game.encounter.groups:
            break
        group = game.encounter.groups[0].id
        move = {"action": "move", "move": "close"} if action == "close" else {"action": "attack"}
        _round(
            game,
            {
                member.id: BattleDeclaration(character_id=member.id, target_group_id=group, **move)
                for member in game.party.living_members()
                if member.name != "Wren"
            },
        )
    if game.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE):
        game.execute(EndEncounter(outcome="departed", resolve_area=True))


CELLS = ((2, 0, Direction.SOUTH), (1, 0, Direction.SOUTH), (3, 2, Direction.NORTH), (4, 1, Direction.WEST))
"""Where the drive stands and which way it steps: through the stuck door into the keyed encounter, into the pit
room's trap, onto the chest, and onto the stairs down."""


def _drive(game: GameSession) -> None:
    """Enter, arm with the bundled items, fight the bundled monster with every bundled spell and the bundled bow, walk
    to the trap, the chest, the stairs, and the encounter, level up, rest, and save."""
    hild, wren = game.party.members[0], game.party.members[1]
    _views(game)
    game.execute(EnterDungeon(dungeon_id="delve"))
    for item_id in BUNDLED_ITEMS:
        game.execute(GrantItem(character_id=hild.id, item_id=item_id, quantity=2))
    game.execute(EquipItem(character_id=hild.id, item_id="mail_x"))
    game.execute(EquipItem(character_id=hild.id, item_id="bow_x"))
    game.execute(LightSource(character_id=hild.id, item_id="brand_x"))
    _views(game)
    if game.mode is SessionMode.EXPLORING:
        game.execute(SpawnMonsters(template_id="cave_goblin", count_fixed=12, distance_feet=40))
        _battle(game, tuple(BUNDLED_SPELLS))
    game.execute(UnequipItem(character_id=hild.id, item_id="bow_x"))
    game.execute(EquipItem(character_id=hild.id, item_id="blade_x"))
    for x, y, direction in CELLS:
        if game.mode is not SessionMode.EXPLORING:
            break
        location = PartyLocation(kind="dungeon", dungeon_id="delve", level_number=1, position=(x, y), facing=direction)
        if game.execute(PlaceParty(location=location)).accepted:
            game.execute(TakeTreasure(feature_id="chest", recipient_id=hild.id))
            game.execute(UseStairs())
            game.execute(PlaceParty(location=location))
            game.execute(MoveParty(direction=direction))
            _battle(game)
    _views(game)
    game.execute(AwardXP(character_id=hild.id, amount=500000))
    game.execute(AwardXP(character_id=wren.id, amount=500000))
    game.execute(Rest(kind="night"))
    game.execute(PrepareSpells(character_id=wren.id, selections=tuple(wren.memorized_spells)))
    _battle(game)
    game.execute(TravelToTown())
    _views(game)
    load_game(save_game(game))


def _outcome(documents: dict[str, object]) -> str:
    try:
        built = Adventure.model_validate(documents["adventure"])
        validate_adventure(built, load_monsters(), load_equipment())
        party = Party(members=[Character.model_validate(member) for member in documents["party"]])
        game = GameSession.new(party, built, seed=5)
    except ValidationError, ContentValidationError:
        return "refused"
    _drive(game)
    return "played"


def _timed(documents: dict[str, object]) -> str:
    def expire(signum, frame):
        raise TimeoutError(f"the case ran past {CASE_SECONDS} seconds")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, CASE_SECONDS)
    try:
        return _outcome(documents)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _numbers(node, path=()) -> Iterator[tuple[tuple, int]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _numbers(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _numbers(value, (*path, index))
    elif isinstance(node, int) and not isinstance(node, bool):
        yield path, node


KIND = sweep_patterns.kind_by("template_id", "kind", "class_id", "id", "level")
"""What a list entry in the documents is: a monster's template, a kind of feature or transition, a party member's
class, an item, a spell, or anything else with an id, or a class's progression row for its level."""


def _cases() -> Iterator[tuple[tuple, int, dict[str, object]]]:
    """Each whole number in the adventure and the party document, set to each of `VALUES`, skipping a number at a
    path with the same pattern as an earlier one's."""
    documents = _documents()
    swept: set[tuple] = set()
    for path, _ in _numbers(documents, ()):
        pattern = sweep_patterns.pattern(documents, path, KIND)
        if pattern in swept:
            continue
        swept.add(pattern)
        for value in VALUES:
            changed = copy.deepcopy(documents)
            node = changed
            for step in path[:-1]:
                node = node[step]
            node[path[-1]] = value
            yield path, value, changed


def test_the_base_documents_play():
    assert _timed(_documents()) == "played"


@pytest.mark.slow
def test_a_huge_negative_or_zero_number_in_an_adventure_or_a_class_is_refused_or_plays():
    outcomes = {"refused": 0, "played": 0}
    for path, value, documents in _cases():
        try:
            outcomes[_timed(documents)] += 1
        except Exception as error:
            raise AssertionError(f"{value!r} at {'/'.join(map(str, path))} raised {error!r}") from error
    assert outcomes["refused"] and outcomes["played"]


def test_a_fall_longer_than_the_dice_roll_is_refused_by_the_trap_and_by_the_kernel():
    """A pit deeper than 9,999 feet needed more than the 999 dice an expression rolls, and `MoveParty` raised after
    the party moved (#427)."""
    stream = RngStreams(master_seed=1).get(COMBAT_STREAM)
    assert len(falling_damage(9999, stream).rolls) == 999
    before = stream.export_state()
    with pytest.raises(ValueError, match="10000 feet"):
        falling_damage(10000, stream)
    assert stream.export_state() == before
    TrapEffect(fall_feet=9999)
    with pytest.raises(ValidationError, match="fall_feet"):
        TrapEffect(fall_feet=10000)


def test_a_trip_longer_than_twenty_eight_days_is_refused():
    """The session advances a trip one turn at a time, so a trip of a billion turns hung `EnterDungeon` (#427)."""
    TownSpec(name="Startingdale", travel_turns={"delve": 28 * 144})
    with pytest.raises(ValidationError, match="travel_turns"):
        TownSpec(name="Startingdale", travel_turns={"delve": 28 * 144 + 1})


def test_a_monster_with_more_than_a_hundred_hit_dice_is_refused():
    """Spawning a monster rolls each of its hit dice, so a billion hit dice hung the spawn (#427)."""
    goblin = load_monsters().get("goblin").model_dump(mode="json")
    goblin["hit_dice"]["count"] = 101
    with pytest.raises(ValidationError, match="hit_dice.count"):
        MonsterTemplate.model_validate(goblin)


def test_a_class_with_a_huge_max_level_is_refused_at_once():
    """The progression check built a range of `max_level` levels, so a billion hung the party document's load (#427)."""
    warden = _warden().model_dump(mode="json")
    warden["max_level"] = 10**9
    del warden["progression"][1:]
    started = time.monotonic()
    with pytest.raises(ValidationError, match="progression rows must cover levels"):
        ClassDefinition.model_validate(warden)
    assert time.monotonic() - started < 1


def test_new_skips_an_id_a_member_already_has():
    """A member who arrives with an id the allocator would hand out keeps it, and the others get the next free ids
    (#427). Before, two members got `character-0001`, and one of them could never act in a battle."""
    party = cf.build_party()
    party.members[0].id = "character-0001"
    session = GameSession.new(party, cf.build_adventure(), seed=3)
    assert [member.id for member in session.party.members] == [
        "character-0001",
        "character-0002",
        "character-0003",
        "character-0004",
    ]
    assert session.allocator.allocate("character") == "character-0005"


def test_a_party_with_no_ids_gets_the_ids_and_allocator_it_always_got():
    session = GameSession.new(cf.build_party(), cf.build_adventure(), seed=3)
    assert [member.id for member in session.party.members] == [f"character-000{n}" for n in range(1, 5)]
    assert session.allocator.allocate("character") == "character-0005"


def test_the_constructor_refuses_two_members_with_the_same_id():
    party = cf.build_party()
    for member in party.members:
        member.id = "character-0001"
    with pytest.raises(ContentValidationError, match="given to more than one member"):
        GameSession(
            party=party,
            adventure=cf.build_adventure(),
            ruleset=Ruleset(),
            streams=RngStreams(master_seed=1),
            master_seed=1,
        )
