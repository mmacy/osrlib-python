"""A save that names something play can't find, or holds a value play can't read, is refused when it loads (#427).

A save is client input: a server stores it, reloads it, and lets its users import it. A magic item whose template id
isn't in the catalog, or an energy-drain sword whose `drains_remaining` is a word, used to load, and the next view or
hit raised out of `GameSession.view` or `GameSession.execute`. The sweep here builds saves through commands (in town,
in a dungeon, with magic items and active effects, in an encounter, and in battles with monsters and with NPC
adventurers), corrupts every id field, every id-keyed map, and every free-form `state` mapping in each, and checks
one of two outcomes for each corruption: `load_game` refuses the save with `ContentValidationError`, or the loaded
session builds both views and plays a few commands without raising.

The sweep corrupts a field once for each kind of thing that contains it, not once for each list entry or map key
that leads to it. It corrupts each field of a party member, an item, a monster, and an effect once for each class,
template, or effect kind in the save, so the goblins of a group get one set of corruptions between them.

The params of an effect definition in the ledger are left out of the sweep, because issue #426 covers them.
"""

import copy
import functools
import json
import signal
from collections.abc import Iterator

import pytest

import positions_fixtures as pf
import sweep_patterns
from osrlib.core.character import Character, party_from_document, party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import incapacitated
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    CastSpell,
    Direction,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GiveItems,
    IdentifyItem,
    MoveParty,
    OpenDoor,
    PrepareSpells,
    ResolveBattleRound,
    Rest,
    Search,
    SessionMode,
    SpawnMonsters,
    SpawnNpcParty,
    TakeTreasure,
    TravelToTown,
    UnequipItem,
    UseItem,
    Wait,
)
from osrlib.crawl.dungeon import AreaSpec, DoorSpec, DungeonSpec, Edge, EdgeKind, FeatureSpec, LevelSpec, cell_ref
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

HOARD = (
    "sword_plus_1_energy_drain",
    "spell_scroll_1",
    "spell_scroll_3",
    "staff_of_healing",
    "ring_of_protection",
    "wand_of_cold",
    "potion_of_healing",
    "potion_of_speed",
    "arrows_plus_1",
    "ring_of_wishes",
    "sword_plus_1_wishes",
    "elven_cloak_and_boots",
    "ring_of_spell_storing",
)
"""The magic items the party takes: ones whose state play reads, ones that attach effects, and ones with charges."""

ROSTER = (pf.HILD, pf.NIM, pf.WREN, pf.TAM)
SPELLS = {"Wren": ("magic_missile", "shield", "web"), "Tam": ("cure_light_wounds", "bless")}
LEVELS = {"Wren": 5, "Tam": 5}

ID_FIELDS = frozenset(
    {
        "spell_book",
        "spells",
        "alerted_areas",
        "heard_areas",
        "fired_triggers",
        "sprung_traps",
        "removed_traps",
        "found_traps",
        "found_tricks",
        "emptied_caches",
        "generated_treasure_areas",
        "generated_lair_hoards",
        "resolved_encounters",
        "fired_last_round",
    }
)
"""The fields, besides `id` and those named `*_id`, `*_ids`, `*_ref`, and `*_refs`, whose values are ids or
references that play resolves later."""

ID_KEYED = frozenset(
    {
        "monsters",
        "npcs",
        "explored",
        "seen",
        "doors",
        "piles",
        "generated_caches",
        "trap_doors",
        "listen_attempts",
        "search_attempts",
        "inspect_attempts",
        "removal_attempts",
        "lock_failures",
        "morale_acted",
        "melee_engagements",
        "concentration",
        "advance_feet",
        "arrived_round",
        "hiding",
        "passed",
        "deprivation",
        "death_records",
        "last_prepared_sleep",
        "quests",
        "member_treasure",
        "flags",
        "state",
    }
)
"""The maps whose keys are ids or references, and the free-form `state` maps."""

LEFT_OUT = frozenset({"adventure", "command_log", "event_log", "rng_streams", "listener_state"})
"""The blocks the sweep leaves alone: the adventure and the logs have their own checks, the stream states aren't ids,
and only listeners read their own state."""


