"""A kernel function checks its arguments before its first draw (issues #162, #166, #167, and #849).

The rule is in the agent guide: a kernel function raises `ValueError` from the call for a bad
argument, so a refused call costs no draws, no time, and no state, and never returns a
plausible-looking result. Each test here passes one bad argument, and checks the error, the random
stream's position, and the state the call could have changed.
"""

import signal
from contextlib import contextmanager

import pytest

from osrlib.core.abilities import (
    AbilityAdjustment,
    AbilityScore,
    ability_check,
    adjustment_limits,
    open_doors_check,
    validate_adjustment,
)
from osrlib.core.alignment import Alignment
from osrlib.core.character import (
    CHARACTER_CREATION_STREAM,
    choose_starting_spells,
    create_character,
    roll_hit_points,
)
from osrlib.core.classes import (
    apply_xp,
    detection_chance,
    detection_check,
    drain_levels,
    level_title,
    thief_skill_check,
)
from osrlib.core.clock import GameClock, TimeUnit
from osrlib.core.combat import (
    COMBAT_STREAM,
    AttackContext,
    DamageSource,
    MoraleTracker,
    Participant,
    SaveCategory,
    TargetingMode,
    check_morale,
    deal_damage,
    drain_monster_hd,
    falling_damage,
    resolve_attack,
    resolve_breath,
    resolve_gaze,
    resolve_splash_attack,
    roll_initiative,
    roll_reaction,
    saving_throw,
    select_targets,
)
from osrlib.core.effects import EffectDefinition, EffectsLedger
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, MonsterCatalog, spawn_monster
from osrlib.core.npc import generate_npc_party, npc_defeat_xp
from osrlib.core.rng import RngStream, RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import select_encounter_individuals
from osrlib.core.treasure import (
    TREASURE_STREAM,
    MagicItemType,
    generate_magic_item,
    generate_treasure_entries,
    generate_unguarded_treasure,
    instantiate_magic_item,
    roll_room_contents,
)
from osrlib.crawl.dungeon import AreaSpec, LevelSpec
from osrlib.crawl.stocking import stock_area, stock_level
from osrlib.data import load_classes, load_encounter_tables, load_equipment, load_monsters, load_spells


def stream_for(key: str, seed: int = 1) -> RngStream:
    return RngStreams(master_seed=seed).get(key)


def hero(class_id: str = "fighter", seed: int = 7, **choices):
    """Roll a first-level character. `choices` go to `create_character`."""
    return create_character(
        name="Hild",
        class_id=class_id,
        alignment=Alignment.LAWFUL,
        ruleset=Ruleset(),
        stream=stream_for(CHARACTER_CREATION_STREAM, seed),
        **choices,
    ).character


def monster(template_id: str, monster_id: str = "monster-0001"):
    return spawn_monster(load_monsters().get(template_id), id=monster_id, stream=stream_for(MONSTER_SPAWN_STREAM, 3))


@contextmanager
def refused(stream: RngStream | None = None, match: str | None = None):
    """Expect `ValueError`, and check that `stream` is where it was."""
    before = stream.export_state() if stream is not None else None
    with pytest.raises(ValueError, match=match):
        yield
    if stream is not None:
        assert stream.export_state() == before, "the refused call drew from the stream"


@contextmanager
def within(seconds: int = 5):
    """Fail the test instead of hanging when the call under test never returns."""

    def give_up(*_):
        raise TimeoutError(f"still running after {seconds} seconds")

    previous = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# ---------------------------------------------------------------------- create_character (#166, item 1)


@pytest.mark.parametrize(
    ("class_id", "choices"),
    [
        ("fighter", {"extra_languages": ["klingon"]}),
        ("magic_user", {"starting_spell_ids": ["wish"]}),
        ("magic_user", {"starting_spell_ids": ["sleep", "magic_missile"]}),
        ("fighter", {"starting_spell_ids": ["sleep"]}),
        ("fighter", {"purchases": [("vorpal_blade", 1)]}),
        ("fighter", {"equip_ids": ["sword"]}),
    ],
    ids=[
        "an unknown language",
        "an unknown spell",
        "more spells than the book starts with",
        "a spell for a class with no book",
        "an unknown item",
        "an item to equip that isn't bought",
    ],
)
def test_create_character_refuses_a_bad_choice_before_it_rolls(class_id, choices):
    stream = stream_for(CHARACTER_CREATION_STREAM, 2)
    with refused(stream):
        create_character(
            name="Rurik", class_id=class_id, alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream, **choices
        )


def test_create_character_still_accepts_good_choices():
    mage = hero("magic_user", starting_spell_ids=["sleep"], purchases=[("dagger", 1)], equip_ids=["dagger"])
    assert mage.spell_book == ("sleep",)


# ---------------------------------------------------------------------- attacks (#166, items 2 to 4)


def test_resolve_attack_refuses_a_damage_option_the_attack_lacks():
    swarm, goblin = monster("insect_swarm_2"), monster("goblin", "monster-0002")
    attack = swarm.template.attacks[0].attacks[0]
    assert len(attack.fixed_damage_options) == 2
    stream = stream_for(COMBAT_STREAM)
    for option in (2, 5, -1):
        with refused(stream):
            resolve_attack(
                swarm,
                goblin,
                attack,
                context=AttackContext(fixed_damage_option=option),
                ruleset=Ruleset(),
                stream=stream,
            )


def test_resolve_attack_refuses_an_item_that_cant_deal_damage():
    stream = stream_for(COMBAT_STREAM)
    with refused(stream):
        resolve_attack(
            monster("goblin"),
            monster("orc", "monster-0002"),
            load_equipment().get("lantern"),
            context=AttackContext(),
            ruleset=Ruleset(),
            stream=stream,
        )


def test_resolve_splash_attack_refuses_an_item_that_doesnt_splash():
    goblin, ogre = monster("goblin"), monster("ogre", "monster-0002")
    stream = stream_for(COMBAT_STREAM)
    ledger = EffectsLedger()
    for item_id in ("torch", "sword"):
        with refused(stream):
            resolve_splash_attack(
                goblin,
                ogre,
                load_equipment().get(item_id),
                context=AttackContext(),
                ruleset=Ruleset(),
                stream=stream,
                ledger=ledger,
                clock=GameClock(),
                allocator=IdAllocator(),
                registry={goblin.id: goblin, ogre.id: ogre},
            )
    assert ledger.effects == []
    assert ogre.current_hp == ogre.max_hp


