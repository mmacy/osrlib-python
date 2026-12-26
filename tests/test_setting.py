"""A setting's document, an adventure's place on its map, and an adventure that bundles both."""

import json
import time

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl.adventure import (
    Adventure,
    AdventurePlacement,
    RetainerCandidate,
    Setting,
    SettingTown,
    SitePlacement,
    TownRetainers,
    TownServiceSpec,
    TownSpec,
    home_town,
    validate_adventure,
    validate_placement,
    validate_setting,
)
from osrlib.crawl.commands import AdvanceTime, GrantValuable
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    DungeonSpec,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
    WanderingRow,
    WanderingTable,
)
from osrlib.crawl.gates import (
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    KeyedGroupCondition,
    MemberCondition,
)
from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec, ZoneSpec, hex_address
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    DawnDuskPattern,
    FeatureUsedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerSpec,
)
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError, SaveVersionError
from osrlib.persistence import load_game, load_setting, save_game, save_setting

MONSTERS, EQUIPMENT = load_monsters(), load_equipment()
OGRE = MONSTERS.get("ogre").model_copy(update={"id": "crow_ogre"})
MAP_FOUND = FlagEqualsCondition(key="map_found", value=True)

REGION = RegionSpec(
    rows=("FFPHH", "FPPPH", "PPPPP", "HPPFF", "HHPFF"),
    legend={"F": "forest", "P": "clear", "H": "hills"},
    routes=(
        RouteSpec(kind="road", name="The King's Road", path=("0103", "0203", "0303", "0403", "0503")),
        RouteSpec(kind="river", name="The Ash", path=("0301", "0302", "0303", "0304")),
    ),
    places=(HexSpec(at="0401", name="Crow Tor", landmark_range=2),),
    zones=(ZoneSpec(id="old-wood", hexes=("0404", "0405", "0504", "0505"), chance_in_six=3),),
    charted=("0103", "0203"),
)
ALDER = SettingTown(id="alder", at="0103", town=TownSpec(name="Alder"))
BELL = SettingTown(id="bell", at="0503", town=TownSpec(name="Bell"))
ASHVALE = Setting(id="ashvale", name="The Ashvale", region=REGION, towns=(ALDER, BELL))
PLACEMENT = AdventurePlacement(
    town="alder",
    dungeons={"mine": SitePlacement(at="0401"), "vault": SitePlacement(at="0205", shown_when=MAP_FOUND)},
    flags={"idol_returned": "alder_grateful"},
    guided_when=(HasItemCondition(item_id="torch"),),
)


def dungeon(dungeon_id: str, **area) -> DungeonSpec:
    hall = AreaSpec(id="hall", cells=((0, 0),), **area)
    return DungeonSpec(id=dungeon_id, levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(hall,)),))


def delve(**fields) -> Adventure:
    fields.setdefault("town", TownSpec(name="Startingdale"))
    fields.setdefault("dungeons", (dungeon("mine"), dungeon("vault")))
    return Adventure(name="The Idol", **fields)


def region(**fields) -> Setting:
    return ASHVALE.model_copy(update={"region": REGION.model_copy(update=fields)})


def towns(**fields) -> Setting:
    return ASHVALE.model_copy(update={"towns": (ALDER.model_copy(update={"town": TownSpec(name="Alder", **fields)}),)})


def one_zone(setting: Setting, chance: int, table: WanderingTable | None = None) -> Setting:
    """The same map as a single encounter zone with this chance, in place of the zones it has."""
    drawn = setting.region
    hexes = tuple(hex_address(x + 1, y + 1) for y in range(drawn.height) for x in range(drawn.width))
    zone = ZoneSpec(id="everywhere", hexes=hexes, chance_in_six=chance, table=table)
    return setting.model_copy(update={"region": drawn.model_copy(update={"zones": (zone,)})})


def problems(check, *documents) -> list[str]:
    with pytest.raises(ContentValidationError) as refused:
        check(*documents)
    return str(refused.value).splitlines()[1:]


def table(monster_id: str, **fields) -> WanderingTable:
    entry = MonsterEncounterEntry(monster_ids=(monster_id,))
    return WanderingTable(
        id="wood",
        label="The wood",
        die="1d20",
        min_level=1,
        rows=(WanderingRow(roll=1, roll_max=20, name="Them", count_fixed=1, entry=entry, **fields),),
    )


def patron(**fields) -> FeatureSpec:
    return FeatureSpec(id="patron", kind="custom", name="The Patron", **fields)


def candidate(candidate_id: str, **fields) -> RetainerCandidate:
    return RetainerCandidate(**{"id": candidate_id, "name": "Brenna", "class_id": "thief", **fields})