def _hoard() -> Adventure:
    edges = {
        "1,0:west": Edge(kind=EdgeKind.OPEN),
        "1,1:west": Edge(kind=EdgeKind.OPEN),
        "0,1:north": Edge(kind=EdgeKind.OPEN),
        "1,1:north": Edge(kind=EdgeKind.OPEN),
        "2,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="normal", stuck=True)),
    }
    cache = FeatureSpec(id="hoard", kind="treasure_cache", cell=(0, 0), magic_item_ids=HOARD, item_ids=("lantern",))
    room = AreaSpec(id="hall", name="Hall", cells=((0, 0), (1, 0), (0, 1), (1, 1)), features=(cache,))
    side = AreaSpec(id="side", name="Side", cells=((2, 0),))
    level = LevelSpec(number=1, width=3, height=2, entrance=(0, 0), edges=edges, areas=(room, side))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _town() -> GameSession:
    members = [pf.character(name, class_id) for name, class_id in ROSTER]
    return GameSession.new(Party(members=members), _hoard(), seed=3)


def _dungeon(seed: int = 3) -> GameSession:
    return pf.session(seed, ROSTER, spells=SPELLS, levels=LEVELS, light=True, adventure=_hoard())


def _magic(seed: int = 3) -> GameSession:
    """In the dungeon with the hoard taken, a sword and a ring on, a potion drunk, a spell cast, and the scrolls with
    the magic-user."""
    game = _dungeon(seed)
    hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
    assert game.execute(TakeTreasure(feature_id="hoard", recipient_id=hild)).accepted
    taken = {
        item.template_id: item.instance_id for item in game.member(hild).inventory.all_instances() if _magic_item(item)
    }
    scrolls = (taken["spell_scroll_1"], taken["spell_scroll_3"])
    assert game.execute(GiveItems(character_id=hild, recipient_id=wren, item_ids=scrolls)).accepted
    assert game.execute(UnequipItem(character_id=hild, item_id="sword")).accepted
    for template_id in ("sword_plus_1_energy_drain", "ring_of_protection"):
        assert game.execute(EquipItem(character_id=hild, item_id=taken[template_id])).accepted
    assert game.execute(UseItem(character_id=hild, item_id=taken["potion_of_speed"])).accepted
    shield = game.view(Visibility.PLAYER).spell_modes["shield"][0].key
    assert game.execute(CastSpell(character_id=wren, spell_id="shield", mode=shield)).accepted
    assert len(game.ledger.effects) >= 3, "precondition: the light, the potion, and the spell are active"
    return game


def _encounter(first_seed: int = 0) -> GameSession:
    for seed in range(first_seed, 300):
        game = _magic(seed)
        if game.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=30)).accepted:
            if game.mode is SessionMode.ENCOUNTER:
                return game
    raise AssertionError("precondition: no seed opened the encounter")


def _battle_from(game: GameSession) -> bool:
    if not game.execute(EngageBattle()).accepted or game.mode is not SessionMode.BATTLE:
        return False
    pf.hold_monsters(game)
    closed = pf.round_(game, pf.close(game, pf.named(game, "Hild")))
    return closed.accepted and game.battle is not None


def _battle() -> GameSession:
    for seed in range(300):
        game = _encounter(seed)
        if _battle_from(game):
            return game
    raise AssertionError("precondition: no seed opened the battle")


def _npc_battle() -> GameSession:
    for seed in range(300):
        game = _magic(seed)
        spawned = game.execute(SpawnNpcParty(party_kind="expert", distance_feet=20))
        if spawned.accepted and game.mode is SessionMode.ENCOUNTER and _battle_from(game) and game.npcs:
            return game
    raise AssertionError("precondition: no seed opened the battle with NPC adventurers")


def _with_containers(document: dict) -> dict:
    """The save with copies of the party's magic items in each container a save holds them in.

    A drop pile and a generated cache on the party's cell get a copy of every magic item, and, while an encounter is
    open, the first group's treasure and its first monster's treasure get one too. Each copy has an id of its own.
    """
    document = copy.deepcopy(document)
    payload = document["payload"]
    carried = [
        item
        for member in payload["party_state"]["party"]["members"]
        for slot in member["inventory"].values()
        for item in (slot if isinstance(slot, list) else [slot])
        if isinstance(item, dict) and item.get("template_id") in CONTAINED
    ]
    counter = iter(range(9000, 10000))

    def copies() -> list[dict]:
        return [{**copy.deepcopy(item), "instance_id": f"magic-item-{next(counter)}"} for item in carried]

    location = payload["adventure_state"]["dungeon"]["location"]
    ref = cell_ref(location["dungeon_id"], location["level_number"], tuple(location["position"]))
    payload["adventure_state"]["dungeon"]["piles"][ref] = {"magic_items": copies()}
    payload["adventure_state"]["dungeon"]["generated_caches"]["cache-9001"] = {
        "cell_ref": ref,
        "origin": "legacy",
        "magic_items": copies(),
    }
    if payload["run"]["encounter"]:
        group = payload["run"]["encounter"]["groups"][0]
        group["group_treasure"] = {"magic_items": copies()}
        group["member_treasure"] = {group["monster_ids"][0]: {"magic_items": copies()}}
    return document


