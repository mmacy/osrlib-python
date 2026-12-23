"""A monster ability's params that play can't read are refused when the monster loads (issue #418).

An adventure document is client input. A param that a battle reads as a number, a dice expression, a time unit, or a
list used to load whatever it held, and the round that read it raised `ValueError` or `TypeError` out of
`GameSession.execute`. The sweep here takes every built-in monster with an ability whose params play reads, puts a
malformed value in each param that play reads, and checks one of two outcomes for each: the template is refused when
it's built, or a battle against the monster runs through its rounds without raising.
"""

from collections import Counter
from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.combat import DamageSource, deal_damage, incapacitated
from osrlib.core.effects import EffectDefinition, ModifierSpec
from osrlib.core.events import AttackRolledEvent, DamageDealtEvent, LevelDrainedEvent, SavingThrowRolledEvent
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, MonsterTemplate, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.crawl.adventure import Adventure, TownSpec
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
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec, WanderingSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

READ_KEYS: dict[str, tuple[str, ...]] = {
    "breath_weapon": (
        "damage",
        "outcome",
        "per_round_chance_in_six",
        "uses_per_day",
        "length_feet",
        "range_feet",
        "radius_feet",
        "side_feet",
        "diameter_feet",
        "shape",
        "targeting",
        "element",
    ),
    "energy_drain": ("levels", "xp_policy"),
    "paralysis": ("unit", "duration", "unaffected", "attacks_others"),
    "poison": ("save_modifier", "onset_unit", "onset_amount", "onset_dice"),
    "disease": ("kind",),
    "regeneration": ("per_round", "delay_rounds", "revive", "while_alive", "blocked_by"),
    "surprise": ("meets_gaze",),
    "petrification": ("vector",),
}
"""Every param a battle reads, by tag, from the audit of the readers in `osrlib.core` and `osrlib.crawl`."""

MALFORMED: tuple[object, ...] = ("ninety", "", ("a", "b"), -1, "9.5")
"""The values the sweep puts in each param: a word, an empty string, a list, a negative number, and a float."""

FLAGS = {"attacks_others", "while_alive", "meets_gaze"}
"""The params a battle reads as flags."""

FLAG_VALUES: tuple[object, ...] = ("false", "TRUE", 1, 0, 2, "yes")
"""More values for each flag: the strings and numbers that mean true or false, and some that mean neither."""

COMPANIONS: dict[str, dict[str, object]] = {
    "radius_feet": {"shape": "sphere", "targeting": "area"},
    "side_feet": {"shape": "cube", "targeting": "area"},
    "diameter_feet": {"shape": "cloud", "targeting": "area", "length_feet": None},
    "onset_amount": {"onset_unit": "turn", "onset_dice": None},
    "onset_dice": {"onset_unit": "turn", "onset_amount": None},
}
"""The params a substitution sets beside its own, so that play reads the substituted one. `None` removes a param."""

ROUNDS = 8
ALWAYS_PASS = 20
ALWAYS_FAIL = -20


def _document(template: MonsterTemplate, tag: str, patch: dict[str, object]) -> dict:
    """The template as a document under a new id, with `patch` applied to the params of each ability tagged `tag`."""
    document = template.model_dump(mode="json")
    for ability in document["abilities"]:
        if ability["tag"] == tag:
            params = {**ability["params"], **patch}
            ability["params"] = {key: value for key, value in params.items() if value is not None}
    return {**document, "id": f"swept_{template.id}"}


def _hero(level: int, name: str = "Hild") -> Character:
    definition = load_classes().get("fighter")
    return Character(
        name=name,
        class_id="fighter",
        race=definition.race,
        level=level,
        xp=definition.row(level).xp,
        scores={ability: 10 for ability in AbilityScore},
        alignment="lawful",
        max_hp=9999,
        current_hp=9999,
    )


def _battle(template: MonsterTemplate, tag: str, members: int = 1) -> list:
    """The events of `_play`."""
    return _play(template, tag, members)[1]