class TestTheDocuments:
    def test_the_plans_example_makes_the_round_trip(self):
        validate_setting(ASHVALE)
        validate_placement(delve(), ASHVALE, PLACEMENT)
        document = json.loads(json.dumps(save_setting(ASHVALE)))
        assert document["kind"] == "setting"
        assert load_setting(document) == ASHVALE
        assert AdventurePlacement.model_validate_json(PLACEMENT.model_dump_json()) == PLACEMENT

    def test_a_setting_document_that_isnt_one_is_refused(self):
        good = json.loads(json.dumps(save_setting(ASHVALE)))
        deep: dict = {}
        for _ in range(5_000):
            deep = {"monsters": [deep]}
        hostile = {
            "expected a 'setting' document": {**good, "kind": "save"},
            "setting document failed validation": {**good, "payload": {**good["payload"], "towns": []}},
            "failed validation": {**good, "payload": deep},
            r"towns\[0\]\.id is 201 characters long": {
                **good,
                "payload": {**good["payload"], "towns": [{**good["payload"]["towns"][0], "id": "a" * 201}]},
            },
            "keys? of more than|characters": {**good, "payload": {"k" * 100_000: [0] * 10_000}},
        }
        for message, document in hostile.items():
            with pytest.raises(ContentValidationError, match=message):
                load_setting(document)
        with pytest.raises(SaveVersionError):
            load_setting({**good, "schema_version": 99})

    def test_the_largest_map_is_quick(self):
        rows = tuple("PF" * 49 + "P" for _ in range(99))
        every = tuple(f"{column:02}{row:02}" for column in range(1, 100) for row in range(1, 100))
        rivers = tuple(
            RouteSpec(kind="river", path=tuple(f"{column:02}{row:02}" for row in range(1, 100)))
            for column in range(1, 100)
        )
        zones = tuple(ZoneSpec(id=f"z{at}", hexes=(at,), chance_in_six=2) for at in every)
        places = tuple(HexSpec(at=at, name=f"Hill {at}") for at in every)
        largest = region(rows=rows, routes=rivers, zones=zones, places=places, charted=every)
        document = json.loads(json.dumps(save_setting(largest)))
        start = time.process_time()
        validate_setting(load_setting(document))
        assert time.process_time() - start < 3, "it takes about a third of a second"


def test_the_shape_of_a_setting():
    with pytest.raises(ValidationError, match="should match pattern"):
        ASHVALE.model_copy(update={"id": "The Ashvale"})
    with pytest.raises(ValidationError, match="dawn_hour 18 must be earlier than dusk_hour 6"):
        ASHVALE.model_copy(update={"dawn_hour": 18, "dusk_hour": 6})
    with pytest.raises(ValidationError, match="should match pattern"):
        SettingTown(id="alder:other", at="0103", town=TownSpec(name="Alder"))
    with pytest.raises(ValueError, match="unknown town id 'elder'"):
        ASHVALE.town("elder")
    toll = HasItemCondition(item_id="torch", consumes=True)
    with pytest.raises(ValidationError, match="shown_when can't set consumes"):
        SitePlacement(at="0101", shown_when=toll)
    with pytest.raises(ValidationError, match="guided_when can't set consumes"):
        AdventurePlacement(town="alder", guided_when=(toll,))


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        (
            region(routes=(RouteSpec(kind="trail", path=("0101", "0103", "0104", "0105", "0106")),)),
            ["routes[0]: off the map: 0106", "routes[0]: not neighbours: 0101 and 0103"],
        ),
        (
            region(rows=("FFPHH", "FPPPH", "WPPPP", "HPPFF", "HHPFF"), legend={**REGION.legend, "W": "water"}),
            ["""routes[0] "The King's Road": on water: 0103""", "town 'alder': on water: 0103"],
        ),
        (
            region(
                places=(HexSpec(at="0601", name="Far Tor"), HexSpec(at="0101", name="A"), HexSpec(at="0101", name="B"))
            ),
            ["place 'Far Tor': off the map: 0601", "place 'B': already the hex of another place: 0101"],
        ),
        (
            region(
                zones=(
                    ZoneSpec(id="a", hexes=("0101", "0101", "0106"), chance_in_six=1),
                    ZoneSpec(id="a", hexes=("0102", "0101"), table=table("grue", requires=MAP_FOUND)),
                )
            ),
            [
                "zone 'a': off the map: 0106",
                "zone 'a': id is not unique",
                "zone 'a': already in another zone: 0101",
                "zone 'a': wandering row 'Them' references unknown monster 'grue'",
            ],
        ),
        (region(charted=("0103", "9901")), ["charted: off the map: 9901"]),
        # Bell's hex is dry, and water is all around it.
        (
            ASHVALE.model_copy(
                update={
                    "region": RegionSpec(rows=("PPWP",), legend={"P": "clear", "W": "water"}),
                    "towns": (ALDER.model_copy(update={"at": "0101"}), BELL.model_copy(update={"at": "0401"})),
                }
            ),
            ["town 'bell': no way out on foot: 0401"],
        ),
        (
            ASHVALE.model_copy(update={"towns": (ALDER, ALDER, BELL.model_copy(update={"at": "0106"}))}),
            [
                "town 'alder': id is not unique",
                "town 'alder': already the hex of another town: 0103",
                "town 'bell': off the map: 0106",
            ],
        ),
        (
            ASHVALE.model_copy(update={"monsters": (OGRE, OGRE, MONSTERS.get("goblin"))}),
            [
                "bundled monster id 'goblin' collides with the catalog",
                "bundled monster id 'crow_ogre' appears more than once in the bundle",
            ],
        ),
        (
            ASHVALE.model_copy(update={"towns": (ALDER.model_copy(update={"id": "@mines/alder"}),)}),
            ["id '@mines/alder' is reserved for content from another adventure"],
        ),
    ],
)
def test_what_is_wrong_with_a_setting(setting, expected):
    assert problems(validate_setting, setting) == expected