BASES = {
    "town": _town,
    "dungeon": _dungeon,
    "magic": _magic,
    "encounter": _encounter,
    "battle": _battle,
    "npc_battle": _npc_battle,
    "containers": _magic,
    "battle_containers": _battle,
}
"""The saves the sweep corrupts. The two container saves are the magic and battle saves with items in a pile, a
cache, and a group's and a monster's treasure."""


@functools.cache
def _base(name: str) -> dict:
    document = save_game(BASES[name]())
    return _with_containers(document) if "containers" in name else document


def _magic_item(item) -> bool:
    return isinstance(item, MagicItemInstance)


def _paths(node, path=()) -> Iterator[tuple[tuple, object, str]]:
    """Each value and each map entry under `node`, with its path: `leaf`, `list`, or `entry`."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield (*path, key), value, "entry"
            yield from _paths(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _paths(value, (*path, index))
        if node:
            yield path, node, "list"
    else:
        yield path, node, "leaf"


def _names_an_id(key: str) -> bool:
    return key == "id" or key in ID_FIELDS or key.endswith(("_id", "_ids", "_ref", "_refs"))


def _audited(path: tuple, kind: str) -> bool:
    """Whether the sweep corrupts this path: an id, a list of ids, an entry of an id-keyed map, an id field's entry in
    its model, or free-form state."""
    keys = [step for step in path if isinstance(step, str)]
    if "definition" in keys:
        return False
    if "state" in keys:
        return True
    if kind == "entry":
        return (len(path) >= 2 and path[-2] in ID_KEYED) or _names_an_id(path[-1])
    return _names_an_id(keys[-1])


def _numeric(path: tuple, value: object) -> bool:
    """Whether the sweep gives this value the numeric corruptions: any whole number outside an embedded template."""
    keys = [step for step in path if isinstance(step, str)]
    return (
        isinstance(value, int) and not isinstance(value, bool) and "template" not in keys and "definition" not in keys
    )


NUMERIC: tuple[object, ...] = (10**12, -1, float("inf"))
"""The numeric corruptions: huge, negative, and not finite. A larger number, a negative infinity, and the largest
float take the branches these take, and the explicit tests below give `nan`, which `int()` refuses with a different
error than an infinity, its own cases. An audited whole number already gets -1 from `_corruptions`."""

SWEPT: dict[str, frozenset[str] | None] = {
    "town": None,
    "dungeon": frozenset(
        {
            "master_seed",
            "ruleset",
            "mode",
            "clock",
            "allocator",
            "ledger",
            "dungeon",
            "flags",
            "odometer_thirds",
            "turns_since_rest",
            "wandering_counter",
            "noise_since_check",
            "sleep_count",
            "last_prepared_sleep",
            "alerted_areas",
            "heard_areas",
            "provisions_day",
            "expedition",
            "encounter",
            "battle",
            "deprivation",
            "death_records",
            "fired_triggers",
            "journal",
            "quests",
        }
    ),
    "magic": None,
    "encounter": frozenset({"mode", "allocator", "monsters", "encounter"}),
    "battle": frozenset({"party", "mode", "allocator", "monsters", "encounter", "battle"}),
    "npc_battle": frozenset({"allocator", "npcs", "encounter", "battle"}),
    "containers": frozenset({"dungeon"}),
    "battle_containers": frozenset({"dungeon", "encounter"}),
}
"""The blocks of each save the sweep corrupts, or None for every block. A save built from another sweeps only the
blocks it adds or changes: the dungeon save's party is the magic save's party without the items, the encounter and
the NPC battle add their monsters, NPC adventurers, and open state to the magic and battle saves, the battle save
sweeps the party again because a battle reads it in other ways, and the container saves add the pile, the cache, and
the treasure."""

CONTAINED = frozenset(
    {"spell_scroll_3", "sword_plus_1_energy_drain", "staff_of_healing", "ring_of_protection", "potion_of_speed"}
)
"""The magic items the container saves copy into each container: one of each kind whose state play reads, or that
attaches an effect. The party carries every item of the hoard, so every template's fields are swept there."""