@pytest.mark.parametrize("item_id", ["oil_flask", "holy_water"])
def test_resolve_splash_attack_still_takes_oil_and_holy_water(item_id):
    goblin, ogre = monster("goblin"), monster("ogre", "monster-0002")
    result = resolve_splash_attack(
        goblin,
        ogre,
        load_equipment().get(item_id),
        context=AttackContext(),
        ruleset=Ruleset(),
        stream=stream_for(COMBAT_STREAM),
        ledger=EffectsLedger(),
        clock=GameClock(),
        allocator=IdAllocator(),
        registry={goblin.id: goblin, ogre.id: ogre},
    )
    assert result.attack_roll is not None


# ---------------------------------------------------------------------- calls that never returned (#166, items 5 and 6)


def test_roll_initiative_refuses_two_participants_with_one_key():
    stream = stream_for(COMBAT_STREAM)
    for ruleset in (Ruleset(individual_initiative=True), Ruleset()):
        with within(), refused(stream):
            roll_initiative(
                [Participant(key="a", side="party"), Participant(key="a", side="monsters")],
                ruleset=ruleset,
                stream=stream,
            )


def test_generate_magic_item_refuses_to_exclude_every_kind():
    stream = stream_for(TREASURE_STREAM, 9)
    with within(), refused(stream):
        generate_magic_item(None, tier="basic", stream=stream, allocator=IdAllocator(), exclude=tuple(MagicItemType))


def test_generate_magic_item_still_excludes_some_kinds():
    keep = MagicItemType.POTION
    exclude = tuple(kind for kind in MagicItemType if kind is not keep)
    with within():
        generated = generate_magic_item(
            None, tier="basic", stream=stream_for(TREASURE_STREAM, 9), allocator=IdAllocator(), exclude=exclude
        )
    assert generated is not None


# ---------------------------------------------------------------------- RngStream.randbelow (#166, item 7)


def test_randbelow_names_its_limit():
    stream = stream_for("combat")
    assert 0 <= stream.randbelow(2**64) < 2**64
    with refused(stream, match="64"):
        stream.randbelow(2**64 + 1)
    for bound in (0, -1):
        with refused(stream):
            stream.randbelow(bound)


# ---------------------------------------------------------------------- counts (#162 items 1 and 2, #166 items 8 to 10)


@pytest.mark.parametrize("count", [0, -1])
def test_select_targets_refuses_a_count_below_one(count):
    goblins = [monster("goblin", f"monster-000{number}") for number in (1, 2, 3)]
    stream = stream_for(COMBAT_STREAM)
    with refused(stream):
        select_targets(TargetingMode.UP_TO_N, goblins, stream=stream, count=count)


def test_select_targets_refuses_up_to_n_with_no_count():
    goblins = [monster("goblin", f"monster-000{number}") for number in (1, 2, 3)]
    stream = stream_for(COMBAT_STREAM)
    with refused(stream, match="count"):
        select_targets(TargetingMode.UP_TO_N, goblins, stream=stream)


def test_select_encounter_individuals_refuses_a_negative_count():
    entry = load_encounter_tables().for_level(1).rows[0].entry
    stream = stream_for("wandering", 5)
    with refused(stream):
        select_encounter_individuals(entry, -2, stream)
    assert select_encounter_individuals(entry, 0, stream) == []


@pytest.mark.parametrize("levels", [0, -1])
def test_drain_monster_hd_refuses_levels_below_one(levels):
    ogre = monster("ogre")
    before = (ogre.hit_dice_count, ogre.current_hp, ogre.max_hp)
    stream = stream_for("advancement")
    with refused(stream):
        drain_monster_hd(ogre, levels=levels, stream=stream)
    assert (ogre.hit_dice_count, ogre.current_hp, ogre.max_hp) == before


@pytest.mark.parametrize("count", [0, -3])
def test_generate_npc_party_refuses_a_count_below_one(count):
    streams = RngStreams(master_seed=1)
    npc, treasure = streams.get("npc"), streams.get("treasure")
    treasure_before = treasure.export_state()
    with refused(npc):
        generate_npc_party("basic", count=count, npc_stream=npc, treasure_stream=treasure, allocator=IdAllocator())
    assert treasure.export_state() == treasure_before


def test_generate_npc_party_refuses_an_unknown_kind():
    streams = RngStreams(master_seed=1)
    npc, treasure = streams.get("npc"), streams.get("treasure")
    allocator = IdAllocator()
    with refused(npc, match="wizards"):
        generate_npc_party("wizards", count=3, npc_stream=npc, treasure_stream=treasure, allocator=allocator)
    assert allocator.allocate("monster") == IdAllocator().allocate("monster"), "the refused call used up an id"


def chimera_breathing(damage: str):
    """A chimera whose breath deals `damage`, spawned from a copy of the built-in template.

    The ability and the template are built with `model_construct`, which skips validation, because `MonsterAbility`
    refuses a breath whose damage can't be rolled. `resolve_breath` checks its argument all the same, as every kernel
    function does.
    """
    template = load_monsters().get("chimera")
    abilities = tuple(
        type(ability).model_construct(**{**ability.__dict__, "params": {**ability.params, "damage": damage}})
        if ability.tag == "breath_weapon"
        else ability
        for ability in template.abilities
    )
    copy = type(template).model_construct(**{**template.__dict__, "id": "odd_chimera", "abilities": abilities})
    return spawn_monster(copy, id="monster-0009", stream=stream_for(MONSTER_SPAWN_STREAM, 3))


def test_resolve_breath_refuses_a_damage_expression_that_doesnt_parse():
    chimera = chimera_breathing("lots")
    goblins = [monster("goblin", "monster-0001"), monster("goblin", "monster-0002")]
    before = [goblin.current_hp for goblin in goblins]
    stream = stream_for(COMBAT_STREAM)
    with refused(stream, match="lots"):
        resolve_breath(chimera, goblins, ruleset=Ruleset(), stream=stream)
    assert chimera.breath_uses_today == 0
    assert [goblin.current_hp for goblin in goblins] == before


def test_resolve_breath_still_rolls_good_dice():
    chimera = chimera_breathing("3d6")
    resolve_breath(chimera, [monster("goblin")], ruleset=Ruleset(), stream=stream_for(COMBAT_STREAM))
    assert chimera.breath_uses_today == 1


# ---------------------------------------------------------------------- amounts and levels (#166, items 11 to 13)


def test_deal_damage_refuses_a_negative_amount():
    goblin = monster("goblin")
    before = goblin.current_hp
    with refused():
        deal_damage(goblin, -10, source=DamageSource())
    assert goblin.current_hp == before


@pytest.mark.parametrize("level", [-1, -4])
def test_npc_defeat_xp_refuses_a_negative_level(level):
    with refused(match="level"):
        npc_defeat_xp(level)


