"""The review fixes to the seven small changes: hidden packs, companion removals, and character ids (#896, #897)."""

import functools

import pytest

import positions_fixtures as pf
from crawl_fixtures import build_party
from osrlib.core.effects import Condition, ModifierSpec
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    ApplyHazard,
    CastSpell,
    EnterDungeon,
    EquipItem,
    GrantItem,
    GrantValuable,
    JoinParty,
    RemoveItem,
    UseFeature,
    UseItem,
)
from osrlib.crawl.dungeon import (
    DungeonSpec,
    FeatureSpec,
    FeatureUseSpec,
    LastingModifier,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
    TrapEffect,
)
from osrlib.crawl.events import LastingModifierEvent, NoteRecordedEvent, player_copy
from osrlib.crawl.gates import HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession, _quest_item_ids
from osrlib.crawl.triggers import CARRIER_SELECTOR, DungeonEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message

# Hidden packs under *remove curse*.


HEX = LastingModifier(id="hex", label="A hex", modifiers=(ModifierSpec(kind="attack_bonus", value=-2),), curse=True)


def companion_game(*, cursed: bool, battle: bool) -> tuple[GameSession, str, str]:
    """A cleric and a magic-user with a companion the referee controls, who is carrying a cursed sword or isn't."""
    spec = CharacterSpec(
        id="knight",
        name="Aldous",
        class_id="fighter",
        level=3,
        item_ids=("sword_minus_1_cursed",) if cursed else (),
    )
    roster = (pf.TAM, ("Wren", "magic_user"))
    levels = {"Tam": 6, "Wren": 5}
    adventure = pf.corridor().model_copy(update={"characters": (spec,)})
    game = pf.session(0, roster, levels=levels, light=True, adventure=adventure)
    assert game.execute(JoinParty(character_ref="knight")).accepted
    knight = game.joined_characters["knight"]
    # The sword is carried, so the two sessions differ in the companion's pack alone.
    member = game.member(knight)
    member.inventory.items.extend(member.inventory.wielded)
    member.inventory.wielded.clear()
    if battle:
        for seed in range(pf.SEEDS.start, pf.SEEDS.stop):
            trial = pf.session(seed, roster, levels=levels, light=True, adventure=adventure)
            assert trial.execute(JoinParty(character_ref="knight")).accepted
            member = trial.member(knight)
            member.inventory.items.extend(member.inventory.wielded)
            member.inventory.wielded.clear()
            spawn = pf.SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)
            if pf._opened(trial, trial.execute(spawn), surprised=False, engage=True):
                pf.hold_monsters(trial)
                return trial, knight, pf.named(trial, "Tam")
        raise AssertionError("no seed opened the battle")
    return game, knight, pf.named(game, "Tam")


def scroll_for(game: GameSession) -> tuple[str, MagicItemInstance]:
    wren = game.member(pf.named(game, "Wren"))
    scroll = MagicItemInstance(
        instance_id="magic-item-9002",
        template_id="spell_scroll_1",
        identified=True,
        state={"spell_list": "magic_user", "spells": ("remove_curse_mu",)},
    )
    wren.inventory.items.append(scroll)
    return wren.id, scroll


def cast(path: str, *, cursed: bool, hexed: bool = False) -> list:
    battle = path.startswith("battle")
    game, knight, tam = companion_game(cursed=cursed, battle=battle)
    if hexed:
        assert game.execute(ApplyHazard(character_ids=(knight,), effect=TrapEffect(modifier=HEX))).accepted
    if path == "cast":
        game.member(tam).memorized_spells = (MemorizedSpell(spell_id="remove_curse_c"),)
        result = game.execute(CastSpell(character_id=tam, spell_id="remove_curse_c", mode="cast", targets=(knight,)))
    elif path == "scroll":
        wren, scroll = scroll_for(game)
        result = game.execute(
            UseItem(
                character_id=wren,
                item_id=scroll.instance_id,
                spell_id="remove_curse_mu",
                mode="cast",
                targets=(knight,),
            )
        )
    else:
        if path == "battle cast":
            game.member(tam).memorized_spells = (MemorizedSpell(spell_id="remove_curse_c"),)
            declaration = pf.declare(tam, "cast", spell_id="remove_curse_c", spell_mode="cast", targets=(knight,))
        else:
            wren, scroll = scroll_for(game)
            declaration = pf.declare(
                wren,
                "use_item",
                item_id=scroll.instance_id,
                spell_id="remove_curse_mu",
                spell_mode="cast",
                targets=(knight,),
            )
        return pf.play(game, declaration)
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return list(result.events)


def casts(events) -> list:
    return [event for event in events if event.code.startswith("magic.cast.")]


@pytest.mark.parametrize("path", ["cast", "scroll", "battle cast", "battle scroll"])
@pytest.mark.parametrize("curse", ["item", "modifier"])
def test_the_players_cant_tell_whether_a_hidden_companion_was_cursed(path, curse):
    by_item = curse == "item"
    cursed, clean = cast(path, cursed=by_item, hexed=not by_item), cast(path, cursed=False)
    assert any(isinstance(event, LastingModifierEvent) for event in cursed) is not by_item
    assert [event.manual for event in casts(cursed)] == [False]
    assert [event.manual for event in casts(clean)] == [True]
    seen = [[copy for event in events if (copy := player_copy(event)) is not None] for events in (cursed, clean)]
    assert seen[0] == seen[1]
    assert [format_message(event) for event in seen[0]] == [format_message(event) for event in seen[1]]
    assert casts(seen[0])[0].manual is False