def _corruptions(value, kind: str) -> Iterator[tuple[str, object]]:
    """The corruptions of one value: an unknown id, an empty string, a wrong type, and for a map entry, its removal
    and a key that is unknown, unknown in the `"{dungeon}:{level}"` form, or cut short."""
    if kind == "entry":
        yield "delete", None
        yield "rename", "zz_unknown"
        yield "rename", "zz_unknown:1"
        yield "truncate", None
    elif kind == "list":
        yield "set", []
        yield "set", "zz_unknown"
        yield "set", 7
    elif isinstance(value, bool):
        yield "set", "x"
    elif isinstance(value, int):
        yield "set", "x"
        yield "set", -1
    elif isinstance(value, str):
        yield "set", "zz_unknown"
        yield "set", ""
        yield "set", 7
    elif value is None:
        yield "set", "zz_unknown"


def _corrupted(document: dict, path: tuple, op: str, new: object) -> dict:
    document = copy.deepcopy(document)
    node = document["payload"]
    for step in path[:-1]:
        node = node[step]
    last = path[-1]
    if op == "delete":
        del node[last]
    elif op == "rename":
        node[new] = node.pop(last)
    elif op == "truncate":
        node[last.rsplit(":", 1)[0] if ":" in last else last[:-1]] = node.pop(last)
    else:
        node[last] = new
    return document


NPC_CLASSES = ("cleric", "magic_user", "fighter")
"""The classes of the NPC adventurers the sweep corrupts: a divine caster, an arcane caster, and a fighter. An NPC's
policy casts, drinks, and fights by those three, and every NPC has the same fields."""


def _swept_npcs(npcs: dict[str, dict]) -> set[str]:
    """The id of the first NPC adventurer of each class in `NPC_CLASSES`."""
    first: dict[str, str] = {}
    for key, npc in npcs.items():
        if npc.get("class_id") in NPC_CLASSES:
            first.setdefault(npc["class_id"], key)
    return set(first.values())


KIND = sweep_patterns.kind_by("template_id", "template.id", "class_id", "definition.kind")
"""What a list entry or a map entry in a save is: a magic item's template, a mundane item's or a monster's embedded
template, a character's or an NPC adventurer's class, or an effect's kind."""

KEYED = ID_KEYED - {"state"}
"""The maps whose keys the sweep's patterns treat as list indices. A key of a `state` map is a field name, not an id."""


def _sweep(name: str) -> Iterator[tuple[tuple, str, object, dict]]:
    """Each corruption of the save with its path, skipping a corruption that repeats an earlier one.

    A corruption repeats another when it applies the same operation and value at a path with the same pattern. The
    kinds in a pattern separate the corruptions of each class of character and each item template, because play
    reads a fighter's fields and a magic-user's, or a sword's and a ring's, in different ways.
    """
    document = _base(name)
    blocks = SWEPT[name]
    npcs = _swept_npcs(document["payload"]["adventure_state"]["npcs"])
    swept: set[tuple] = set()
    fields = (
        (section, field, value)
        for section, state in document["payload"].items()
        if section not in LEFT_OUT
        for field, value in state.items()
    )
    for section, block, content in fields:
        if block in LEFT_OUT or (blocks is not None and block not in blocks):
            continue
        for path, value, kind in _paths(content, (section, block)):
            if block == "npcs" and len(path) > 2 and path[2] not in npcs:
                continue
            cases: list[tuple[str, object]] = []
            audited = _audited(path, kind)
            if audited:
                cases.extend(_corruptions(value, kind))
            if kind == "leaf" and _numeric(path, value):
                # An id counter at its limit of 10**12 loads, and the next id takes the session past the limit, so its
                # own save is refused. The sweep takes the first number that is refused.
                huge = 10**12 + 1 if path[1:3] == ("allocator", "counters") else 10**12
                numbers = (huge if new == 10**12 else new for new in NUMERIC)
                cases.extend(("set", new) for new in numbers if not (audited and new == -1))
            pattern = sweep_patterns.pattern(document["payload"], path, KIND, keyed=KEYED)
            for op, new in cases:
                key = (pattern, op, repr(new))
                if key in swept:
                    continue
                swept.add(key)
                yield path, op, new, _corrupted(document, path, op, new)


def _declarations(game: GameSession, chosen: dict[str, BattleDeclaration]) -> tuple[BattleDeclaration, ...]:
    """A declaration for each able member: the chosen one, or a hold."""
    return tuple(
        chosen.get(member.id) or BattleDeclaration(character_id=member.id, action="hold")
        for member in game.party.living_members()
        if not incapacitated(member)
    )


def _holder(game: GameSession, instance_id: str):
    for member in game.party.members:
        if any(getattr(item, "instance_id", None) == instance_id for item in member.inventory.all_instances()):
            return member
    return None


def _stateful(item) -> bool:
    """Whether a magic item has state or charges that its use reads, so a battle round's use of it is worth a round."""
    return bool(item.state) or item.charges_remaining is not None