@pytest.mark.parametrize("level", [0, -1])
def test_level_title_refuses_a_level_below_one(level):
    with refused():
        level_title(load_classes().get("fighter"), level)


def test_level_title_past_the_last_title_is_still_none():
    fighter = load_classes().get("fighter")
    assert level_title(fighter, 1) == "Veteran"
    assert level_title(fighter, 14) is None


# ---------------------------------------------------------------------- another class's definition (#166, item 14)


def test_choose_starting_spells_refuses_another_classs_definition():
    fighter = hero()
    with refused():
        choose_starting_spells(fighter, load_classes().get("magic_user"), load_spells(), ["sleep"])
    assert fighter.spell_book == ()


def test_thief_skill_check_refuses_another_classs_definition():
    fighter = hero()
    stream = stream_for("exploration")
    with refused(stream):
        thief_skill_check(fighter, load_classes().get("thief"), "open_locks", stream=stream)


def test_detection_chance_refuses_another_classs_definition():
    with refused():
        detection_chance(hero(), load_classes().get("elf"), "secret_doors")


# ---------------------------------------------------------------------- validate_adjustment (#166, item 15)


def test_validate_adjustment_refuses_a_missing_score():
    trade = AbilityAdjustment(lowered={AbilityScore.INT: 2}, raised={AbilityScore.STR: 1})
    with refused(match="int"):
        validate_adjustment({AbilityScore.STR: 12}, trade, (AbilityScore.STR,))


@pytest.mark.parametrize("score", [0, 2, 19, 30])
def test_validate_adjustment_refuses_scores_no_character_can_roll(score):
    with refused():
        validate_adjustment({ability: score for ability in AbilityScore}, AbilityAdjustment(), (AbilityScore.STR,))


def test_validate_adjustment_still_judges_a_legal_trade():
    scores = {ability: 12 for ability in AbilityScore}
    trade = AbilityAdjustment(lowered={AbilityScore.INT: 2}, raised={AbilityScore.STR: 1})
    assert validate_adjustment(scores, trade, (AbilityScore.STR,)) == []


# ---------------------------------------------------------------------- adjustment_limits (#358)


def test_adjustment_limits_refuses_a_missing_score():
    with refused(match="int"):
        adjustment_limits({AbilityScore.STR: 12}, (AbilityScore.STR,))


@pytest.mark.parametrize("score", [0, 2, 19, 30])
def test_adjustment_limits_refuses_scores_no_character_can_roll(score):
    with refused():
        adjustment_limits({ability: score for ability in AbilityScore}, (AbilityScore.STR,))


# ---------------------------------------------------------------------- stock_area (#167, item 12)


@pytest.mark.parametrize("level", [0, -3])
@pytest.mark.parametrize("seed", [0, 7])
def test_stock_area_refuses_a_level_below_one(level, seed):
    stream = RngStream.from_seed_material(seed, "stocking")
    with refused(stream):
        stock_area(level, catalog=load_monsters(), stream=stream)


@pytest.mark.parametrize("seed", [0, 7])
def test_stock_area_refuses_a_catalog_without_the_tables_monsters(seed):
    stream = RngStream.from_seed_material(seed, "stocking")
    with refused(stream):
        stock_area(1, catalog=MonsterCatalog(monsters=()), stream=stream)


# ------------------------------------------------- the room-contents table argument (#692)

BAD_CONTENTS_TABLES = ["x", 6, {"rows": ()}]


@pytest.mark.parametrize("bad", BAD_CONTENTS_TABLES)
def test_roll_room_contents_refuses_a_table_that_isnt_a_stocking_table(bad):
    stream = stream_for(TREASURE_STREAM)
    with refused(stream, match="StockingTable"):
        roll_room_contents(stream, table=bad)


@pytest.mark.parametrize("bad", BAD_CONTENTS_TABLES)
def test_stock_area_refuses_a_contents_table_that_isnt_a_stocking_table(bad):
    stream = RngStream.from_seed_material(7, "stocking")
    with refused(stream, match="StockingTable"):
        stock_area(1, catalog=load_monsters(), stream=stream, contents_table=bad)


@pytest.mark.parametrize("keyed", [False, True])
@pytest.mark.parametrize("bad", BAD_CONTENTS_TABLES)
def test_stock_level_refuses_a_contents_table_that_isnt_a_stocking_table(bad, keyed):
    from osrlib.crawl.dungeon import AreaTreasureSpec

    treasure = AreaTreasureSpec(unguarded=True) if keyed else None
    level = LevelSpec(
        number=1, width=2, height=1, entrance=(0, 0), areas=(AreaSpec(id="a", cells=((1, 0),), treasure=treasure),)
    )
    stream = RngStream.from_seed_material(7, "stocking")
    with refused(stream, match="StockingTable"):
        stock_level(level, catalog=load_monsters(), stream=stream, contents_table=bad)


# ------------------------------------------------- arguments of the wrong type (#849)
#
# A kernel function that draws refuses an argument of the wrong type before its first draw, so the call raises
# `ValueError` with the stream where it was, instead of drawing and then failing with another exception or returning a
# result built on the bad value. A boolean isn't an integer, although Python counts `True` as 1.

NOT_AN_INT = [None, 2.5, "7", True]
NOT_AN_OPTIONAL_INT = [2.5, "7", True]
NOT_A_STRING = [None, 7, b"goblins"]
NOT_A_BOOL = [None, "yes", 1]


def a_case(name, stream_keys, call):
    """A wrong-type case: `call(streams, bad)` makes the call, and `stream_keys` name the streams it may not move."""
    return pytest.param(stream_keys, call, id=name)


def mage():
    return create_character(
        name="Ysolde",
        class_id="magic_user",
        alignment=Alignment.LAWFUL,
        ruleset=Ruleset(),
        stream=stream_for(CHARACTER_CREATION_STREAM, 4),
        starting_spell_ids=["magic_missile"],
    ).character


def cast_magic_missile(streams, *, reversed=False, targets=..., scroll=False):
    from osrlib.core.spells import MemorizedSpell, cast_from_scroll, cast_spell, caster_profile

    caster = mage()
    caster.memorized_spells = (MemorizedSpell(spell_id="magic_missile"),)
    goblin = monster("goblin")
    shared = {
        "reversed": reversed,
        "targets": [goblin] if targets is ... else targets,
        "ledger": EffectsLedger(),
        "clock": GameClock(),
        "allocator": IdAllocator(),
        "registry": {caster.id: caster, goblin.id: goblin},
        "ruleset": Ruleset(),
        "stream": streams.get("magic"),
        "effects_stream": streams.get("effects"),
    }
    spell = load_spells().get("magic_missile")
    if scroll:
        return cast_from_scroll(caster, spell, "missiles", **shared)
    profile = caster_profile(load_classes().get("magic_user"))
    return cast_spell(caster, spell, "missiles", profile=profile, **shared)