def _play(template: MonsterTemplate, tag: str, members: int = 1) -> tuple[GameSession, list]:
    """Fight the template for up to `ROUNDS` rounds, and return the session and the events.

    Any exception from `execute` propagates.

    Against most tags a third-level fighter holds and fails every save, so the monster lives and each hit effect
    lands. Against a regenerating monster a tenth-level fighter attacks with a magic sword and passes every save, so a
    vampire's drain and a thoul's paralysis don't stop the blows that reach `deal_damage`.
    """
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        wandering=WanderingSpec(chance_in_six=0),
    )
    adventure = Adventure.model_validate(
        Adventure(
            name="Sweep",
            town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}),
            dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
            monsters=(template,),
        ).model_dump(mode="json")
    )
    wounding = tag == "regeneration"
    party = Party(members=[_hero(10 if wounding else 3, f"Hero {number}") for number in range(members)])
    game = GameSession.new(party, adventure, seed=11)
    bonus = ALWAYS_PASS if wounding else ALWAYS_FAIL
    for member in game.party.members:
        game.ledger.attach(
            EffectDefinition(kind="test_save_ward", modifiers=(ModifierSpec(kind="save_bonus", value=bonus),)),
            member.id,
            clock=game.clock,
            allocator=game.allocator,
            registry=game.registry(),
        )
    hero = game.party.members[0]
    assert game.execute(GrantItem(character_id=hero.id, item_id="sword_plus_1")).accepted
    sword = next(item for item in hero.inventory.items if getattr(item, "template_id", None) == "sword_plus_1")
    assert game.execute(EquipItem(character_id=hero.id, item_id=sword.instance_id)).accepted
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    spawned = game.execute(SpawnMonsters(template_id=template.id, count_fixed=1, distance_feet=5))
    assert spawned.accepted
    events = list(spawned.events)
    if game.mode is SessionMode.ENCOUNTER:
        events.extend(game.execute(EngageBattle()).events)
    for _ in range(ROUNDS):
        if game.mode is not SessionMode.BATTLE:
            break
        able = [member for member in game.party.living_members() if not incapacitated(member)]
        group = game.encounter.groups[0].id
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="attack", target_group_id=group)
            if wounding
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in able
        )
        events.extend(game.execute(ResolveBattleRound(declarations=declarations)).events)
    return game, events


def _reached(template: MonsterTemplate, tag: str, events: list) -> bool:
    """Whether the battle reached the reader of the tag's params: a breath, a hit carrying the effect, or a wound."""
    if tag == "breath_weapon":
        return any(isinstance(event, SavingThrowRolledEvent) and event.category == "breath" for event in events)
    if tag == "regeneration":
        return any(isinstance(event, DamageDealtEvent) and event.target_id.startswith("monster") for event in events)
    carriers = {attack.name for routine in template.attacks for attack in routine.attacks if tag in attack.effects}
    return any(
        isinstance(event, AttackRolledEvent)
        and event.code in ("combat.attack.hit", "combat.attack.auto_hit")
        and event.attack_name in carriers
        for event in events
    )


def _substitutions(tag: str) -> Iterator[tuple[MonsterTemplate, dict[str, object]]]:
    for template in load_monsters().monsters:
        if template.ability(tag) is None:
            continue
        for key in READ_KEYS[tag]:
            for value in (*MALFORMED, *(FLAG_VALUES if key in FLAGS else ())):
                yield template, {**COMPANIONS.get(key, {}), key: value}


@pytest.mark.slow
@pytest.mark.parametrize("tag", sorted(READ_KEYS))
def test_a_malformed_param_is_refused_at_load_or_plays(tag):
    """Each substitution is refused when the template is built, or the battle runs without raising (no third way)."""
    outcomes: Counter[str] = Counter()
    for template, patch in _substitutions(tag):
        try:
            swept = MonsterTemplate.model_validate(_document(template, tag, patch))
        except ValidationError:
            outcomes["refused"] += 1
            continue
        _battle(swept, tag)  # raising here is the third outcome, and fails the test
        outcomes["played"] += 1
    assert outcomes, f"no built-in monster has a {tag} ability"
    print(tag, dict(outcomes))