@pytest.mark.parametrize("path", ["scroll", "battle scroll"])
def test_a_scrolls_remove_curse_isnt_marked_manual(path):
    """A visible target, so the players' copy states what the referee's does."""
    battle = path == "battle scroll"
    roster = (pf.HILD, ("Wren", "magic_user"))
    make = pf.battle if battle else functools.partial(pf.session, 0)
    game = make(roster, levels={"Wren": 5}, light=True)
    if battle:
        pf.hold_monsters(game)
    hild = pf.named(game, "Hild")
    game.member(hild).inventory.items.append(
        MagicItemInstance(
            instance_id="magic-item-9001",
            template_id="sword_minus_1_cursed",
            base_item_id="sword",
            identified=True,
            cursed_revealed=True,
        )
    )
    wren, scroll = scroll_for(game)
    fields = {"item_id": scroll.instance_id, "spell_id": "remove_curse_mu", "targets": (hild,)}
    if battle:
        events = pf.play(game, pf.declare(wren, "use_item", spell_mode="cast", **fields))
    else:
        result = game.execute(UseItem(character_id=wren, mode="cast", **fields))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        events = result.events
    assert [player_copy(event).manual for event in casts(events)] == [False]


# Removals by catalog id.


def play(*consequences, characters=(), setup=()) -> GameSession:
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        characters=characters,
        triggers=(TriggerSpec(id="t", when=DungeonEnteredPattern(dungeon_id="d"), consequences=consequences),),
    )
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), adventure, seed=5)
    session.register_listener(Interpreter(session))
    for command in setup:
        assert session.execute(command).accepted
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    return session


def notes(session: GameSession) -> list[str]:
    return [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]


def test_a_removal_that_names_a_companion_takes_the_magic_item_they_joined_with():
    spec = CharacterSpec(id="knight", name="Aldous", class_id="fighter", level=3, item_ids=("sword_plus_1",))
    session = play(
        RemoveItem(character_id="knight", item_id="sword_plus_1"),
        characters=(spec,),
        setup=(GrantItem(character_id="character-0001", item_id="sword_plus_1"), JoinParty(character_ref="knight")),
    )
    assert notes(session) == []
    assert list(session.party.members[-1].inventory.all_instances()) == []
    assert any(isinstance(item, MagicItemInstance) for item in session.party.members[0].inventory.all_instances())


def test_taking_a_worn_item_by_its_catalog_id_ends_its_effect():
    session = play(
        RemoveItem(character_id=CARRIER_SELECTOR, item_id="ring_of_regeneration"),
        setup=(
            GrantItem(character_id="character-0001", item_id="ring_of_regeneration"),
            EquipItem(character_id="character-0001", item_id="magic-item-0001"),
        ),
    )
    assert notes(session) == []
    assert [effect.definition.kind for effect in session.ledger.active_on("character-0001")] == []


def test_carrier_passes_over_a_dead_carrier():
    from osrlib.core.effects import ActiveCondition

    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        triggers=(
            TriggerSpec(
                id="t",
                when=DungeonEnteredPattern(dungeon_id="d"),
                consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id="ring_of_protection"),),
            ),
        ),
    )
    session = GameSession.new(build_party(), adventure, seed=5)
    session.register_listener(Interpreter(session))
    for member_id in ("character-0001", "character-0002"):
        assert session.execute(GrantItem(character_id=member_id, item_id="ring_of_protection")).accepted
    dead = session.party.members[0]
    dead.conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    assert [len(list(member.inventory.all_instances())) for member in session.party.members[:2]] == [1, 0]


@pytest.mark.parametrize("character_id", ["@party", "@carrier", "@knight"])
def test_a_character_id_that_starts_with_an_at_sign_is_refused(character_id):
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),)),),
        characters=(CharacterSpec(id=character_id, name="Aldous", class_id="fighter", level=1),),
    )
    with pytest.raises(ContentValidationError, match="starts with '@'"):
        validate_adventure(adventure, load_monsters(), load_equipment())


# A granted valuable named by a use.


def test_a_granted_valuable_id_works_as_a_price_and_a_shown_when():
    seller = FeatureSpec(
        id="seller",
        kind="custom",
        cell=(0, 0),
        uses=(
            FeatureUseSpec(
                id="pay",
                label="Hand over the seal",
                shown_when=(HasItemCondition(item_id="seal"),),
                price=PriceSpec(items=(PriceItemSpec(item_id="seal"),)),
            ),
        ),
    )
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=(seller,))
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        triggers=(
            TriggerSpec(
                id="t",
                when=DungeonEnteredPattern(dungeon_id="d"),
                consequences=(GrantValuable(character_id="@first", kind="jewellery", id="seal", value_gp=10),),
            ),
        ),
    )
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), adventure, seed=5)
    session.register_listener(Interpreter(session))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    member = session.party.members[0]
    assert [piece.authored_id for piece in member.inventory.valuables] == ["seal"]
    # The adventure depends on the piece, so its carrier can't take it out of the party.
    assert "seal" in _quest_item_ids(session)
    result = session.execute(UseFeature(feature_id="seller", use_id="pay"))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    assert member.inventory.valuables == []