def turn(streams, candidates):
    from osrlib.core.spells import turn_undead

    cleric = hero("cleric")
    return turn_undead(
        cleric,
        load_classes().get("cleric"),
        candidates,
        ledger=EffectsLedger(),
        clock=GameClock(),
        allocator=IdAllocator(),
        registry={},
        stream=streams.get("magic"),
    )


TURNING_REFUSES = [None, 3, [3], ["monster-0001"], [monster("skeleton"), "monster-0002"], [hero(), None]]


def test_turn_undead_passes_over_a_character_among_the_candidates():
    """An NPC adventurer standing with the undead is a valid candidate that changes neither the dice nor the result."""
    outcomes = []
    for bystanders in ([], [hero(), hero("cleric")]):
        streams = RngStreams(master_seed=12)
        result = turn(streams, [*bystanders, monster("skeleton"), monster("skeleton", "monster-0002")])
        outcomes.append((result, streams.get("magic").export_state()))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0].affected_ids == ("monster-0001", "monster-0002")


def test_turn_undead_at_characters_alone_fails_after_one_roll():
    streams, expected = RngStreams(master_seed=12), RngStreams(master_seed=12)
    result = turn(streams, (hero(),))
    assert result.roll == expected.get("magic").randbelow(6) + expected.get("magic").randbelow(6) + 2
    assert (result.outcomes, result.hd_pool, result.affected_ids) == ((), None, ())
    assert streams.get("magic").export_state() == expected.get("magic").export_state()


def int_cases(name, keys, call):
    return [a_case(f"{name}={bad!r}", keys, lambda streams, bad=bad: call(streams, bad)) for bad in NOT_AN_INT]


def str_cases(name, keys, call, bads=NOT_A_STRING):
    return [a_case(f"{name}={bad!r}", keys, lambda streams, bad=bad: call(streams, bad)) for bad in bads]


def bool_cases(name, keys, call):
    return [a_case(f"{name}={bad!r}", keys, lambda streams, bad=bad: call(streams, bad)) for bad in NOT_A_BOOL]


def list_cases(name, keys, call, bads):
    return [a_case(f"{name}={bad!r}", keys, lambda streams, bad=bad: call(streams, bad)) for bad in bads]