@pytest.mark.parametrize("tag", ["breath_weapon", "disease", "energy_drain", "paralysis", "poison", "regeneration"])
def test_the_sweep_battle_reaches_the_reader_of_each_tag(tag):
    """The sweep's battle against an unchanged copy of each monster reaches the tag's reader, so a play outcome counts.

    A manual ability is never read in a battle, so its monster isn't counted.
    """
    unreached = set()
    for template in load_monsters().monsters:
        ability = template.ability(tag)
        if ability is None or ability.manual:
            continue
        events = _battle(MonsterTemplate.model_validate(_document(template, tag, {})), tag)
        if not _reached(template, tag, events):
            unreached.add(template.id)
    assert not unreached


@pytest.mark.parametrize(
    ("tag", "template_id", "patch"),
    [
        ("breath_weapon", "red_dragon", {"uses_per_day": "3"}),
        ("breath_weapon", "red_dragon", {"shape": "cone", "radius_feet": "ten"}),
        ("breath_weapon", "hellhound_3", {"per_round_chance_in_six": " 2 ", "side_feet": "ten"}),
        ("energy_drain", "wight", {"levels": "2", "xp_policy": "halfway"}),
        ("paralysis", "ghoul", {"unit": "round", "duration": "1d4", "unaffected": "elf"}),
        ("paralysis", "ghoul", {"duration": "lots", "vector": "gaze"}),
        ("poison", "giant_rattler", {"save_modifier": "-2", "outcome": ("anything",)}),
        ("regeneration", "troll", {"blocked_by": "fire"}),
        ("charm", "harpy", {"saves": "lots"}),
    ],
)
def test_params_that_play_reads_or_ignores_still_load(tag, template_id, patch):
    """A value `int()` reads, a key the readers ignore, and an ability a battle never reads all load as before."""
    template = MonsterTemplate.model_validate(_document(load_monsters().get(template_id), tag, patch))
    assert template.ability(tag) is not None


@pytest.mark.parametrize(
    ("tag", "template_id", "patch", "message"),
    [
        ("breath_weapon", "red_dragon", {"uses_per_day": "three"}, "uses_per_day param has to be a whole number"),
        ("breath_weapon", "red_dragon", {"length_feet": ("a", "b")}, "length_feet param has to be a whole number"),
        ("breath_weapon", "sea_dragon", {"range_feet": "far"}, "range_feet param has to be a whole number"),
        ("breath_weapon", "red_dragon", {"shape": "sphere", "radius_feet": "ten"}, "radius_feet param"),
        ("breath_weapon", "red_dragon", {"shape": "cube", "side_feet": "ten"}, "side_feet param"),
        ("breath_weapon", "hellhound_3", {"per_round_chance_in_six": "two"}, "per_round_chance_in_six param"),
        ("energy_drain", "wight", {"levels": 0}, "levels param has to be at least 1"),
        ("energy_drain", "wight", {"xp_policy": "half"}, "xp_policy param"),
        ("paralysis", "ghoul", {"unit": "minute"}, "is not a valid TimeUnit"),
        ("paralysis", "ghoul", {"unaffected": 3}, "unaffected param has to be a list or a string"),
        ("poison", "giant_rattler", {"save_modifier": "plus two"}, "save_modifier param"),
        ("poison", "giant_rattler", {"onset_unit": "turn", "onset_amount": 1, "onset_dice": "1d4"}, "not both"),
        ("disease", "mummy", {"kind": ""}, "disease params"),
        ("regeneration", "troll", {"blocked_by": 5}, "blocked_by param has to be a list or a string"),
        ("regeneration", "troll", {"while_alive": "yes"}, "while_alive param has to be true or false"),
        ("paralysis", "ghoul", {"attacks_others": 2}, "attacks_others param has to be true or false"),
        ("surprise", "basilisk", {"meets_gaze": "yes"}, "meets_gaze param has to be true or false"),
        ("breath_weapon", "red_dragon", {"length_feet": True}, "length_feet param has to be a whole number"),
        (
            "initiative",
            "shrew_giant",
            {"second_attack_modifier": True},
            "second_attack_modifier param has to be a whole",
        ),
    ],
)
def test_a_param_play_cant_read_is_refused_with_the_tag_and_key(tag, template_id, patch, message):
    template = load_monsters().get(template_id)
    if tag == "disease":
        # The mummy's disease is manual, which a battle never reads, so this copy makes it one the battle applies.
        document = _document(template, tag, patch)
        for ability in document["abilities"]:
            if ability["tag"] == tag:
                ability["manual"] = False
    else:
        document = _document(template, tag, patch)
    with pytest.raises(ValidationError, match=f"the {tag} params can't be played") as refused:
        MonsterTemplate.model_validate(document)
    assert message in str(refused.value)