def _use_items(game: GameSession) -> None:
    """Each magic item's holder identifies, equips, uses, and takes it off, and so does each caster in turn, so a
    scroll is read by both kinds of caster. In a battle, the holder of each item with state or charges uses it in a
    round. Every other member's use of an item takes the class and template checks a caster's use takes, which read
    only the built-in template."""
    members = list(game.party.members)
    casters = [member for member in members if member.class_id in ("magic_user", "cleric")]
    carried = [item for member in members for item in member.inventory.all_instances() if _magic_item(item)]
    for item in carried:
        first = _holder(game, item.instance_id)
        if first is None:
            continue
        readers = [first, *(caster for caster in casters if caster is not first)]
        for reader in readers:
            holder = _holder(game, item.instance_id)
            if holder is None:
                break
            spells = item.state.get("spells", ())
            named = tuple(str(spell) for spell in spells) if isinstance(spells, tuple) else ()
            if game.mode is SessionMode.BATTLE:
                if holder is not reader or not _stateful(item):
                    continue
                for spell_id in named or (None,):
                    if game.battle is None:
                        break
                    use = BattleDeclaration(
                        character_id=reader.id, action="use_item", item_id=item.instance_id, spell_id=spell_id
                    )
                    game.execute(ResolveBattleRound(declarations=_declarations(game, {reader.id: use})))
                continue
            if holder is not reader:
                game.execute(GiveItems(character_id=holder.id, recipient_id=reader.id, item_ids=(item.instance_id,)))
            game.execute(IdentifyItem(character_id=reader.id, item_id=item.instance_id))
            game.execute(EquipItem(character_id=reader.id, item_id=item.instance_id))
            game.execute(UseItem(character_id=reader.id, item_id=item.instance_id))
            game.execute(UseItem(character_id=reader.id, item_id=item.instance_id, target_id=reader.id))
            for spell_id in named:
                game.execute(UseItem(character_id=reader.id, item_id=item.instance_id, spell_id=spell_id))
            game.execute(UnequipItem(character_id=reader.id, item_id=item.instance_id))


def _fight(game: GameSession) -> None:
    """Close on the first group, then attack it, for up to four rounds; a refused round is followed by a held one."""
    for action in ("close", "attack", "attack", "attack"):
        if game.battle is None or game.encounter is None or not game.encounter.groups:
            return
        group = game.encounter.groups[0].id
        chosen = {
            member.id: BattleDeclaration(
                character_id=member.id,
                action="move" if action == "close" else "attack",
                move="close" if action == "close" else None,
                target_group_id=group,
            )
            for member in game.party.living_members()
        }
        if not game.execute(ResolveBattleRound(declarations=_declarations(game, chosen))).accepted:
            game.execute(ResolveBattleRound(declarations=_declarations(game, {})))


def _take_everything(game: GameSession) -> None:
    """Each member in turn takes the drop pile and every generated cache, when the party is exploring."""
    if game.mode is not SessionMode.EXPLORING:
        return
    for member in game.party.members:
        for feature_id in ("pile", *game.dungeon_state.generated_caches):
            game.execute(TakeTreasure(feature_id=feature_id, recipient_id=member.id))


def _play(game: GameSession) -> None:
    """Build both views, use the items, fight or explore as the mode allows, and save and load again."""
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    _take_everything(game)
    _use_items(game)
    for member in game.party.members:
        game.execute(PrepareSpells(character_id=member.id, selections=tuple(member.memorized_spells)))
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(Wait())
        game.execute(EngageBattle())
    if game.mode is SessionMode.BATTLE:
        _fight(game)
        _take_everything(game)
        _use_items(game)
    if game.mode is SessionMode.EXPLORING:
        for member in game.party.members:
            for memorized in list(member.memorized_spells):
                game.execute(CastSpell(character_id=member.id, spell_id=memorized.spell_id, mode="default"))
        for direction in Direction:
            game.execute(MoveParty(direction=direction))
            game.execute(OpenDoor(direction=direction))
        game.execute(Search(character_id=game.party.members[0].id, kind="secret_doors"))
        game.execute(Rest(kind="turn"))
        game.execute(AdvanceTime(n=3, unit=TimeUnit.TURN))
        game.execute(TravelToTown())
    if game.mode is SessionMode.TOWN:
        game.execute(Rest(kind="night"))
        game.execute(EnterDungeon(dungeon_id="crypt"))
        game.execute(MoveParty(direction=Direction.EAST))
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    load_game(save_game(game))


def _outcome(document: dict) -> str:
    """`refused` when `load_game` refuses the document, or `played` when the session plays. Anything else raises."""
    try:
        game = load_game(document)
    except ContentValidationError:
        return "refused"
    _play(game)
    return "played"