C = ("combat",)
WRONG_TYPES = [
    # check_morale and MoraleTracker.check: the two arguments #849 reproduced, and the rest.
    *str_cases("check_morale subject", C, lambda s, bad: check_morale(bad, 7, stream=s.get("combat"))),
    *int_cases("check_morale score", C, lambda s, bad: check_morale("goblins", bad, stream=s.get("combat"))),
    *int_cases(
        "check_morale modifier", C, lambda s, bad: check_morale("goblins", 7, modifier=bad, stream=s.get("combat"))
    ),
    *str_cases("MoraleTracker.check subject", C, lambda s, bad: MoraleTracker().check(bad, 7, stream=s.get("combat"))),
    *list_cases(
        "MoraleTracker.check subject",
        C,
        lambda s, bad: MoraleTracker().check(bad, 7, stream=s.get("combat")),
        [["goblins"]],
    ),
    *int_cases(
        "MoraleTracker.check modifier",
        C,
        lambda s, bad: MoraleTracker().check("goblins", 7, modifier=bad, stream=s.get("combat")),
    ),
    # generate_npc_party: #849's other reproduction. Neither stream moves.
    *int_cases(
        "generate_npc_party count",
        ("npc", "treasure"),
        lambda s, bad: generate_npc_party(
            "basic", count=bad, npc_stream=s.get("npc"), treasure_stream=s.get("treasure"), allocator=IdAllocator()
        ),
    ),
    # The rest of the audit of osrlib.core's drawing functions.
    *int_cases("ability_check score", ("x",), lambda s, bad: ability_check(bad, s.get("x"))),
    *int_cases("ability_check modifier", ("x",), lambda s, bad: ability_check(12, s.get("x"), modifier=bad)),
    *int_cases("open_doors_check chance", ("x",), lambda s, bad: open_doors_check(bad, s.get("x"))),
    *int_cases(
        "roll_hit_points con_modifier",
        ("x",),
        lambda s, bad: roll_hit_points(load_classes().get("fighter"), bad, Ruleset(), s.get("x")),
    ),
    *str_cases(
        "create_character name",
        ("x",),
        lambda s, bad: create_character(
            name=bad, class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=s.get("x")
        ),
        [7, b"Rurik", ["Rurik"]],
    ),
    *str_cases(
        "create_character alignment",
        ("x",),
        lambda s, bad: create_character(
            name="Rurik", class_id="fighter", alignment=bad, ruleset=Ruleset(), stream=s.get("x")
        ),
        [None, 3, "lawful_good"],
    ),
    *[
        case
        for choice in ("starting_spell_ids", "extra_languages", "equip_ids")
        for case in list_cases(
            f"create_character {choice}",
            ("x",),
            lambda s, bad, choice=choice: create_character(
                name="Rurik",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=s.get("x"),
                **{choice: bad},
            ),
            [None, "dagger", [3]],
        )
    ],
    *list_cases(
        "create_character purchases",
        ("x",),
        lambda s, bad: create_character(
            name="Rurik",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=s.get("x"),
            purchases=bad,
        ),
        [None, [("dagger", "1")], [("dagger", True)], [(3, 1)], ["dagger"], [("dagger", 1, 1)]],
    ),
    *int_cases(
        "apply_xp award",
        ("x",),
        lambda s, bad: apply_xp(hero(), load_classes().get("fighter"), bad, s.get("x")),
    ),
    *int_cases("detection_check chance_in_six", ("x",), lambda s, bad: detection_check(bad, stream=s.get("x"))),
    *int_cases(
        "drain_levels levels",
        ("x",),
        lambda s, bad: drain_levels(
            hero(), load_classes().get("fighter"), levels=bad, xp_policy="halfway", stream=s.get("x")
        ),
    ),
    *str_cases(
        "drain_levels spawn_consequence",
        ("x",),
        lambda s, bad: drain_levels(
            hero(),
            load_classes().get("fighter"),
            xp_policy="halfway",
            stream=s.get("x"),
            spawn_consequence=bad,
        ),
        [7, b"wight", ["wight"]],
    ),
    *int_cases(
        "thief_skill_check modifier_pct",
        ("x",),
        lambda s, bad: thief_skill_check(
            hero("thief"), load_classes().get("thief"), "climb_sheer_surfaces", modifier_pct=bad, stream=s.get("x")
        ),
    ),
    *str_cases(
        "thief_skill_check skill",
        ("x",),
        lambda s, bad: thief_skill_check(hero("thief"), load_classes().get("thief"), bad, stream=s.get("x")),
        [None, 7, ["hear_noise"]],
    ),
    *int_cases("deal_damage amount", ("x",), lambda s, bad: deal_damage(monster("goblin"), bad, source=DamageSource())),
    *str_cases(
        "deal_damage attacker_id",
        ("x",),
        lambda s, bad: deal_damage(monster("goblin"), 1, source=DamageSource(), attacker_id=bad),
        [7, b"pc-1"],
    ),
    *list_cases(
        "deal_damage rolls",
        ("x",),
        lambda s, bad: deal_damage(monster("goblin"), 1, source=DamageSource(), rolls=bad),
        [None, (2.5,), ("1",), (True,)],
    ),
    *bool_cases(
        "deal_damage halved_by_save",
        ("x",),
        lambda s, bad: deal_damage(monster("goblin"), 1, source=DamageSource(), halved_by_save=bad),
    ),
    *int_cases(
        "drain_monster_hd levels",
        ("x",),
        lambda s, bad: drain_monster_hd(monster("ogre"), levels=bad, stream=s.get("x")),
    ),
    *int_cases("falling_damage feet", ("x",), lambda s, bad: falling_damage(bad, s.get("x"))),
    *list_cases(
        "roll_initiative participants",
        C,
        lambda s, bad: roll_initiative(bad, ruleset=Ruleset(), stream=s.get("combat")),
        [None, ["a"], [Participant(key="a", side="party"), 3]],
    ),
    *int_cases("roll_reaction modifier", C, lambda s, bad: roll_reaction(modifier=bad, stream=s.get("combat"))),
    *str_cases(
        "saving_throw category",
        C,
        lambda s, bad: saving_throw(monster("goblin"), bad, stream=s.get("combat")),
        [None, 3, "luck"],
    ),
    *int_cases(
        "saving_throw modifier",
        C,
        lambda s, bad: saving_throw(monster("goblin"), SaveCategory.SPELLS, modifier=bad, stream=s.get("combat")),
    ),
    *bool_cases(
        "saving_throw magical",
        C,
        lambda s, bad: saving_throw(monster("goblin"), SaveCategory.SPELLS, magical=bad, stream=s.get("combat")),
    ),
    *str_cases(
        "saving_throw element",
        C,
        lambda s, bad: saving_throw(monster("goblin"), SaveCategory.SPELLS, element=bad, stream=s.get("combat")),
        [7, b"fire", ["fire"]],
    ),
    *list_cases(
        "select_targets candidates",
        C,
        lambda s, bad: select_targets(TargetingMode.UP_TO_N, bad, stream=s.get("combat"), count_dice="1d2"),
        [None, [3], [monster("goblin"), "monster-0002"]],
    ),
    *str_cases(
        "select_targets count_dice",
        C,
        lambda s, bad: select_targets(
            TargetingMode.UP_TO_N, [monster("goblin")], stream=s.get("combat"), count_dice=bad
        ),
        [7, b"1d2", "lots"],
    ),
    *[
        case
        for option in ("count", "hd_budget")
        for case in list_cases(
            f"select_targets {option}",
            C,
            lambda s, bad, option=option: select_targets(
                TargetingMode.UP_TO_N, [monster("goblin")], stream=s.get("combat"), count_dice="1d2", **{option: bad}
            ),
            NOT_AN_OPTIONAL_INT,
        )
    ],
    *list_cases(
        "resolve_breath targets",
        C,
        lambda s, bad: resolve_breath(monster("red_dragon"), bad, ruleset=Ruleset(), stream=s.get("combat")),
        [None, [3], [monster("goblin", "monster-0002"), "monster-0003"]],
    ),
    *list_cases(
        "resolve_gaze engaged",
        C,
        lambda s, bad: resolve_gaze(
            monster("medusa"),
            bad,
            stream=s.get("combat"),
            ledger=EffectsLedger(),
            clock=GameClock(),
            allocator=IdAllocator(),
            registry={},
        ),
        [None, [3], [monster("goblin", "monster-0002"), "monster-0003"]],
    ),
    *str_cases(
        "EffectsLedger.attach target_ref",
        ("effects",),
        lambda s, bad: EffectsLedger().attach(
            EffectDefinition(kind="sleep", duration_unit=TimeUnit.TURN, duration_dice="1d4"),
            bad,
            clock=GameClock(),
            allocator=IdAllocator(),
            stream=s.get("effects"),
        ),
    ),
    *list_cases(
        "EffectsLedger.attach caster_level",
        ("effects",),
        lambda s, bad: EffectsLedger().attach(
            EffectDefinition(kind="sleep", duration_unit=TimeUnit.TURN, duration_dice="1d4"),
            "monster-0001",
            clock=GameClock(),
            allocator=IdAllocator(),
            stream=s.get("effects"),
            caster_level=bad,
        ),
        NOT_AN_OPTIONAL_INT,
    ),
    *int_cases(
        "EffectsLedger.advance n",
        ("effects",),
        lambda s, bad: EffectsLedger().advance(GameClock(), bad, TimeUnit.ROUND, {}, stream=s.get("effects")),
    ),
    *str_cases(
        "spawn_monster id",
        ("x",),
        lambda s, bad: spawn_monster(load_monsters().get("goblin"), id=bad, stream=s.get("x")),
    ),
    *list_cases(
        "spawn_monster hit_points",
        ("x",),
        lambda s, bad: spawn_monster(load_monsters().get("goblin"), id="m-1", stream=s.get("x"), hit_points=bad),
        NOT_AN_OPTIONAL_INT,
    ),
    *int_cases(
        "select_encounter_individuals count",
        ("x",),
        lambda s, bad: select_encounter_individuals(
            load_encounter_tables().for_level(1).rows[0].entry, bad, s.get("x")
        ),
    ),
    *list_cases(
        "generate_magic_item category",
        ("x",),
        lambda s, bad: generate_magic_item(bad, tier="basic", stream=s.get("x"), allocator=IdAllocator()),
        [3, "spellbook"],
    ),
    *list_cases(
        "generate_magic_item exclude",
        ("x",),
        lambda s, bad: generate_magic_item(None, tier="basic", stream=s.get("x"), allocator=IdAllocator(), exclude=bad),
        [None, 3, ("spellbook",), (3,)],
    ),
    *int_cases(
        "generate_unguarded_treasure dungeon_level",
        ("x",),
        lambda s, bad: generate_unguarded_treasure(bad, tier="basic", stream=s.get("x"), allocator=IdAllocator()),
    ),
    *list_cases(
        "instantiate_magic_item params",
        ("x",),
        lambda s, bad: instantiate_magic_item(
            "sword_plus_1", tier="basic", stream=s.get("x"), allocator=IdAllocator(), params=bad
        ),
        [3, "x", [("quantity", 1)]],
    ),
    *list_cases(
        "generate_treasure_entries entries",
        ("x",),
        lambda s, bad: generate_treasure_entries(bad, tier="basic", stream=s.get("x"), allocator=IdAllocator()),
        [None, 3, [3]],
    ),
    *bool_cases("cast_spell reversed", ("magic", "effects"), lambda s, bad: cast_magic_missile(s, reversed=bad)),
    *list_cases(
        "cast_spell targets",
        ("magic", "effects"),
        lambda s, bad: cast_magic_missile(s, targets=bad),
        [None, 3, [3]],
    ),
    *bool_cases(
        "cast_from_scroll reversed",
        ("magic", "effects"),
        lambda s, bad: cast_magic_missile(s, reversed=bad, scroll=True),
    ),
    *list_cases(
        "cast_from_scroll targets",
        ("magic", "effects"),
        lambda s, bad: cast_magic_missile(s, targets=bad, scroll=True),
        [None, 3, [3]],
    ),
    *list_cases("turn_undead candidates", ("magic",), lambda s, bad: turn(s, bad), TURNING_REFUSES),
    *list_cases("RngStream.randbelow n", ("x",), lambda s, bad: s.get("x").randbelow(bad), [None, 2.5, "6", True]),
]