def test_a_settings_town_names_only_what_a_setting_has():
    ask = FeatureUseSpec(
        label="Ask",
        requires=GateSpec(condition=MemberCondition(character_ref="marsh-guide")),
        price=PriceSpec(items=(PriceItemSpec(item_id="idol"),)),
    )
    group = KeyedGroupCondition(dungeon_id="mine", level_number=1, area_id="hall", state="gone")
    setting = towns(
        description_when=(DescriptionVariant(condition=group, text="Safe at last."),),
        features=(patron(use=ask, shown_when=(HasItemCondition(item_id="idol"),)),),
        retainers=TownRetainers(candidates=(candidate("ana", class_id="bard"),)),
        offered_services=(TownServiceSpec(kind="outfitter", name="Shop"),),
    )
    found = problems(validate_setting, setting)
    assert len(found) == 6
    for line, part in zip(
        found,
        [
            "description_when[0] condition references unknown 'mine' level 1",
            "retainer candidate 'ana' has unknown class 'bard'",
            "sets retainers, and its offered_services list no hiring_hall",
            "shown_when references unknown item 'idol'",
            "unknown character 'marsh-guide'",
            "price references unknown item 'idol'",
        ],
        strict=True,
    ):
        assert line.startswith("town 'alder'") and part in line, line
    # Flags, built-in items, and a member's class are there for a setting too, and so are the setting's own monsters.
    fine = (MAP_FOUND, HasItemCondition(item_id="torch"), MemberCondition(class_id="thief"))
    zone = ZoneSpec(id="tor", hexes=("0401",), table=table("crow_ogre", requires=MAP_FOUND))
    setting = towns(features=(patron(shown_when=fine),), travel_turns={"mine": 6})
    update = {"monsters": (OGRE,), "region": REGION.model_copy(update={"zones": (zone,)})}
    validate_setting(setting.model_copy(update=update))


def sold(valuable_id: str) -> TriggerSpec:
    return TriggerSpec(id="sold", when=TreasureSoldPattern(item_id=valuable_id))


IDOL = TriggerSpec(
    id="idol",
    when=TownEnteredPattern(),
    consequences=(GrantValuable(character_id="@first", kind="gem", value_gp=50, id="idol"),),
)
ASKED = TriggerSpec(id="asked", when=FeatureUsedPattern(feature_id="patron"))
NO_BUYER = towns(offered_services=(TownServiceSpec(kind="outfitter", name="Shop"),))
CROWD = TownSpec(name="T", retainers=TownRetainers(candidates=tuple(candidate(f"c{n}") for n in range(60))))


