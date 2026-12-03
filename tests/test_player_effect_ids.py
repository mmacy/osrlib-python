"""The effect ids in the players' events count only the effects the players have been shown (#612).

An effect's `effect_id` comes from the session's one counter, which every effect advances: a troll's regeneration, an
effect on a creature nobody in the party can see, or an effect on a dungeon cell. The session gives an effect a player
id the first time a player-visibility event names it, and `player_copy` sends that id in the event's effect id fields.
Two worlds that differ only in an effect the players never saw send the players the same ids.
"""

import copy
import json
from collections.abc import Sequence
from pathlib import Path

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import (
    ConditionGainedEvent,
    ConditionRemovedEvent,
    Event,
    MagicDispelledEvent,
    Visibility,
)
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    CastSpell,
    ClearMemberCondition,
    Command,
    EnterDungeon,
    SetMemberCondition,
)
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game
from pair_worlds import observed, player_view
from positions_fixtures import HILD, OSRIC, WREN, attach, battle, hold_monsters, session

SAVE_2_19_0 = Path(__file__).parent / "saves" / "player_effect_ids_2.19.0.json"
"""A fighter in a hall, saved by osrlib 2.19.0 after a referee-only effect on a cell (`effect-0001`) and then a
paralysis the referee set (`effect-0002`), which the players saw as `effect-0002`."""

MEMBER = "character-0001"
CELL = "cell:crypt:1:1:0"
OIL = EffectDefinition(kind="burning_oil", permanent=True)
ASLEEP = EffectDefinition(kind="sleep", condition=Condition.ASLEEP, permanent=True)
SET = SetMemberCondition(character_id=MEMBER, condition=Condition.PARALYSED)
CLEAR = ClearMemberCondition(character_id=MEMBER, condition=Condition.PARALYSED)


def hall(*, hidden: bool) -> GameSession:
    """A fighter in a two-cell hall, with a referee-only effect on a cell in the world where `hidden` is set."""
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        areas=(AreaSpec(id="hall", name="Hall", cells=((0, 0), (1, 0))),),
        wandering=WanderingSpec(chance_in_six=0),
    )
    adventure = Adventure(
        name="Ids", town=TownSpec(name="Threshold"), dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),)
    )
    stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
    fighter = create_character(
        name="Wren", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
    )
    game = GameSession.new(Party(members=[fighter.character]), adventure, seed=7)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    if hidden:
        attach(game, OIL, CELL)
    return game


def reloaded(game: GameSession) -> GameSession:
    return load_game(json.loads(json.dumps(save_game(game))))


def player_ids(game: GameSession, command: Command) -> list[str | None]:
    """The effect ids in the players' copies of the command's condition events."""
    result = game.execute(command)
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return [
        copy.effect_id
        for copy in map(player_copy, result.events)
        if isinstance(copy, (ConditionGainedEvent, ConditionRemovedEvent))
    ]


def test_an_effect_on_a_cell_leaves_the_players_ids_unchanged():
    hidden, plain = hall(hidden=True), hall(hidden=False)
    for command in (SET, CLEAR, SET):
        assert observed(hidden.execute(command)) == observed(plain.execute(command))
        assert player_view(hidden) == player_view(plain)
    hidden, plain = reloaded(hidden), reloaded(plain)
    assert observed(hidden.execute(CLEAR)) == observed(plain.execute(CLEAR))


def test_the_referee_events_keep_the_session_count():
    game = hall(hidden=True)
    (gained,) = [event for event in game.execute(SET).events if isinstance(event, ConditionGainedEvent)]
    assert gained.effect_id == "effect-0002"
    assert gained.player_effect_id == "player-effect-0001"
    assert game.player_effect_ids == {"effect-0002": "player-effect-0001"}
    assert player_copy(gained).effect_id == "player-effect-0001"
    assert player_copy(gained).player_effect_id is None


def test_an_effect_on_a_goblin_nobody_sees_leaves_the_players_ids_unchanged():
    """The goblins are 40' away in the dark, so the players never see that one of them sleeps."""
    worlds = []
    for asleep in (True, False):
        game = battle(roster=(HILD, OSRIC), count=3, distance=40)
        hold_monsters(game)
        assert game.view(Visibility.PLAYER).encounter.groups[0].seen_by == ()
        if asleep:
            attach(game, ASLEEP, game.encounter.groups[0].monster_ids[0])
        worlds.append(game)
    asleep, awake = worlds
    command = SetMemberCondition(character_id=asleep.party.members[0].id, condition=Condition.PARALYSED)
    assert observed(asleep.execute(command)) == observed(awake.execute(command))
    assert player_view(asleep) == player_view(awake)