@pytest.mark.parametrize(("stream_keys", "call"), WRONG_TYPES)
def test_a_drawing_kernel_function_refuses_an_argument_of_the_wrong_type_before_it_draws(stream_keys, call):
    streams = RngStreams(master_seed=11)
    before = {key: streams.get(key).export_state() for key in stream_keys}
    with pytest.raises(ValueError):
        call(streams)
    assert {key: streams.get(key).export_state() for key in stream_keys} == before, "the refused call drew"


# ------------------------------------------------- collaborator arguments of the wrong type (#873)
#
# A stream, allocator, ledger, clock, registry, ruleset, or spell catalog of the wrong kind is refused with `ValueError`
# before the first draw, in every drawing function that takes one, instead of failing partway through.


def calls():
    """Each drawing kernel function with valid arguments: `name -> build(streams) -> (function, kwargs)`."""
    from osrlib.core import wilderness
    from osrlib.core.character import choose_class, roll_ability_scores, roll_starting_gold
    from osrlib.core.classes import level_up
    from osrlib.core.combat import (
        attack_roll,
        damage_roll,
        destroy_equipment,
        natural_healing,
        resolve_energy_drain,
    )
    from osrlib.core.dice import roll
    from osrlib.core.items import MagicItemInstance, SwordSentience, sword_control_check
    from osrlib.core.npc import (
        HighLevelPartyRow,
        generate_high_level_party,
        generate_npc_adventurer,
        roll_npc_class_and_level,
    )
    from osrlib.core.retainers import check_loyalty, roll_hiring_reaction
    from osrlib.core.spells import MemorizedSpell, cast_from_scroll, cast_spell, caster_profile, turn_undead
    from osrlib.core.tables import NpcPartyEncounterEntry, roll_encounter_row
    from osrlib.core.treasure import generate_treasure
    from osrlib.data import load_spells, load_treasure_tables

    def goblin_attack():
        goblin = monster("goblin")
        return goblin, monster("goblin", "monster-0002"), goblin.template.attacks[0].attacks[0]

    def scene():
        return {"ledger": EffectsLedger(), "clock": GameClock(), "allocator": IdAllocator(), "registry": {}}

    def missile_cast(s, *, scroll):
        caster = mage()
        caster.memorized_spells = (MemorizedSpell(spell_id="magic_missile"),)
        goblin = monster("goblin")
        kwargs = {
            "targets": [goblin],
            **scene(),
            "registry": {caster.id: caster, goblin.id: goblin},
            "ruleset": Ruleset(),
            "stream": s.get("magic"),
            "effects_stream": s.get("effects"),
            "mode": "missiles",
            "spell": load_spells().get("magic_missile"),
        }
        if scroll:
            return cast_from_scroll, {"reader": caster, **kwargs}
        return cast_spell, {"caster": caster, "profile": caster_profile(load_classes().get("magic_user")), **kwargs}

    def porter():
        from osrlib.core.character import Character

        return Character(
            name="Odo",
            class_id="normal_human",
            race="human",
            level=0,
            xp=1500,
            scores=dict.fromkeys(AbilityScore, 13),
            alignment=Alignment.LAWFUL,
            max_hp=3,
            current_hp=2,
        )

    def sword():
        sentience = SwordSentience(intelligence=12, ego=12, communication="speech", reading=True, alignment="chaotic")
        return MagicItemInstance(
            instance_id="magic-item-0001", template_id="sword_plus_1", base_item_id="sword", sentience=sentience
        )

    def fighter_at(xp):
        character = hero()
        character.xp = xp
        return character

    sleep = EffectDefinition(kind="sleep", duration_unit=TimeUnit.TURN, duration_dice="1d4")
    return {
        "ability_check": lambda s: (ability_check, {"score": 12, "stream": s.get("x")}),
        "open_doors_check": lambda s: (open_doors_check, {"chance": 2, "stream": s.get("x")}),
        "choose_class": lambda s: (
            choose_class,
            {
                "character": porter(),
                "definition": load_classes().get("fighter"),
                "ruleset": Ruleset(),
                "stream": s.get("x"),
            },
        ),
        "create_character": lambda s: (
            create_character,
            {
                "name": "Rurik",
                "class_id": "fighter",
                "alignment": Alignment.LAWFUL,
                "ruleset": Ruleset(),
                "stream": s.get("x"),
            },
        ),
        "roll_ability_scores": lambda s: (roll_ability_scores, {"stream": s.get("x")}),
        "roll_hit_points": lambda s: (
            roll_hit_points,
            {
                "definition": load_classes().get("fighter"),
                "con_modifier": 0,
                "ruleset": Ruleset(),
                "stream": s.get("x"),
            },
        ),
        "roll_starting_gold": lambda s: (roll_starting_gold, {"stream": s.get("x")}),
        "apply_xp": lambda s: (
            apply_xp,
            {"character": hero(), "definition": load_classes().get("fighter"), "award": 5000, "stream": s.get("x")},
        ),
        "detection_check": lambda s: (detection_check, {"chance_in_six": 2, "stream": s.get("x")}),
        "drain_levels": lambda s: (
            drain_levels,
            {
                "character": fighter_at(4000),
                "definition": load_classes().get("fighter"),
                "xp_policy": "halfway",
                "stream": s.get("x"),
            },
        ),
        "level_up": lambda s: (
            level_up,
            {"character": fighter_at(2000), "definition": load_classes().get("fighter"), "stream": s.get("x")},
        ),
        "thief_skill_check": lambda s: (
            thief_skill_check,
            {
                "character": hero("thief"),
                "definition": load_classes().get("thief"),
                "skill": "climb_sheer_surfaces",
                "stream": s.get("x"),
            },
        ),
        "MoraleTracker.check": lambda s: (
            MoraleTracker().check,
            {"subject": "goblins", "score": 7, "stream": s.get("x")},
        ),
        "attack_roll": lambda s: (
            attack_roll,
            dict(
                zip(("attacker", "defender", "attack"), goblin_attack(), strict=True),
                context=AttackContext(),
                ruleset=Ruleset(),
                stream=s.get("x"),
            ),
        ),
        "check_morale": lambda s: (check_morale, {"subject": "goblins", "score": 7, "stream": s.get("x")}),
        "damage_roll": lambda s: (
            damage_roll,
            dict(
                zip(("attacker", "attack"), goblin_attack()[::2], strict=True),
                context=AttackContext(),
                ruleset=Ruleset(),
                stream=s.get("x"),
            ),
        ),
        "deal_damage": lambda s: (
            deal_damage,
            {
                "target": monster("goblin"),
                "amount": 1,
                "source": DamageSource(),
                "clock": GameClock(),
                "ruleset": Ruleset(),
                "stream": s.get("x"),
            },
        ),
        "destroy_equipment": lambda s: (
            destroy_equipment,
            {"target": monster("goblin"), "ruleset": Ruleset(), "stream": s.get("x")},
        ),
        "drain_monster_hd": lambda s: (drain_monster_hd, {"monster": monster("ogre"), "stream": s.get("x")}),
        "falling_damage": lambda s: (falling_damage, {"feet": 30, "stream": s.get("x")}),
        "natural_healing": lambda s: (
            natural_healing,
            {"target": monster("goblin"), "stream": s.get("x"), "ledger": EffectsLedger()},
        ),
        "resolve_attack": lambda s: (
            resolve_attack,
            dict(
                zip(("attacker", "defender", "attack"), goblin_attack(), strict=True),
                context=AttackContext(),
                ruleset=Ruleset(),
                stream=s.get("x"),
                clock=GameClock(),
            ),
        ),
        "resolve_breath": lambda s: (
            resolve_breath,
            {
                "monster": monster("red_dragon"),
                "targets": [monster("goblin", "monster-0002")],
                "ruleset": Ruleset(),
                "stream": s.get("x"),
                "clock": GameClock(),
            },
        ),
        "resolve_energy_drain": lambda s: (
            resolve_energy_drain,
            {
                "attacker": monster("wight"),
                "target": monster("ogre", "monster-0002"),
                "stream": s.get("x"),
                "spell_catalog": load_spells(),
            },
        ),
        "resolve_gaze": lambda s: (
            resolve_gaze,
            {
                "gazer": monster("medusa"),
                "engaged": [monster("goblin", "monster-0002")],
                "stream": s.get("x"),
                **scene(),
            },
        ),
        "resolve_splash_attack": lambda s: (
            resolve_splash_attack,
            {
                "attacker": monster("goblin"),
                "defender": monster("ogre", "monster-0002"),
                "attack": load_equipment().get("oil_flask"),
                "context": AttackContext(),
                "ruleset": Ruleset(),
                "stream": s.get("x"),
                **scene(),
            },
        ),
        "roll_initiative": lambda s: (
            roll_initiative,
            {"participants": [Participant(key="a", side="party")], "ruleset": Ruleset(), "stream": s.get("x")},
        ),
        "roll_reaction": lambda s: (roll_reaction, {"stream": s.get("x")}),
        "saving_throw": lambda s: (
            saving_throw,
            {"target": monster("goblin"), "category": SaveCategory.SPELLS, "stream": s.get("x")},
        ),
        "select_targets": lambda s: (
            select_targets,
            {
                "mode": TargetingMode.UP_TO_N,
                "candidates": [monster("goblin")],
                "stream": s.get("x"),
                "count_dice": "1d2",
            },
        ),
        "roll": lambda s: (roll, {"expression": "1d6", "stream": s.get("x")}),
        "EffectsLedger.attach": lambda s: (
            EffectsLedger().attach,
            {
                "definition": sleep,
                "target_ref": "monster-0001",
                "clock": GameClock(),
                "allocator": IdAllocator(),
                "registry": {},
                "stream": s.get("x"),
            },
        ),
        "EffectsLedger.advance": lambda s: (
            EffectsLedger().advance,
            {
                "clock": GameClock(),
                "n": 1,
                "unit": TimeUnit.ROUND,
                "registry": {},
                "stream": s.get("x"),
                "allocator": IdAllocator(),
            },
        ),
        "sword_control_check": lambda s: (
            sword_control_check,
            {"character": hero(), "sword": sword(), "stream": s.get("x")},
        ),
        "spawn_monster": lambda s: (
            spawn_monster,
            {"template": load_monsters().get("goblin"), "id": "m-1", "stream": s.get("x")},
        ),
        "generate_npc_adventurer": lambda s: (
            generate_npc_adventurer,
            {"class_id": "fighter", "level": 2, "stream": s.get("x")},
        ),
        "generate_npc_party": lambda s: (
            generate_npc_party,
            {
                "kind": "basic",
                "count": 2,
                "npc_stream": s.get("x"),
                "treasure_stream": s.get("y"),
                "allocator": IdAllocator(),
            },
        ),
        "generate_high_level_party": lambda s: (
            generate_high_level_party,
            {
                "row": HighLevelPartyRow(
                    roll=7,
                    name="High-Level Fighter",
                    entry=NpcPartyEncounterEntry(party_kind="expert"),
                    count_fixed=3,
                    role_counts=(1, 2),
                ),
                "npc_stream": s.get("x"),
                "treasure_stream": s.get("y"),
                "allocator": IdAllocator(),
            },
        ),
        "roll_npc_class_and_level": lambda s: (roll_npc_class_and_level, {"kind": "basic", "stream": s.get("x")}),
        "check_loyalty": lambda s: (check_loyalty, {"retainer_id": "r", "loyalty": 7, "stream": s.get("x")}),
        "roll_hiring_reaction": lambda s: (
            roll_hiring_reaction,
            {"character_id": "c", "applicant_id": "a", "stream": s.get("x")},
        ),
        "cast_from_scroll": lambda s: missile_cast(s, scroll=True),
        "cast_spell": lambda s: missile_cast(s, scroll=False),
        "turn_undead": lambda s: (
            turn_undead,
            {
                "cleric": hero("cleric"),
                "definition": load_classes().get("cleric"),
                "candidates": [monster("skeleton")],
                "stream": s.get("x"),
                **scene(),
            },
        ),
        "roll_encounter_row": lambda s: (
            roll_encounter_row,
            {"table": load_encounter_tables().for_level(1), "stream": s.get("x")},
        ),
        "select_encounter_individuals": lambda s: (
            select_encounter_individuals,
            {"entry": load_encounter_tables().for_level(1).rows[0].entry, "count": 2, "stream": s.get("x")},
        ),
        "generate_magic_item": lambda s: (
            generate_magic_item,
            {"category": None, "tier": "basic", "stream": s.get("x"), "allocator": IdAllocator()},
        ),
        "generate_treasure": lambda s: (
            generate_treasure,
            {"treasure_type": "A", "tier": "basic", "stream": s.get("x"), "allocator": IdAllocator()},
        ),
        "generate_treasure_entries": lambda s: (
            generate_treasure_entries,
            {
                "entries": load_treasure_tables().treasure_types[0].entries,
                "tier": "basic",
                "stream": s.get("x"),
                "allocator": IdAllocator(),
            },
        ),
        "generate_unguarded_treasure": lambda s: (
            generate_unguarded_treasure,
            {"dungeon_level": 1, "tier": "basic", "stream": s.get("x"), "allocator": IdAllocator()},
        ),
        "instantiate_magic_item": lambda s: (
            instantiate_magic_item,
            {"item_id": "sword_plus_1", "tier": "basic", "stream": s.get("x"), "allocator": IdAllocator()},
        ),
        "roll_losing_direction": lambda s: (
            wilderness.roll_losing_direction,
            {"terrain": "swamp", "stream": s.get("x")},
        ),
        "roll_foraging": lambda s: (wilderness.roll_foraging, {"stream": s.get("x")}),
        "roll_encounter_hour": lambda s: (wilderness.roll_encounter_hour, {"stream": s.get("x")}),
        "roll_encounter_check": lambda s: (wilderness.roll_encounter_check, {"chance_in_six": 1, "stream": s.get("x")}),
        "roll_encounter_distance": lambda s: (
            wilderness.roll_encounter_distance,
            {"surprised": False, "stream": s.get("x")},
        ),
        "roll_wilderness_encounter": lambda s: (
            wilderness.roll_wilderness_encounter,
            {"terrain": "clear", "stream": s.get("x")},
        ),
        "roll_evasion": lambda s: (wilderness.roll_evasion, {"chance": 50, "stream": s.get("x")}),
        "roll_catch_up": lambda s: (
            wilderness.roll_catch_up,
            {"fleeing_rate": 30, "pursuit_rate": 60, "stream": s.get("x")},
        ),
        "roll_flight_direction": lambda s: (wilderness.roll_flight_direction, {"stream": s.get("x")}),
        "roll_room_contents": lambda s: (roll_room_contents, {"stream": s.get("x")}),
    }