@pytest.mark.parametrize("name", BASES)
def test_the_base_save_plays(name):
    assert _outcome(_base(name)) == "played"


CASE_SECONDS = 10
"""How long one corrupted save may take to load and play before the sweep calls it a hang."""


def _timed_outcome(document: dict) -> str:
    """`_outcome`, raising `TimeoutError` when the case runs past `CASE_SECONDS`, as a hang would."""

    def expire(signum, frame):
        raise TimeoutError(f"the case ran past {CASE_SECONDS} seconds")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, CASE_SECONDS)
    try:
        return _outcome(document)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.slow
@pytest.mark.parametrize("name", BASES)
def test_a_corrupted_save_is_refused_when_it_loads_or_plays(name):
    """Each corruption of an id, an id-keyed map, a state mapping, or a whole number that `_sweep` keeps is refused by
    `load_game` or plays (#427). A case that runs past `CASE_SECONDS` fails as a hang."""
    outcomes = {"refused": 0, "played": 0}
    for path, op, new, document in _sweep(name):
        try:
            outcomes[_timed_outcome(document)] += 1
        except Exception as error:
            raise AssertionError(f"{name}: {op} {new!r} at {'/'.join(map(str, path))} raised {error!r}") from error
    assert outcomes["refused"] and outcomes["played"]


def _with_item(document: dict, which: str, fields: dict) -> dict:
    """The document with the first magic item of template `which` that a party member carries changed by `fields`."""
    document = copy.deepcopy(document)
    for member in document["payload"]["party_state"]["party"]["members"]:
        for slot in member["inventory"].values():
            for item in slot if isinstance(slot, list) else [slot]:
                if isinstance(item, dict) and item.get("template_id") == which:
                    for key, value in fields.items():
                        if isinstance(value, dict):
                            item[key] = {**item[key], **value}
                        else:
                            item[key] = value
                    return document
    raise AssertionError(f"precondition: the party carries {which}")


@pytest.mark.parametrize(
    ("template_id", "fields", "message"),
    [
        ("sword_plus_1_energy_drain", {"template_id": "no_such_item"}, "unknown magic item id 'no_such_item'"),
        ("sword_plus_1_energy_drain", {"template_id": ""}, "unknown magic item id ''"),
        ("sword_plus_1_energy_drain", {"base_item_id": "no_such_item"}, "unknown item id 'no_such_item'"),
        ("sword_plus_1_energy_drain", {"state": {"drains_remaining": "x"}}, "drains_remaining"),
        ("sword_plus_1_energy_drain", {"state": {"drains_remaining": True}}, "drains_remaining"),
    ],
)
def test_a_magic_item_play_cant_use_is_refused_when_the_save_loads(template_id, fields, message):
    document = _with_item(_base("battle"), template_id, fields)
    with pytest.raises(ContentValidationError, match=message):
        load_game(document)


def test_a_party_document_with_an_unknown_magic_item_is_refused():
    document = party_to_document([pf.character("Hild", "fighter")])
    character = document["payload"]["characters"][0]
    character["inventory"]["items"].append(
        {"instance_type": "magic_item", "instance_id": "magic-item-0001", "template_id": "no_such_item"}
    )
    with pytest.raises(ContentValidationError, match="no_such_item"):
        party_from_document(document)


def test_a_drain_count_int_reads_still_loads_and_drains():
    """`int()` reads `"3"`, as a hit reads it, so the sword loads and its hits drain."""
    document = _with_item(_base("battle"), "sword_plus_1_energy_drain", {"state": {"drains_remaining": "3"}})
    _play(load_game(document))


@pytest.mark.parametrize("spells", ["web", 7, []])
def test_a_scroll_whose_spells_arent_a_list_reads_as_spent_everywhere(spells):
    """The views, a read outside a battle, and a read in one read such a scroll alike: it has no spells left."""
    document = _with_item(_base("magic"), "spell_scroll_3", {"state": {"spells": spells}})
    game = load_game(document)
    wren = pf.named(game, "Wren")
    scroll = next(
        i for i in game.member(wren).inventory.all_instances() if getattr(i, "template_id", "") == "spell_scroll_3"
    )
    shown = next(
        item
        for item in game.view(Visibility.PLAYER).party[2].inventory["items"]
        if item.get("instance_id") == scroll.instance_id
    )
    assert shown.get("spells", []) == []
    read = game.execute(UseItem(character_id=wren, item_id=scroll.instance_id, spell_id="web"))
    assert [rejection.code for rejection in read.rejections] == ["items.scroll.spent"]

    battle = load_game(_with_item(_base("battle"), "spell_scroll_3", {"state": {"spells": spells}}))
    use = BattleDeclaration(character_id=wren, action="use_item", item_id=scroll.instance_id, spell_id="web")
    round_ = battle.execute(ResolveBattleRound(declarations=_declarations(battle, {wren: use})))
    assert "items.scroll.spent" in [rejection.code for rejection in round_.rejections]