@pytest.mark.parametrize(
    ("adventure", "setting", "placement", "expected"),
    [
        (
            delve(triggers=(ASKED,)),
            towns(features=(patron(),)),
            {"town": "elder"},
            ["placement names unknown town 'elder'"],
        ),
        (
            delve(),
            region(legend={"F": "water", "P": "clear", "H": "hills"}),
            {"dungeons": {"crypt": SitePlacement(at="0101"), "mine": SitePlacement(at="0106")}},
            [
                "placement names unknown dungeon 'crypt'",
                "site of dungeon 'crypt': on water: 0101",
                "site of dungeon 'mine': off the map: 0106",
            ],
        ),
        (
            delve(),
            ASHVALE,
            {"flags": {"a": "thanked", "b": "thanked"}},
            ["placement pairs setting flag 'thanked' with both 'a' and 'b'"],
        ),
        (
            delve(),
            ASHVALE,
            {
                "dungeons": {"mine": SitePlacement(at="0401", shown_when=HasItemCondition(item_id="chart"))},
                "guided_when": (MemberCondition(character_ref="guide"),),
            },
            [
                "site of dungeon 'mine': shown_when references unknown item 'chart'",
                "placement guided_when references unknown character 'guide'",
            ],
        ),
        (
            delve(monsters=(OGRE,)),
            ASHVALE.model_copy(update={"monsters": (OGRE,)}),
            {},
            ["monster id 'crow_ogre' is bundled by both the adventure and the setting"],
        ),
        (
            delve(triggers=(IDOL, sold("idol"))),
            NO_BUYER,
            {},
            [
                "trigger 'sold': pattern waits for the sale of 'idol', and the town's offered_services list no "
                "treasure_buyer"
            ],
        ),
        (
            delve(town=TownSpec(name="T", retainers=TownRetainers(candidates=(candidate("ana"),)))),
            NO_BUYER,
            {},
            ["the adventure's town names retainer candidates, and home town 'alder' has no hiring_hall"],
        ),
        (
            delve(town=CROWD, triggers=(ASKED, IDOL, sold("idol"))),
            towns(
                features=(patron(use=FeatureUseSpec(label="Ask")),),
                retainers=TownRetainers(candidates=tuple(candidate(f"d{n}") for n in range(41))),
                offered_services=(TownServiceSpec(kind="hiring_hall", name="Hall"),),
            ),
            {},
            [
                "home town 'alder' has 101 retainer candidates with the adventure's, and a town has at most 100",
                "trigger 'sold': pattern waits for the sale of 'idol', and the town's offered_services list no "
                "treasure_buyer",
            ],
        ),
        (
            delve(triggers=(TriggerSpec(id="cock-crow", when=DawnDuskPattern(moment="dawn")),)),
            ASHVALE.model_copy(update={"dawn_hour": 0, "dusk_hour": 24}),
            {},
            [
                "trigger 'cock-crow' waits for dawn, and a day from dawn_hour 0 to dusk_hour 24 has neither dawn nor "
                "dusk"
            ],
        ),
        (
            delve(),
            ASHVALE,
            {"flags": {"@mines/a": "thanked"}},
            ["id '@mines/a' is reserved for content from another adventure"],
        ),
    ],
)
def test_what_is_wrong_with_a_placement(adventure, setting, placement, expected):
    placed = AdventurePlacement(**{"town": "alder", **placement})
    assert problems(validate_placement, adventure, setting, placed) == expected
    # The adventure that bundles the two says the same.
    bundled = adventure.model_copy(update={"setting": setting, "placement": placed})
    assert problems(validate_adventure, bundled, MONSTERS, EQUIPMENT) == expected


def test_a_placed_adventure_uses_what_the_setting_has():
    """A home town's features and a setting's monsters resolve for the adventure, and nowhere but on the map."""
    guarded = dungeon(
        "mine", encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="crow_ogre", count_fixed=1),))
    )
    adventure = delve(dungeons=(guarded,), triggers=(ASKED,))
    setting = towns(features=(patron(use=FeatureUseSpec(label="Ask")),)).model_copy(update={"monsters": (OGRE,)})
    placement = AdventurePlacement(town="alder")
    validate_placement(adventure, setting, placement)
    assert len(problems(validate_adventure, adventure, MONSTERS, EQUIPMENT)) == 2


def test_what_a_placement_ignores_cant_be_wrong():
    """Of the adventure's own town and hours, only the features and the candidates are in play on a map."""
    gone = DescriptionVariant(condition=HasItemCondition(item_id="lost_idol"), text="Safe at last.")
    town = TownSpec(
        name="Startingdale",
        description_when=(gone,),
        travel_turns={"retired": 5},
        healing_prices={"raise_dead": 1},
        offered_services=(TownServiceSpec(kind="outfitter", name="Shop"),),
        retainers=TownRetainers(search_fee_gp=5),
    )
    dawn = TriggerSpec(id="cock-crow", when=DawnDuskPattern(moment="dawn"))
    fields = {"triggers": (dawn,), "setting": ASHVALE, "placement": PLACEMENT, "dawn_hour": 0, "dusk_hour": 24}
    adventure = delve(town=town, **fields)
    validate_placement(adventure, ASHVALE, PLACEMENT)
    validate_adventure(adventure, MONSTERS, EQUIPMENT)
    added = town.model_copy(
        update={
            "features": (patron(description_when=(gone,)),),
            "retainers": TownRetainers(candidates=(candidate("ana", class_id="bard"),)),
        }
    )
    assert problems(validate_adventure, delve(town=added, **fields), MONSTERS, EQUIPMENT) == [
        "town retainer candidate 'ana' has unknown class 'bard'",
        "town: feature 'patron' description_when[0] condition references unknown item 'lost_idol'",
    ]