def _adventure_document(monster: dict) -> dict:
    level = {"number": 1, "width": 1, "height": 1, "entrance": [0, 0]}
    return {
        "name": "Sweep",
        "town": {"name": "Startingdale"},
        "dungeons": [{"id": "lair", "name": "Lair", "levels": [level]}],
        "monsters": [monster],
    }


def test_an_adventure_and_a_save_with_a_param_play_cant_read_are_refused_when_they_load():
    """The adventure is refused by `model_validate` and the save by `load_game`, before any battle (#418)."""
    good = _document(load_monsters().get("red_dragon"), "breath_weapon", {"uses_per_day": "3"})
    adventure = Adventure.model_validate(_adventure_document(good))
    bad = _document(load_monsters().get("red_dragon"), "breath_weapon", {"uses_per_day": "three"})
    with pytest.raises(ValidationError, match="uses_per_day") as refused:
        Adventure.model_validate(_adventure_document(bad))
    assert refused.value.error_count() == 1

    document = save_game(GameSession.new(Party(members=[_hero(3)]), adventure, seed=1))
    swapped = 0

    def swap(node):
        nonlocal swapped
        if isinstance(node, dict):
            if node.get("tag") == "breath_weapon" and node.get("params", {}).get("uses_per_day") == "3":
                node["params"]["uses_per_day"] = "three"
                swapped += 1
            for value in node.values():
                swap(value)
        elif isinstance(node, list):
            for value in node:
                swap(value)

    swap(document)
    assert swapped
    with pytest.raises(ContentValidationError):
        load_game(document)


def test_a_regeneration_blocked_by_one_element_as_a_string_blocks_that_element():
    """`blocked_by` of `"fire"` keeps fire damage from regenerating. Before, the string was read letter by letter."""
    template = MonsterTemplate.model_validate(
        _document(load_monsters().get("troll"), "regeneration", {"blocked_by": "fire"})
    )
    troll = spawn_monster(template, id="monster-0001", stream=RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM))
    events = deal_damage(troll, 3, source=DamageSource(kind="spell", element="fire"))
    events += deal_damage(troll, 2, source=DamageSource(kind="spell", element="acid"))
    dealt = [event for event in events if isinstance(event, DamageDealtEvent)]
    assert [event.non_regenerable for event in dealt] == [True, False]
    assert troll.nonregen_damage == 3


def _breathed_on(patch: dict[str, object]) -> set[str]:
    """The members of an eight-strong party that a red dragon, its breath reshaped by `patch`, breathes on."""
    template = MonsterTemplate.model_validate(_document(load_monsters().get("red_dragon"), "breath_weapon", patch))
    events = _battle(template, "breath_weapon", members=8)
    return {
        event.target_id for event in events if isinstance(event, SavingThrowRolledEvent) and event.category == "breath"
    }


CLOUD = {"shape": "cloud", "length_feet": None}


def test_a_cloud_spans_its_side_before_its_diameter_as_in_2_12():
    """A side wins over a diameter, so a shape 2.12.0 sized by its side keeps its size, and its diameter is unread."""
    assert _breathed_on({**CLOUD, "diameter_feet": 40, "side_feet": 10}) == _breathed_on({**CLOUD, "side_feet": 10})
    assert len(_breathed_on({**CLOUD, "side_feet": 10})) < len(_breathed_on({**CLOUD, "side_feet": 40}))
    assert _breathed_on({**CLOUD, "diameter_feet": "twenty", "side_feet": 20}) == _breathed_on(
        {**CLOUD, "side_feet": 20}
    )