def _scroll_in_a_pile(base: str) -> dict:
    """The save with a scroll of a spell the catalog lacks lying in a drop pile on the party's cell."""
    document = copy.deepcopy(_base(base))
    payload = document["payload"]
    location = payload["adventure_state"]["dungeon"]["location"]
    ref = cell_ref(location["dungeon_id"], location["level_number"], tuple(location["position"]))
    scroll = {
        "instance_type": "magic_item",
        "instance_id": "magic-item-0777",
        "template_id": "spell_scroll_1",
        "identified": True,
        "state": {"spell_list": "magic_user", "spells": ["no_such_spell"]},
    }
    payload["adventure_state"]["dungeon"]["piles"][ref] = {"magic_items": [scroll]}
    return document


def test_a_scroll_of_a_spell_the_catalog_lacks_is_refused_when_read_and_the_session_keeps_saving():
    """A scroll another adventure made loads wherever it lies, and reading it is refused (#427).

    Before, `load_game` refused such a scroll only in a character's inventory. One in a drop pile loaded, the party
    took it, the read raised `ValueError` from `execute`, and `load_game` then refused the session's own save.
    """
    game = load_game(_scroll_in_a_pile("magic"))
    wren = pf.named(game, "Wren")
    assert game.execute(TakeTreasure(feature_id="pile", recipient_id=wren)).accepted
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    for spell_id in ("no_such_spell", None):
        read = game.execute(UseItem(character_id=wren, item_id="magic-item-0777", spell_id=spell_id))
        assert [rejection.code for rejection in read.rejections] == ["items.scroll.unknown_spell"]
        assert dict(read.rejections[0].params) == {"item": "magic-item-0777"}
    _play(load_game(json.loads(json.dumps(save_game(game)))))


def test_a_scroll_of_a_spell_the_catalog_lacks_is_refused_in_a_battle_declaration():
    # An identified scroll: an unidentified one's read is judged by its spell only when it comes up (#394).
    game = load_game(
        _with_item(_base("battle"), "spell_scroll_3", {"identified": True, "state": {"spells": ["no_such_spell"]}})
    )
    wren = pf.named(game, "Wren")
    scroll = next(
        i for i in game.member(wren).inventory.all_instances() if getattr(i, "template_id", "") == "spell_scroll_3"
    )
    use = BattleDeclaration(character_id=wren, action="use_item", item_id=scroll.instance_id)
    round_ = game.execute(ResolveBattleRound(declarations=_declarations(game, {wren: use})))
    assert not round_.accepted
    assert "items.scroll.unknown_spell" in [rejection.code for rejection in round_.rejections]


def test_a_new_session_takes_a_party_carrying_a_scroll_of_a_spell_the_catalog_lacks():
    game = load_game(_base("magic"))
    wren = game.member(pf.named(game, "Wren"))
    scroll = next(i for i in wren.inventory.all_instances() if getattr(i, "template_id", "") == "spell_scroll_1")
    scroll.state = {**scroll.state, "spells": ("no_such_spell",)}
    member = wren.model_copy(deep=True)
    member.id = None
    session = GameSession.new(Party(members=[member]), _hoard(), seed=1)
    session.view(Visibility.PLAYER)
    load_game(save_game(session))


def test_an_npc_with_an_unknown_memorized_spell_passes_over_it():
    """An NPC adventurer's policy skips a memorized spell the catalog lacks, as a party member's spell book keeps it."""
    document = copy.deepcopy(_base("npc_battle"))
    swapped = 0
    for npc in document["payload"]["adventure_state"]["npcs"].values():
        for memorized in npc["memorized_spells"]:
            memorized["spell_id"] = "no_such_spell"
            swapped += 1
    assert swapped, "precondition: an NPC has a memorized spell"
    game = load_game(document)
    _fight(game)


def _payload_edit(name: str, edit) -> dict:
    document = copy.deepcopy(_base(name))
    edit(document["payload"])
    return document