CALLS = calls()
COLLABORATORS = (
    "stream",
    "npc_stream",
    "treasure_stream",
    "effects_stream",
    "allocator",
    "ledger",
    "clock",
    "registry",
    "ruleset",
    "spell_catalog",
)
WRONG_COLLABORATOR = {
    "allocator": "monster",
    "ledger": {},
    "clock": 0,
    "registry": [],
    "ruleset": "basic",
    "spell_catalog": [],
}


def default_of(function, argument):
    """The argument's default, or `"required"` when it has none."""
    import inspect

    parameter = inspect.signature(function).parameters[argument]
    return parameter.default if parameter.default is not inspect.Parameter.empty else "required"


def collaborator_cases():
    cases = []
    for name, build in CALLS.items():
        function, kwargs = build(RngStreams(master_seed=11))
        for argument in kwargs:
            if argument in COLLABORATORS:
                wrong = WRONG_COLLABORATOR.get(argument, "combat")
                for bad in (wrong,) if default_of(function, argument) is None else (None, wrong):
                    cases.append(pytest.param(name, argument, bad, id=f"{name} {argument}={bad!r}"))
    return cases


def test_the_collaborator_cases_cover_every_drawing_kernel_function():
    import importlib
    import inspect

    drawing = set()
    for module in ("abilities", "character", "classes", "combat", "dice", "effects", "items", "monsters", "npc"):
        drawing |= _drawing_members(importlib.import_module(f"osrlib.core.{module}"), inspect)
    for module in ("retainers", "spells", "tables", "treasure", "wilderness"):
        drawing |= _drawing_members(importlib.import_module(f"osrlib.core.{module}"), inspect)
    assert drawing == set(CALLS)