def test_a_cloud_with_only_a_diameter_spans_that_diameter():
    assert _breathed_on({**CLOUD, "diameter_feet": 40}) == _breathed_on({**CLOUD, "side_feet": 40})
    with pytest.raises(ValidationError, match="diameter_feet param has to be a whole number"):
        MonsterTemplate.model_validate(
            _document(load_monsters().get("red_dragon"), "breath_weapon", {**CLOUD, "diameter_feet": "twenty"})
        )


HIT_TAGS = ("disease", "energy_drain", "paralysis", "poison")


def _shadowed(template: MonsterTemplate, tag: str, patch: dict[str, object], shadow: str) -> dict:
    """The template as a document whose first ability with `tag` is a copy with `patch`, gazing or manual.

    The copy is never one a hit uses, so it can hold params that play can't read. The template's own ability follows.
    """
    document = _document(template, tag, {})
    original = next(ability for ability in document["abilities"] if ability["tag"] == tag)
    params = {**original["params"], **patch}
    copy = {**original, "name": f"Shadow {original['name']}", "manual": shadow == "manual"}
    copy["params"] = {key: value for key, value in params.items() if value is not None}
    if shadow == "gaze":
        copy["params"]["vector"] = "gaze"
    original["manual"] = False
    document["abilities"] = [copy, *document["abilities"]]
    return document


@pytest.mark.slow
@pytest.mark.parametrize("shadow", ["gaze", "manual"])
@pytest.mark.parametrize("tag", HIT_TAGS)
def test_a_malformed_ability_a_hit_never_uses_loads_and_plays_ahead_of_the_one_it_uses(tag, shadow):
    """A hit uses the first touch ability that isn't manual, and the check covers exactly that one (#418 review)."""
    played = 0
    for template in load_monsters().monsters:
        if template.ability(tag) is None or not _carries(template, tag):
            continue
        for key in READ_KEYS[tag]:
            for value in MALFORMED:
                document = _shadowed(template, tag, {**COMPANIONS.get(key, {}), key: value}, shadow)
                swept = MonsterTemplate.model_validate(document)
                _battle(swept, tag)
                played += 1
    assert played


def _carries(template: MonsterTemplate, tag: str) -> bool:
    return any(tag in attack.effects for routine in template.attacks for attack in routine.attacks)


@pytest.mark.parametrize("shadow", ["gaze", "manual"])
def test_a_wights_touch_drains_by_its_touch_ability_not_by_one_ahead_of_it(shadow):
    """A gazing or manual drain of `"two"` levels ahead of the touch drain used to raise from `execute`.

    A valid gazing drain of 2 ahead of it used to set how many levels the touch took.
    """
    wight = load_monsters().get("wight")
    for levels in ("two", 2):
        template = MonsterTemplate.model_validate(_shadowed(wight, "energy_drain", {"levels": levels}, shadow))
        drained = [event for event in _battle(template, "energy_drain") if isinstance(event, LevelDrainedEvent)]
        assert drained
        assert {event.levels_lost for event in drained} == {1}


def test_a_ghouls_paralysis_lasts_as_its_touch_ability_says():
    """The paralysis a hit attaches takes its unit from the touch ability, not from a gazing one ahead of it."""
    ghoul = load_monsters().get("ghoul")
    template = MonsterTemplate.model_validate(_shadowed(ghoul, "paralysis", {"unit": "day", "duration": "9d9"}, "gaze"))
    game, _ = _play(template, "paralysis")
    effects = game.ledger.active_on(game.party.members[0].id, "paralysis")
    assert effects
    for effect in effects:
        rounds = effect.expires_round - effect.attached_round
        assert rounds % ROUNDS_PER_TURN == 0 and 2 <= rounds // ROUNDS_PER_TURN <= 8, "2d4 turns, not 9d9 days"