@pytest.mark.parametrize(
    ("name", "edit", "message"),
    [
        ("dungeon", lambda p: p["adventure_state"]["dungeon"].update(location={"kind": "town"}), "isn't in a dungeon"),
        ("battle", lambda p: p["run"]["encounter"]["groups"][0]["monster_ids"].append("monster-9999"), "monster-9999"),
        ("battle", lambda p: p["adventure_state"].update(monsters={}), "no monster or NPC"),
        ("dungeon", lambda p: p["party_state"]["party"]["members"][0].pop("id"), "has no id"),
        ("dungeon", lambda p: p["adventure_state"]["dungeon"]["explored"].update({"crypt": [[0, 0]]}), "crypt"),
        ("dungeon", lambda p: p["adventure_state"]["dungeon"]["seen"].update({"crypt:one": [[0, 0]]}), "one"),
        ("dungeon", lambda p: p["adventure_state"]["dungeon"]["doors"].update({"crypt:1:2,0": {}}), "door key"),
    ],
)
def test_a_save_whose_state_names_what_play_cant_find_is_refused(name, edit, message):
    with pytest.raises(ContentValidationError, match=message):
        load_game(_payload_edit(name, edit))


def test_a_well_formed_level_key_for_a_dungeon_the_adventure_lacks_still_loads():
    """The views pass over a map of a dungeon that isn't in the adventure, so such a save keeps loading."""
    document = _payload_edit(
        "dungeon", lambda p: p["adventure_state"]["dungeon"]["explored"].update({"gone:1": [[0, 0]]})
    )
    _play(load_game(document))


def test_the_constructor_refuses_a_party_whose_members_have_no_ids():
    """The views and the commands address members by id, so a session can't start without them (#427)."""
    members = [pf.character("Hild", "fighter"), pf.character("Wren", "magic_user")]
    with pytest.raises(ContentValidationError, match=r"party member 0 \('Hild'\) has no id"):
        GameSession(
            party=Party(members=members),
            adventure=_hoard(),
            ruleset=Ruleset(),
            streams=RngStreams(master_seed=1),
            master_seed=1,
        )


def test_new_assigns_the_ids_in_order_and_takes_them_back_when_it_refuses():
    members = [pf.character("Hild", "fighter"), pf.character("Wren", "magic_user")]
    with pytest.raises(ValueError, match="player_handle_key"):
        GameSession.new(Party(members=members), _hoard(), seed=1, player_handle_key=b"short")
    assert [member.id for member in members] == [None, None]
    session = GameSession.new(Party(members=members), _hoard(), seed=1)
    assert [member.id for member in members] == ["character-0001", "character-0002"]
    assert session.allocator.allocate("character") == "character-0003"


@pytest.mark.parametrize("gap", [1, 20000])
def test_a_save_whose_provisions_day_lags_the_clock_is_refused(gap):
    """The next command would settle food and water once for each missing day, so a huge gap would hang it (#427)."""
    document = copy.deepcopy(_base("dungeon"))
    document["payload"]["party_state"]["provisions_day"] -= gap
    with pytest.raises(ContentValidationError, match="provisions_day"):
        load_game(document)


def test_a_save_whose_clock_runs_far_past_its_provisions_day_is_refused():
    document = copy.deepcopy(_base("dungeon"))
    document["payload"]["party_state"]["clock"]["rounds"] = 10**12
    with pytest.raises(ContentValidationError, match="provisions_day"):
        load_game(document)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
@pytest.mark.parametrize(
    "path",
    [("party_state", "clock", "rounds"), ("run", "master_seed"), ("party_state", "expedition", "treasure_snapshot_cp")],
)
def test_a_save_with_a_number_int_cant_read_is_refused(path, value):
    """`int()` raises `OverflowError` for an infinity, which `load_game` reports as `ContentValidationError` (#427)."""
    document = copy.deepcopy(_base("dungeon"))
    block = document["payload"]
    for field in path[:-1]:
        block = block[field]
    block[path[-1]] = value
    with pytest.raises(ContentValidationError):
        load_game(document)


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 1e308])
def test_a_party_or_character_document_with_a_number_int_cant_read_is_refused(value):
    party = party_to_document([pf.character("Hild", "fighter")])
    party["payload"]["characters"][0]["max_hp"] = value
    with pytest.raises(ContentValidationError):
        party_from_document(party)
    character = pf.character("Hild", "fighter").to_document()
    character["payload"]["xp"] = value
    with pytest.raises(ContentValidationError):
        Character.from_document(character)


def test_a_battle_whose_hiding_names_no_party_member_is_refused():
    """In 2.13.0 such a save loaded, and the next battle round raised `ValueError: no party member` (#451)."""
    document = copy.deepcopy(_base("battle"))
    document["payload"]["run"]["battle"]["hiding"]["zz_unknown"] = True
    with pytest.raises(ContentValidationError, match="battle hiding names 'zz_unknown', which is no party member"):
        load_game(document)
