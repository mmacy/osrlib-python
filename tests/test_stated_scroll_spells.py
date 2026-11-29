"""The spells an adventure or a referee states for a spell scroll (#491).

The OSE SRD's page on scrolls says "The referee may choose the spells or may roll for them randomly." Before this
change, osrlib always rolled them, and a `spell_ids` on `GrantItem` or a `magic_items` on a cache loaded and was
dropped as an unknown field. These tests pin the two ways to state them:

- `GrantItem.spell_ids`, which a referee sends and a trigger consequence or quest reward can carry.
- `FeatureSpec.magic_items`, a cache's placed items, each a `MagicItemSpec` with a `template_id` and `spell_ids`.

Both are checked by one function, at load for a document and as a refusal for a command: a spell scroll, the number
of spells it holds, ids in the session's spell catalog, and one list, magic-user or cleric, which sets the scroll's
list. A stated scroll draws nothing for its spells, and the player view hides its spells until it's identified.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import SpellTemplate
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantItem, IdentifyItem, TakeTreasure
from osrlib.crawl.dungeon import DungeonSpec, FeatureSpec, LevelSpec, MagicItemSpec, WanderingSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FIRST_LIVING_SELECTOR, DungeonEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

HERO = "character-0001"


def custom_spell(base_id: str, spell_id: str, spell_list: str | None = None) -> SpellTemplate:
    """A built-in spell under a new id, on its own list or on `spell_list`."""
    document = {**load_spells().get(base_id).model_dump(), "id": spell_id, "name": spell_id.replace("_", " ").title()}
    if spell_list is not None:
        document["spell_list"] = spell_list
    return SpellTemplate.model_validate(document)


def session(adventure: Adventure | None = None, seed: int = 4) -> GameSession:
    return GameSession.new(build_party(), adventure or build_adventure(wandering_chance=0), seed=seed)


def scrolls(game: GameSession, member_id: str = HERO) -> list[MagicItemInstance]:
    return [item for item in game.member(member_id).inventory.items if isinstance(item, MagicItemInstance)]


class TestGrantedScroll:
    def test_the_scroll_takes_the_stated_spells_and_list(self):
        game = session()
        result = game.execute(GrantItem(character_id=HERO, item_id="spell_scroll_2", spell_ids=("sleep", "light_mu")))
        assert result.accepted
        (scroll,) = scrolls(game)
        assert scroll.state == {"spell_list": "magic_user", "spells": ("sleep", "light_mu")}
        assert not scroll.identified

    def test_cleric_spells_make_a_divine_scroll(self):
        game = session()
        game.execute(GrantItem(character_id=HERO, item_id="spell_scroll_1", spell_ids=("cure_light_wounds",)))
        assert scrolls(game)[0].state == {"spell_list": "cleric", "spells": ("cure_light_wounds",)}

    def test_a_spell_can_appear_twice(self):
        game = session()
        game.execute(GrantItem(character_id=HERO, item_id="spell_scroll_2", spell_ids=("sleep", "sleep")))
        assert scrolls(game)[0].state["spells"] == ("sleep", "sleep")

    def test_a_bundled_spell_on_the_magic_user_list_can_be_stated(self):
        adventure = build_adventure(wandering_chance=0).model_copy(
            update={"spells": (custom_spell("sleep", "deep_slumber"),)}
        )
        game = session(adventure)
        assert game.execute(
            GrantItem(character_id=HERO, item_id="spell_scroll_1", spell_ids=("deep_slumber",))
        ).accepted

    def test_stated_spells_draw_nothing_so_the_next_rolled_scroll_rolls_as_the_first_would(self):
        rolled_first = session()
        rolled_first.execute(GrantItem(character_id=HERO, item_id="spell_scroll_2"))
        stated_then_rolled = session()
        stated_then_rolled.execute(
            GrantItem(character_id=HERO, item_id="spell_scroll_2", spell_ids=("sleep", "light_mu"))
        )
        stated_then_rolled.execute(GrantItem(character_id=HERO, item_id="spell_scroll_2"))
        assert scrolls(stated_then_rolled)[1].state == scrolls(rolled_first)[0].state

    def test_every_granted_copy_gets_the_spells(self):
        game = session()
        game.execute(GrantItem(character_id=HERO, item_id="spell_scroll_1", spell_ids=("sleep",), quantity=2))
        assert [scroll.state["spells"] for scroll in scrolls(game)] == [("sleep",), ("sleep",)]

    def test_the_player_view_hides_stated_spells_until_the_scroll_is_identified(self):
        game = session()
        game.execute(GrantItem(character_id=HERO, item_id="spell_scroll_2", spell_ids=("sleep", "light_mu")))
        (scroll,) = scrolls(game)

        def carried():
            items = game.view(Visibility.PLAYER).party[0].inventory["items"]
            return next(item for item in items if item.get("instance_id") == scroll.instance_id)

        hidden = carried()
        assert "spells" not in hidden and "sleep" not in str(hidden)
        game.execute(IdentifyItem(character_id=HERO, item_id=scroll.instance_id))
        assert carried()["spells"] == ["sleep", "light_mu"]

    @pytest.mark.parametrize(
        ("item_id", "spell_ids", "reason"),
        [
            ("torch", ("sleep",), "not_a_scroll"),
            ("wand_of_cold", ("sleep",), "not_a_scroll"),
            ("spell_scroll_2", ("sleep",), "spell_count"),
            ("spell_scroll_1", ("no_such_spell",), "unknown_spell"),
            ("spell_scroll_2", ("sleep", "cure_light_wounds"), "mixed_lists"),
        ],
    )
    def test_spells_that_cant_go_on_the_item_are_refused_at_no_cost(self, item_id, spell_ids, reason):
        game = session()
        before = save_game(game)
        refused = game.execute(GrantItem(character_id=HERO, item_id=item_id, spell_ids=spell_ids))
        assert [(rejection.code, rejection.params) for rejection in refused.rejections] == [
            ("session.command.scroll_spells", {"item": item_id, "reason": reason})
        ]
        assert save_game(game) == before

    def test_a_spell_on_another_list_is_refused(self):
        adventure = build_adventure(wandering_chance=0).model_copy(
            update={"spells": (custom_spell("sleep", "druid_sleep", spell_list="druid"),)}
        )
        refused = session(adventure).execute(
            GrantItem(character_id=HERO, item_id="spell_scroll_1", spell_ids=("druid_sleep",))
        )
        assert refused.rejections[0].params["reason"] == "spell_list"

    def test_more_spells_than_any_scroll_holds_fail_validation(self):
        with pytest.raises(ValueError):
            GrantItem(character_id=HERO, item_id="spell_scroll_7", spell_ids=("sleep",) * 8)


def cache_adventure(*placed: MagicItemSpec, magic_item_ids: tuple[str, ...] = (), spells=()) -> Adventure:
    """One cell, with a cache on it that holds the placed items."""
    cache = FeatureSpec(
        id="chest",
        kind="treasure_cache",
        description="A banded chest.",
        cell=(0, 0),
        magic_item_ids=magic_item_ids,
        magic_items=placed,
    )
    level = LevelSpec(
        number=1, width=1, height=1, entrance=(0, 0), features=(cache,), wandering=WanderingSpec(chance_in_six=0)
    )
    return Adventure(
        name="A Chest",
        town=TownSpec(name="Startingdale"),
        dungeons=(DungeonSpec(id="crypt", name="The Crypt", levels=(level,)),),
        spells=spells,
    )


def take_the_chest(adventure: Adventure, seed: int = 4) -> GameSession:
    game = session(adventure, seed)
    game.execute(EnterDungeon(dungeon_id="crypt"))
    taken = game.execute(TakeTreasure(feature_id="chest"))
    assert taken.accepted, [rejection.code for rejection in taken.rejections]
    return game


def carried_scrolls(game: GameSession) -> list[MagicItemInstance]:
    return [
        item for member in game.party.members for item in member.inventory.items if isinstance(item, MagicItemInstance)
    ]


class TestPlacedScroll:
    def test_a_placed_scroll_holds_its_stated_spells_after_the_rolled_items(self):
        game = take_the_chest(
            cache_adventure(
                MagicItemSpec(template_id="spell_scroll_2", spell_ids=("sleep", "light_mu")),
                MagicItemSpec(template_id="spell_scroll_1"),
                magic_item_ids=("potion_of_healing",),
            )
        )
        found = carried_scrolls(game)
        assert [item.template_id for item in found] == ["potion_of_healing", "spell_scroll_2", "spell_scroll_1"]
        assert found[1].state == {"spell_list": "magic_user", "spells": ("sleep", "light_mu")}
        assert len(found[2].state["spells"]) == 1, "a placed scroll with no spells stated rolls them"

    def test_a_placed_item_without_stated_details_rolls_as_the_same_id_in_magic_item_ids(self):
        listed = take_the_chest(cache_adventure(magic_item_ids=("spell_scroll_3", "wand_of_cold")))
        placed = take_the_chest(
            cache_adventure(MagicItemSpec(template_id="spell_scroll_3"), MagicItemSpec(template_id="wand_of_cold"))
        )
        assert [(item.template_id, item.state, item.charges_remaining) for item in carried_scrolls(listed)] == [
            (item.template_id, item.state, item.charges_remaining) for item in carried_scrolls(placed)
        ]

    def test_a_save_round_trips_the_placed_items(self):
        adventure = cache_adventure(MagicItemSpec(template_id="spell_scroll_1", spell_ids=("sleep",)))
        game = session(adventure)
        restored = load_game(save_game(game))
        assert restored.adventure == adventure

    @pytest.mark.parametrize(
        ("spec", "line"),
        [
            (MagicItemSpec(template_id="wand_of_cold", spell_ids=("sleep",)), "which is not a spell scroll"),
            (MagicItemSpec(template_id="spell_scroll_2", spell_ids=("sleep",)), "states 1 spell(s) for"),
            (MagicItemSpec(template_id="spell_scroll_1", spell_ids=("no_such",)), "not in the spell catalog"),
            (MagicItemSpec(template_id="spell_scroll_2", spell_ids=("sleep", "cure_light_wounds")), "more than one"),
            (MagicItemSpec(template_id="no_such_scroll"), "unknown magic item 'no_such_scroll'"),
        ],
    )
    def test_a_placed_scroll_the_spells_cant_go_on_is_refused_at_load(self, spec, line):
        adventure = cache_adventure(spec)
        with pytest.raises(ContentValidationError, match="feature 'chest'") as raised:
            validate_adventure(adventure, load_monsters(), load_equipment())
        assert line in str(raised.value)
        with pytest.raises(ContentValidationError, match="what play can't find"):
            document = save_game(session())
            document["payload"] = {**document["payload"], "adventure": adventure.model_dump(mode="json")}
            load_game(document)

    def test_a_bundled_spell_resolves_and_a_spell_on_another_list_is_refused(self):
        slumber = custom_spell("sleep", "deep_slumber")
        druid = custom_spell("sleep", "druid_sleep", spell_list="druid")
        good = cache_adventure(
            MagicItemSpec(template_id="spell_scroll_1", spell_ids=("deep_slumber",)), spells=(slumber,)
        )
        validate_adventure(good, load_monsters(), load_equipment())
        assert carried_scrolls(take_the_chest(good))[0].state["spells"] == ("deep_slumber",)
        bad = cache_adventure(MagicItemSpec(template_id="spell_scroll_1", spell_ids=("druid_sleep",)), spells=(druid,))
        with pytest.raises(ContentValidationError, match="neither the magic-user nor the cleric list"):
            validate_adventure(bad, load_monsters(), load_equipment())


class TestAuthoredGrant:
    def adventure(self, grant: GrantItem) -> Adventure:
        trigger = TriggerSpec(id="gift", when=DungeonEnteredPattern(dungeon_id="delve"), consequences=(grant,))
        reward = QuestSpec(
            id="errand",
            name="Errand",
            objectives=(ObjectiveSpec(id="go", when=TriggerClause(pattern=DungeonEnteredPattern(dungeon_id="delve"))),),
            rewards=(grant,),
        )
        return build_adventure(wandering_chance=0).model_copy(update={"triggers": (trigger,), "quests": (reward,)})

    def test_a_consequence_and_a_reward_grant_the_stated_scroll(self):
        grant = GrantItem(character_id=FIRST_LIVING_SELECTOR, item_id="spell_scroll_1", spell_ids=("sleep",))
        adventure = self.adventure(grant)
        validate_adventure(adventure, load_monsters(), load_equipment())
        game = session(adventure)
        game.register_listener(Interpreter(game))
        game.execute(EnterDungeon(dungeon_id="delve"))
        assert [scroll.state for scroll in scrolls(game)] == [{"spell_list": "magic_user", "spells": ("sleep",)}] * 2

    @pytest.mark.parametrize(
        ("item_id", "spell_ids", "line"),
        [
            ("torch", ("sleep",), "states spells for 'torch', which is not a spell scroll"),
            ("spell_scroll_2", ("sleep",), "states 1 spell(s) for 'spell_scroll_2', which holds 2"),
        ],
    )
    def test_a_consequence_and_a_reward_that_cant_carry_the_spells_are_refused_at_load(self, item_id, spell_ids, line):
        adventure = self.adventure(GrantItem(character_id=FIRST_LIVING_SELECTOR, item_id=item_id, spell_ids=spell_ids))
        with pytest.raises(ContentValidationError) as raised:
            validate_adventure(adventure, load_monsters(), load_equipment())
        assert f"trigger 'gift': consequence 0 {line}" in str(raised.value)
        assert f"quest 'errand': reward 0 {line}" in str(raised.value)
