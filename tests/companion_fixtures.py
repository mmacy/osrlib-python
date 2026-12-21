"""Shared fixtures for the companion tests: the people an adventure can put in the party, and a hold to meet them in.

`hold_adventure` is one author's adventure with the three stories the companion commands exist for:

- A prisoner written as a monster. The party meets an acolyte in a cell, and one trigger ends the encounter as a
  parley and has the adventure's `prisoner` join, as two consequences.
- A guide who joins at the door and leaves on a trigger when the party reaches the stair.
- A ward the party escorts to the shrine. The escort quest's one objective completes only while the flag
  `ward.alive` is true, and a trigger on the ward's death sets it false, so the quest fails when the ward dies.

The hold is a corridor five cells long, lit by daylight, with no wandering monsters: the entrance at (0, 0), the
cell at (1, 0), the stair at (3, 0), and the shrine at (4, 0).
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import EndEncounter, JoinParty, LeaveParty, SetFlag
from osrlib.crawl.dungeon import (
    AreaSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    WanderingSpec,
)
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    DungeonEnteredPattern,
    EncounterStartedPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    TriggerSpec,
)

SEED = 21

LEAD, THIEF, CLERIC, MAGE = (f"character-000{number}" for number in range(1, 5))
"""The stock party's ids, in marching order: a fighter, a thief, a cleric, and a magic-user."""

FIRST_JOINED = "character-0005"
"""The id the first person to join the stock party gets."""

PLAYER_RUN = Ruleset(companion_control="player")
"""The default rules, with a companion who joins run by a player."""

GUIDE = CharacterSpec(
    id="guide",
    name="Brenna",
    class_id="thief",
    level=3,
    appears_as="fighter",
    item_ids=("leather", "sword", "rope"),
)
"""A thief who poses as a fighter, with stated gear and everything else rolled as she joins."""

PRISONER = CharacterSpec(id="prisoner", name="Ansel", class_id="cleric", level=2)
"""A cleric with nothing stated: the session rolls the alignment, the scores, and the hit points, and gives the kit."""

WARD = CharacterSpec(
    id="ward",
    name="Lady Orla",
    class_id="magic_user",
    level=1,
    scores={"str": 8, "int": 13, "wis": 11, "dex": 10, "con": 9, "cha": 15},
    hit_points=3,
    alignment="lawful",
    item_ids=(),
    xp_share_pct=0,
)
"""The person the party escorts: everything stated, nothing carried, and no share of the experience."""

PEOPLE = (GUIDE, PRISONER, WARD)


def with_people(adventure: Adventure, *characters: CharacterSpec, **updates) -> Adventure:
    """The adventure with `characters` to join, `PEOPLE` when none are named, and any other fields in `updates`."""
    return adventure.model_copy(update={"characters": characters or PEOPLE, **updates})


def people_session(
    *characters: CharacterSpec, ruleset: Ruleset | None = None, party: Party | None = None, seed: int = SEED
) -> GameSession:
    """A session in town with the stock party, in the shared delve with no wandering monsters and people to join."""
    adventure = with_people(build_adventure(wandering_chance=0), *characters)
    return GameSession.new(party or build_party(), adventure, seed=seed, ruleset=ruleset or Ruleset())


def hold_adventure() -> Adventure:
    """The hold: a prisoner who joins from an encounter, a guide who leaves at the stair, and a ward to escort."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 5)}
    cell = AreaSpec(
        id="cell",
        name="Cell",
        cells=((1, 0),),
        encounter=KeyedEncounter(
            monsters=(KeyedMonster(template_id="acolyte", count_fixed=1),),
            aware=True,
            stance=ReactionResult.INDIFFERENT,
            hoard=False,
        ),
    )
    stair = AreaSpec(id="stair", name="Stair", cells=((3, 0),))
    shrine = AreaSpec(id="shrine", name="Shrine", cells=((4, 0),))
    level = LevelSpec(
        number=1,
        width=5,
        height=1,
        entrance=(0, 0),
        edges=edges,
        areas=(cell, stair, shrine),
        wandering=WanderingSpec(chance_in_six=0),
        light="daylight",
    )
    triggers = (
        TriggerSpec(
            id="met-at-the-door",
            when=DungeonEnteredPattern(dungeon_id="hold"),
            consequences=(JoinParty(character_ref="guide"), JoinParty(character_ref="ward")),
        ),
        TriggerSpec(
            id="ward-joined",
            when=MemberJoinedPattern(character_ref="ward"),
            consequences=(SetFlag(key="ward.alive", value=True),),
        ),
        TriggerSpec(
            id="prisoner-freed",
            when=EncounterStartedPattern(),
            consequences=(EndEncounter(outcome="parley", resolve_area=True), JoinParty(character_ref="prisoner")),
            narrative=NarrativeBlock(journal="Ansel walks out of the cell with us."),
        ),
        TriggerSpec(
            id="guide-turns-back",
            when=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="stair"),
            consequences=(LeaveParty(character_ref="guide"),),
        ),
        TriggerSpec(
            id="guide-gone",
            when=MemberLeftPattern(character_ref="guide", reason="left"),
            consequences=(SetFlag(key="guide.gone", value=True),),
        ),
        TriggerSpec(
            id="ward-dies",
            when=MemberDiedPattern(character_ref="ward"),
            consequences=(SetFlag(key="ward.alive", value=False),),
            narrative=NarrativeBlock(journal="Lady Orla is dead, and the escort has failed."),
        ),
    )
    escort = QuestSpec(
        id="escort",
        name="The Lady's Road",
        activation=TriggerClause(pattern=MemberJoinedPattern(character_ref="ward")),
        objectives=(
            ObjectiveSpec(
                id="deliver",
                when=TriggerClause(
                    pattern=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="shrine"),
                    conditions=(FlagEqualsCondition(key="ward.alive", value=True),),
                ),
            ),
        ),
    )
    return Adventure(
        name="The Hold",
        town=TownSpec(name="Startingdale", travel_turns={"hold": 1}),
        dungeons=(DungeonSpec(id="hold", name="The Hold", levels=(level,)),),
        characters=PEOPLE,
        triggers=triggers,
        quests=(escort,),
    )


def hold_session(ruleset: Ruleset | None = None, seed: int = SEED) -> GameSession:
    """A session in town with the stock party and the hold's interpreter listening."""
    session = GameSession.new(build_party(), hold_adventure(), seed=seed, ruleset=ruleset or Ruleset())
    session.register_listener(Interpreter(session))
    return session