def _drawing_members(module, inspect):
    """The public functions and methods of `module` that take a stream they draw from."""
    found = set()
    for name in module.__all__:
        member = getattr(module, name)
        candidates = []
        if inspect.isfunction(member) and member.__module__ == module.__name__:
            candidates.append((name, member))
        elif inspect.isclass(member) and member.__module__ == module.__name__:
            candidates += [
                (f"{name}.{attribute}", value)
                for attribute, value in vars(member).items()
                if not attribute.startswith("_") and inspect.isfunction(value)
            ]
        for qualified, function in candidates:
            if {"stream", "npc_stream"} & set(inspect.signature(function).parameters):
                found.add(qualified)
    return found


@pytest.mark.parametrize("name", list(CALLS))
def test_the_collaborator_cases_are_valid_calls(name):
    function, kwargs = CALLS[name](RngStreams(master_seed=11))
    function(**kwargs)


@pytest.mark.parametrize(("name", "argument", "bad"), collaborator_cases())
def test_a_drawing_kernel_function_refuses_a_collaborator_of_the_wrong_kind_before_it_draws(name, argument, bad):
    streams = RngStreams(master_seed=11)
    function, kwargs = CALLS[name](streams)
    allocator = kwargs.get("allocator")
    before = streams.export_states()
    kwargs[argument] = bad
    with pytest.raises(ValueError, match=argument):
        function(**kwargs)
    assert streams.export_states() == before, "the refused call drew"
    if isinstance(allocator, IdAllocator):
        assert allocator.allocate("monster") == IdAllocator().allocate("monster"), "the refused call used up an id"