def test_the_gain_and_the_loss_of_one_effect_share_a_player_id_across_a_save():
    game = hall(hidden=True)
    assert player_ids(game, SET) == ["player-effect-0001"]
    game = reloaded(game)
    assert player_ids(game, CLEAR) == ["player-effect-0001"]
    assert game.player_effect_ids == {}, "the session forgets the id of an effect that has ended"
    assert player_ids(game, SET) == ["player-effect-0002"]


def test_an_effect_first_shown_when_it_ends_takes_its_player_id_then():
    """Outside a battle the players see a group's conditions, so a sleep running out is a player event."""
    game = battle(roster=(HILD, OSRIC), count=1, distance=40, engage=False)
    timed = EffectDefinition(kind="sleep", condition=Condition.ASLEEP, duration_amount=1, duration_unit="turn")
    attach(game, OIL, CELL)
    attach(game, timed, game.encounter.groups[0].monster_ids[0])
    assert game.player_effect_ids == {}
    assert player_ids(game, AdvanceTime(n=1, unit="turn")) == ["player-effect-0001"]


def test_a_dispel_sends_the_players_the_player_ids():
    game = session(1, (HILD, WREN), spells={"Wren": ("dispel_magic",)}, levels={"Wren": 5})
    hild, wren = (member.id for member in game.party.members)
    attach(game, OIL, CELL)
    attach(game, EffectDefinition(kind="bless", permanent=True, dispellable=True), hild)
    result = game.execute(CastSpell(character_id=wren, spell_id="dispel_magic", mode="dispel", targets=(hild,)))
    (dispel,) = [event for event in result.events if isinstance(event, MagicDispelledEvent)]
    assert dispel.released_effect_ids == ("effect-0002",)
    assert dispel.released_player_effect_ids == ("player-effect-0001",)
    copy = player_copy(dispel)
    assert (copy.released_effect_ids, copy.released_player_effect_ids) == (("player-effect-0001",), ())
    assert (copy.surviving_effect_ids, copy.surviving_player_effect_ids) == ((), ())


def test_an_event_without_player_ids_keeps_its_effect_ids():
    gained = ConditionGainedEvent(target_id="monster-0001", condition="asleep", effect_id="effect-0007")
    dispel = MagicDispelledEvent(caster_id="character-0001", released_effect_ids=("effect-0007",))
    assert player_copy(gained) is gained
    assert player_copy(dispel) is dispel


def test_a_save_without_the_map_keeps_the_ids_the_players_saw():
    document = json.loads(SAVE_2_19_0.read_text())
    assert "player_effect_ids" not in document["payload"]
    game = load_game(document)
    assert game.player_effect_ids == {"effect-0001": "effect-0001", "effect-0002": "effect-0002"}
    assert player_ids(game, CLEAR) == ["effect-0002"]
    assert player_ids(game, SET) == ["player-effect-0001"]


def test_a_save_without_the_map_keeps_the_id_of_a_condition_whose_effect_has_left_the_ledger():
    """A condition can outlast its effect's entry in the ledger, and its removal names the effect."""
    document = copy.deepcopy(json.loads(SAVE_2_19_0.read_text()))
    ledger = document["payload"]["ledger"]
    ledger["effects"] = [effect for effect in ledger["effects"] if effect["effect_id"] != "effect-0002"]
    game = load_game(document)
    assert game.player_effect_ids == {"effect-0001": "effect-0001", "effect-0002": "effect-0002"}


class EchoRemovals:
    """A listener that authors its own copy of each player-visibility condition removal, without the player id."""

    key = "echo_removals"

    def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
        echoes: list[Event] = [
            event.model_copy(update={"player_effect_id": None})
            for event in events
            if isinstance(event, ConditionRemovedEvent) and event.visibility is Visibility.PLAYER
        ]
        return echoes, state


def test_an_event_a_listener_authors_about_an_effect_the_command_ended_keeps_its_player_id():
    game = hall(hidden=True)
    game.register_listener(EchoRemovals())
    assert player_ids(game, SET) == ["player-effect-0001"]
    assert player_ids(game, CLEAR) == ["player-effect-0001", "player-effect-0001"]
    assert game.player_effect_ids == {}, "the session forgets the id once the listeners have run"
