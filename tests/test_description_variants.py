"""The description of an area, a feature, and the town follows the adventure's state (#798).

`AreaSpec`, `FeatureSpec`, and `TownSpec` have a `description` and a `description_when` of variants. The text the
player view shows is the first variant, in the order written, whose condition holds when the view is built, and
`description` when none does. A treasure cache the party has emptied shows `description_emptied` in place of all of
them. One function reads the text, so no two surfaces can disagree. The referee view's copy of the adventure shows
the fields as written.

The Guardroom, level 1 (2 x 1), entered at (0, 0):

```text
    x0     x1
y0  ENT    [guardroom]
```

- `guardroom` covers (1,0). It has a `description_when` on the flag `guards`, a `coffer` cache with its own variants
  and a `description_emptied`, a `bare_chest` cache with variants and no `description_emptied`, and a `lamp`
  custom feature with variants.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from module_text_fixtures import REFEREE_MARKERS, build_module_text_adventure
from osrlib.core.clock import TimeUnit
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import AdvanceTime, EnterDungeon, MoveParty, PlaceParty, SetFlag, TakeTreasure
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    PartyLocation,
    WanderingSpec,
)
from osrlib.crawl.gates import FlagEqualsCondition, HasItemCondition, TimeOfDayCondition
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

PLAIN = "Four guards sit at a table, dicing."
FLED = "Four stools lie overturned beside a cold brazier."
FLED_AND_LOOTED = "A cold brazier, and nothing else."


def flag(key: str, value: str | int | bool) -> FlagEqualsCondition:
    return FlagEqualsCondition(key=key, value=value)


def variant(key: str, value: str | int | bool, text: str) -> DescriptionVariant:
    return DescriptionVariant(condition=flag(key, value), text=text)


def build_adventure(emptied: str = "An open coffer, its lid thrown back.") -> Adventure:
    guardroom = AreaSpec(
        id="guardroom",
        name="Guardroom",
        description=PLAIN,
        description_when=(variant("guards", "fled", FLED),),
        cells=((1, 0),),
        features=(
            FeatureSpec(
                id="coffer",
                kind="treasure_cache",
                description="A locked coffer.",
                description_when=(variant("coffer", "open", "A coffer with its lock cut."),),
                description_emptied=emptied,
                coins=Coins(gp=10),
            ),
            FeatureSpec(
                id="bare_chest",
                kind="treasure_cache",
                description="A chest under the table.",
                description_when=(variant("chest", "moved", "A chest dragged into the open."),),
                coins=Coins(gp=10),
            ),
            FeatureSpec(
                id="lamp",
                kind="custom",
                description="A lantern stands on the table.",
                description_when=(variant("lamp", "taken", "A ring in the table's dust shows where a lantern stood."),),
            ),
        ),
    )
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        areas=(guardroom,),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Guardroom",
        town=TownSpec(
            name="Startingdale",
            description="A quiet village.",
            description_when=(
                variant("villain", "dead", "The village celebrates."),
                variant("villain", "dead", "Never shown: an earlier variant holds."),
            ),
            travel_turns={"keep": 1},
        ),
        dungeons=(DungeonSpec(id="keep", name="The Keep", levels=(level,)),),
    )


def with_variants(
    area: tuple[DescriptionVariant, ...] | None = None,
    lamp: tuple[DescriptionVariant, ...] | None = None,
    town: tuple[DescriptionVariant, ...] | None = None,
) -> Adventure:
    """The adventure with the `description_when` of the guardroom, its lamp, and the town replaced where given."""
    built = build_adventure()
    level = built.dungeons[0].levels[0]
    guardroom = level.areas[0]
    if lamp is not None:
        lantern = guardroom.features[2].model_copy(update={"description_when": lamp})
        guardroom = guardroom.model_copy(update={"features": (*guardroom.features[:2], lantern)})
    if area is not None:
        guardroom = guardroom.model_copy(update={"description_when": area})
    level = level.model_copy(update={"areas": (guardroom,)})
    update: dict = {"dungeons": (built.dungeons[0].model_copy(update={"levels": (level,)}),)}
    if town is not None:
        update["town"] = built.town.model_copy(update={"description_when": town})
    return built.model_copy(update=update)


def new_session(adventure: Adventure | None = None) -> GameSession:
    session = GameSession.new(build_party(), adventure or build_adventure(), seed=5)
    assert session.execute(EnterDungeon(dungeon_id="keep")).accepted
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    return session


def player_view(session: GameSession):
    return session.view(Visibility.PLAYER)


def features(session: GameSession) -> dict[str, str]:
    """The description of each feature in view, keyed by the authored id that its handle stands for."""
    view = player_view(session)
    (level,) = view.explored
    by_handle = {feature.id: feature.description for feature in level.features}
    handles = session.view(Visibility.REFEREE).feature_handles
    return {ref.rsplit(":", 1)[-1]: by_handle[handle] for ref, handle in handles.items() if handle in by_handle}


def area_text(session: GameSession) -> str:
    (level,) = player_view(session).explored
    (area,) = level.areas
    return area.description


def handle_of(session: GameSession, authored_id: str) -> str:
    return session.view(Visibility.REFEREE).feature_handles[f"keep:1:{authored_id}"]


def set_flag(session: GameSession, key: str, value: str | int | bool) -> None:
    assert session.execute(SetFlag(key=key, value=value)).accepted


class TestAnArea:
    def test_the_default_shows_while_no_variant_holds(self):
        assert area_text(new_session()) == PLAIN

    def test_the_text_changes_with_a_flag_and_no_other_command(self):
        session = new_session()
        before = player_view(session)
        set_flag(session, "guards", "fled")
        assert area_text(session) == FLED
        assert before.explored[0].areas[0].description == PLAIN
        set_flag(session, "guards", "back")
        assert area_text(session) == PLAIN

    def test_the_first_variant_in_the_order_written_wins(self):
        both = (variant("guards", "fled", FLED), variant("looted", True, FLED_AND_LOOTED))
        for variants, expected in ((both, FLED), (both[::-1], FLED_AND_LOOTED)):
            session = new_session(with_variants(area=variants))
            set_flag(session, "guards", "fled")
            set_flag(session, "looted", True)
            assert area_text(session) == expected

    def test_a_later_variant_shows_when_an_earlier_one_does_not_hold(self):
        session = new_session(with_variants(area=(variant("guards", "fled", FLED), variant("looted", True, "Looted."))))
        assert area_text(session) == PLAIN
        set_flag(session, "looted", True)
        assert area_text(session) == "Looted."
        set_flag(session, "guards", "fled")
        assert area_text(session) == FLED


class TestAFeature:
    def test_the_default_and_the_first_matching_variant(self):
        session = new_session()
        assert features(session)["lamp"] == "A lantern stands on the table."
        set_flag(session, "lamp", "taken")
        assert features(session)["lamp"] == "A ring in the table's dust shows where a lantern stood."
        set_flag(session, "lamp", "back")
        assert features(session)["lamp"] == "A lantern stands on the table."

    def test_a_later_variant_shows_when_an_earlier_one_does_not_hold(self):
        session = new_session(
            with_variants(lamp=(variant("lamp", "taken", "Taken."), variant("lamp", "broken", "A broken lantern.")))
        )
        assert features(session)["lamp"] == "A lantern stands on the table."
        set_flag(session, "lamp", "broken")
        assert features(session)["lamp"] == "A broken lantern."

    def test_a_cache_the_party_has_not_emptied_shows_its_variants(self):
        session = new_session()
        assert features(session)["coffer"] == "A locked coffer."
        set_flag(session, "coffer", "open")
        assert features(session)["coffer"] == "A coffer with its lock cut."

    def test_an_emptied_cache_shows_description_emptied_in_place_of_everything_else(self):
        session = new_session()
        set_flag(session, "coffer", "open")
        assert session.execute(TakeTreasure(feature_id=handle_of(session, "coffer"))).accepted
        assert features(session)["coffer"] == "An open coffer, its lid thrown back."
        set_flag(session, "coffer", "closed")
        assert features(session)["coffer"] == "An open coffer, its lid thrown back."

    def test_an_emptied_cache_without_description_emptied_shows_what_it_showed_before(self):
        session = new_session()
        assert session.execute(TakeTreasure(feature_id=handle_of(session, "bare_chest"))).accepted
        assert features(session)["bare_chest"] == "A chest under the table."
        set_flag(session, "chest", "moved")
        assert features(session)["bare_chest"] == "A chest dragged into the open."

    def test_emptying_one_cache_leaves_another_alone(self):
        session = new_session()
        assert session.execute(TakeTreasure(feature_id=handle_of(session, "bare_chest"))).accepted
        assert features(session)["coffer"] == "A locked coffer."

    def test_description_emptied_is_refused_on_a_feature_that_is_not_a_cache(self):
        for kind in ("custom", "construction_trick"):
            with pytest.raises(ValidationError, match="description_emptied, which only a treasure_cache takes"):
                FeatureSpec(id="lever", kind=kind, description_emptied="A lever, pulled.")

    def test_a_cache_takes_description_emptied(self):
        assert FeatureSpec(id="c", kind="treasure_cache", description_emptied="Empty.").description_emptied == "Empty."


class TestTheTown:
    def test_the_first_matching_variant_shows_and_the_default_returns(self):
        session = GameSession.new(build_party(), build_adventure(), seed=5)
        assert player_view(session).town_description == "A quiet village."
        set_flag(session, "villain", "dead")
        assert player_view(session).town_description == "The village celebrates."
        set_flag(session, "villain", "alive")
        assert player_view(session).town_description == "A quiet village."

    def test_a_later_variant_shows_when_an_earlier_one_does_not_hold(self):
        session = GameSession.new(
            build_party(),
            with_variants(town=(variant("villain", "dead", "Celebrating."), variant("villain", "fled", "Quiet."))),
            seed=5,
        )
        assert player_view(session).town_description == "A quiet village."
        set_flag(session, "villain", "fled")
        assert player_view(session).town_description == "Quiet."

    def test_a_time_of_day_condition_changes_the_text_as_the_clock_moves(self):
        town = TownSpec(
            name="Startingdale",
            description="A village by day.",
            description_when=(DescriptionVariant(condition=TimeOfDayCondition(period="night"), text="Shutters."),),
        )
        adventure = build_adventure().model_copy(update={"town": town})
        session = GameSession.new(build_party(), adventure, seed=5)
        assert player_view(session).town_description == "A village by day."
        assert session.execute(AdvanceTime(n=72, unit=TimeUnit.TURN)).accepted
        assert player_view(session).town_description == "Shutters."


class TestAVariant:
    def test_a_condition_that_consumes_is_refused(self):
        with pytest.raises(ValidationError, match="can't set consumes"):
            DescriptionVariant(condition=HasItemCondition(item_id="iron_spikes", consumes=True), text="Spiked.")

    def test_an_empty_text_is_refused(self):
        with pytest.raises(ValidationError):
            DescriptionVariant(condition=flag("a", "b"), text="")

    def test_a_document_with_a_consuming_condition_is_refused_on_load(self):
        document = build_adventure().model_dump(mode="json")
        document["town"]["description_when"][0]["condition"] = {
            "condition_type": "has_item",
            "item_id": "iron_spikes",
            "consumes": True,
        }
        with pytest.raises(ValidationError):
            Adventure.model_validate(document)

    def test_validate_adventure_reports_an_unknown_item_in_each_place(self):
        unknown = DescriptionVariant(condition=HasItemCondition(item_id="no_such_item"), text="Never shown.")
        adventure = build_adventure()
        level = adventure.dungeons[0].levels[0]
        area = level.areas[0]
        feature = area.features[2].model_copy(update={"description_when": (unknown,)})
        area = area.model_copy(update={"description_when": (unknown,), "features": (*area.features[:2], feature)})
        broken = adventure.model_copy(
            update={
                "town": adventure.town.model_copy(update={"description_when": (unknown,)}),
                "dungeons": (
                    adventure.dungeons[0].model_copy(update={"levels": (level.model_copy(update={"areas": (area,)}),)}),
                ),
            }
        )
        with pytest.raises(ContentValidationError) as raised:
            validate_adventure(broken, load_monsters(), load_equipment())
        text = str(raised.value)
        assert "town description_when[0] condition references unknown item 'no_such_item'" in text
        assert "keep level 1: area 'guardroom' description_when[0] condition references unknown item" in text
        assert "keep level 1: feature 'lamp' description_when[0] condition references unknown item" in text

    def test_a_known_item_validates(self):
        known = DescriptionVariant(condition=HasItemCondition(item_id="iron_spikes"), text="Spikes.")
        adventure = build_adventure().model_copy(
            update={"town": TownSpec(name="Startingdale", description_when=(known,), travel_turns={"keep": 1})}
        )
        validate_adventure(adventure, load_monsters(), load_equipment())


class TestAgreement:
    def test_the_area_text_in_the_view_is_the_text_for_the_moment(self):
        # No event carries a description: the entry event names the place by ids and names alone.
        session = GameSession.new(build_party(), build_adventure(), seed=5)
        set_flag(session, "guards", "fled")
        assert session.execute(EnterDungeon(dungeon_id="keep")).accepted
        result = session.execute(MoveParty(direction=Direction.EAST))
        assert result.accepted
        for event in result.events:
            dumped = event.model_dump_json()
            for text in (PLAIN, FLED):
                assert text not in dumped
        assert area_text(session) == FLED

    def test_a_view_is_a_snapshot_and_a_later_view_shows_the_new_text(self):
        session = new_session()
        first = player_view(session)
        set_flag(session, "guards", "fled")
        second = player_view(session)
        assert first.explored[0].areas[0].description == PLAIN
        assert second.explored[0].areas[0].description == FLED

    def test_resolving_a_description_draws_nothing_and_spends_no_time(self):
        session = new_session()
        set_flag(session, "guards", "fled")
        before = json.dumps(save_game(session), sort_keys=True)
        for _ in range(3):
            player_view(session)
            session.view(Visibility.REFEREE)
        assert json.dumps(save_game(session), sort_keys=True) == before


class TestTheReferee:
    def test_the_referee_view_has_the_fields_as_written(self):
        session = new_session()
        set_flag(session, "guards", "fled")
        document = session.view(Visibility.REFEREE).adventure
        area = document.dungeons[0].levels[0].areas[0]
        assert area.description == PLAIN
        assert area.description_when == (variant("guards", "fled", FLED),)
        coffer = area.features[0]
        assert coffer.description == "A locked coffer."
        assert coffer.description_when == (variant("coffer", "open", "A coffer with its lock cut."),)
        assert coffer.description_emptied == "An open coffer, its lid thrown back."
        assert document.town.description == "A quiet village."
        assert document.town.description_when[0].text == "The village celebrates."

    def test_no_condition_of_a_variant_reaches_a_player_view_or_an_event(self):
        key = "REFEREE-variant-flag-key"
        adventure = build_adventure()
        level = adventure.dungeons[0].levels[0]
        area = level.areas[0].model_copy(update={"description_when": (variant(key, "x", FLED),)})
        adventure = adventure.model_copy(
            update={
                "dungeons": (
                    adventure.dungeons[0].model_copy(update={"levels": (level.model_copy(update={"areas": (area,)}),)}),
                )
            }
        )
        session = GameSession.new(build_party(), adventure, seed=5)
        views = []
        for command in (EnterDungeon(dungeon_id="keep"), MoveParty(direction=Direction.EAST)):
            assert session.execute(command).accepted
            views.append(player_view(session).model_dump_json())
        events = "".join(event.model_dump_json() for event in session.event_log)
        assert key not in "".join(views) + events
        assert key in session.view(Visibility.REFEREE).adventure.model_dump_json()

    def test_the_module_text_adventure_still_keeps_referee_text_out_of_the_player_view(self):
        session = GameSession.new(build_party(), build_module_text_adventure(), seed=7)
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        dumped = player_view(session).model_dump_json()
        for marker in REFEREE_MARKERS:
            assert marker not in dumped


class TestDocumentsAndSaves:
    def test_the_new_fields_default_and_serialize_like_their_neighbours(self):
        area = AreaSpec(id="a", cells=((0, 0),))
        feature = FeatureSpec(id="f", kind="custom")
        town = TownSpec(name="T")
        assert area.model_dump()["description_when"] == ()
        assert feature.model_dump()["description_when"] == ()
        assert feature.model_dump()["description_emptied"] == ""
        assert town.model_dump()["description_when"] == ()

    def test_a_document_written_before_the_fields_loads_and_plays_unchanged(self):
        document = build_adventure().model_dump(mode="json")
        town = document["town"]
        town.pop("description_when")
        area = document["dungeons"][0]["levels"][0]["areas"][0]
        area.pop("description_when")
        for feature in area["features"]:
            feature.pop("description_when")
            feature.pop("description_emptied")
        adventure = Adventure.model_validate(document)
        session = new_session(adventure)
        assert area_text(session) == PLAIN
        assert features(session) == {
            "coffer": "A locked coffer.",
            "bare_chest": "A chest under the table.",
            "lamp": "A lantern stands on the table.",
        }
        assert player_view(session).town_description == "A quiet village."

    def test_a_save_and_load_keeps_the_view(self):
        session = new_session()
        set_flag(session, "guards", "fled")
        set_flag(session, "lamp", "taken")
        assert session.execute(TakeTreasure(feature_id=handle_of(session, "coffer"))).accepted
        before = player_view(session)
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert player_view(restored) == before
        assert area_text(restored) == FLED
        assert features(restored)["coffer"] == "An open coffer, its lid thrown back."
        assert features(restored)["lamp"] == "A ring in the table's dust shows where a lantern stood."

    def test_placing_the_party_elsewhere_changes_no_text(self):
        session = new_session()
        set_flag(session, "guards", "fled")
        assert session.execute(
            PlaceParty(
                location=PartyLocation(
                    kind="dungeon", dungeon_id="keep", level_number=1, position=(0, 0), facing=Direction.EAST
                )
            )
        ).accepted
        assert area_text(session) == FLED
