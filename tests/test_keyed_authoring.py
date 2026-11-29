"""The authoring fields of a keyed encounter, and the guards and stances they set.

Issues #483, #484, #488, #495, #553, and #587. Each section names its issue.
"""

from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.core.treasure import TREASURE_STREAM
from osrlib.crawl.commands import EndEncounter, EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, KeyedEncounter, KeyedMonster
from osrlib.crawl.session import GameSession

EAST, WEST = Direction.EAST, Direction.WEST


def goblins(**fields) -> KeyedEncounter:
    fields.setdefault("stance", ReactionResult.INDIFFERENT)
    fields.setdefault("aware", True)
    count = fields.pop("count", 6)
    return KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=count),), **fields)


def new_game(encounter: KeyedEncounter | None = None, *, seed: int = 7, **adventure_fields) -> GameSession:
    game = GameSession.new(build_party(), build_den_adventure(encounter or goblins(), **adventure_fields), seed=seed)
    assert game.execute(EnterDungeon(dungeon_id="den")).accepted
    return game


def walk_to(game: GameSession, x: int):
    result = None
    while game.dungeon_state.location.position[0] != x:
        direction = EAST if game.dungeon_state.location.position[0] < x else WEST
        result = game.execute(MoveParty(direction=direction))
        assert result.accepted, result.rejections
    return result


def enter_den(game: GameSession):
    walk_to(game, 5)
    result = game.execute(MoveParty(direction=EAST))
    assert result.accepted
    return result


def stream_state(game: GameSession, key: str):
    return game.streams.get(key).export_state()


# ---------------------------------------------------------------------- #488: carried treasure


class TestCarriedTreasure:
    def test_by_default_the_monsters_carry_what_their_treasure_type_rolls(self):
        game = new_game(goblins(hoard=False))
        enter_den(game)
        assert game.encounter.groups[0].member_treasure

    def test_with_it_off_the_monsters_carry_nothing_and_draw_nothing(self):
        game = new_game(goblins(hoard=False, carried_treasure=False))
        walk_to(game, 5)
        before = stream_state(game, TREASURE_STREAM)
        enter_den(game)
        assert game.encounter is not None
        assert game.encounter.groups[0].member_treasure == {}
        assert game.encounter.groups[0].group_treasure is None
        assert stream_state(game, TREASURE_STREAM) == before

    def test_with_it_off_the_lair_hoard_is_still_rolled(self):
        game = new_game(goblins(carried_treasure=False))
        result = enter_den(game)
        assert "treasure.hoard.generated" in [event.code for event in result.events]

    def test_slain_monsters_with_no_carried_treasure_drop_nothing(self):
        from osrlib.core.effects import kill

        game = new_game(goblins(hoard=False, carried_treasure=False, count=2))
        enter_den(game)
        for monster_id in game.encounter.groups[0].monster_ids:
            kill(game.combatant(monster_id))
        result = game.execute(EndEncounter(outcome="departed"))
        assert "encounter.loot.dropped" not in [event.code for event in result.events]
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert not game.view(Visibility.PLAYER).piles