def test_the_home_town_is_the_settings_with_what_the_adventure_adds():
    hiring = TownRetainers(applicants_dice="1d6", search_fee_gp=5, candidates=(candidate("ana"), candidate("bo")))
    setting = towns(
        description="A market town.",
        features=(patron(), FeatureSpec(id="well", kind="custom", name="The Well")),
        healing_prices={"raise_dead": 900},
        retainers=hiring,
        travel_turns={"mine": 3},
    )
    adventure = delve(
        town=TownSpec(
            name="Startingdale",
            description="Never read on a map.",
            services=("smith",),
            features=(FeatureSpec(id="inn", kind="custom", name="Inn"), patron(description="A worried priest.")),
            healing_prices={"raise_dead": 1},
            retainers=TownRetainers(applicants_dice="1d2", candidates=(candidate("cy"), candidate("ana", level=3))),
            travel_turns={"mine": 6},
        )
    )
    placement = AdventurePlacement(town="alder")
    town = home_town(adventure, setting, placement)
    assert (town.name, town.description, town.services) == ("Alder", "A market town.", ())
    assert [feature.id for feature in town.features] == ["patron", "well", "inn"]
    assert town.features[0].description == "A worried priest."
    assert town.healing_prices == {"raise_dead": 900} and not town.travel_turns
    assert (town.retainers.applicants_dice, town.retainers.search_fee_gp) == ("1d6", 5)
    assert [(person.id, person.level) for person in town.retainers.candidates] == [("ana", 3), ("bo", 1), ("cy", 1)]
    # A town that says nothing about hiring has the default rules, and none if the adventure adds nobody.
    assert home_town(adventure, ASHVALE, placement).retainers.applicants_dice == "1d4-1"
    assert home_town(delve(), ASHVALE, placement).retainers is None


class TestBundling:
    def test_an_adventure_that_bundles_nothing_is_what_it_was(self):
        assert not {"setting", "placement"} & delve().model_dump(mode="json").keys()
        assert not {"setting", "placement"} & json.loads(delve().model_dump_json()).keys()

    def test_the_two_come_together_and_stand_in_for_a_dungeon(self):
        with pytest.raises(ValidationError, match="at least one dungeon, unless it bundles a setting"):
            delve(dungeons=())
        for alone in ({"setting": ASHVALE}, {"placement": PLACEMENT}):
            with pytest.raises(ValidationError, match="together, and this one has only one"):
                delve(**alone)
        crawl = delve(dungeons=(), setting=ASHVALE, placement=AdventurePlacement(town="bell"))
        validate_adventure(crawl, MONSTERS, EQUIPMENT)
        assert Adventure.model_validate_json(crawl.model_dump_json()) == crawl

    def test_a_problem_of_the_setting_is_said_once_and_as_the_settings(self):
        shy = OGRE.model_copy(update={"appears_as": "grue"})
        setting = region(charted=("9901",)).model_copy(update={"monsters": (shy,)})
        bundled = delve(setting=setting, placement=PLACEMENT)
        assert problems(validate_adventure, bundled, MONSTERS, EQUIPMENT) == [
            "setting: charted: off the map: 9901",
            "setting: monster 'crow_ogre' appears as unknown monster 'grue'",
        ]

    def test_a_game_starts_saves_and_loads_in_its_home_town(self):
        ogres = KeyedEncounter(monsters=(KeyedMonster(template_id="crow_ogre", count_fixed=1),))
        crawl = delve(
            dungeons=(dungeon("mine", encounter=ogres),),
            setting=ASHVALE.model_copy(update={"monsters": (OGRE,)}),
            placement=AdventurePlacement(town="alder"),
        )
        for adventure in (crawl, crawl.model_copy(update={"dungeons": ()})):
            session = GameSession.new(build_party(), adventure, seed=3, ruleset=Ruleset())
            assert session.execute(AdvanceTime(n=1, unit="day")).accepted
            restored = load_game(json.loads(json.dumps(save_game(session))))
            assert restored.view("player").town_name == "Alder"
