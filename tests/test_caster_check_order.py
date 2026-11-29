"""#516: `PrepareSpells`, `CastSpell`, and `TurnUndead` judge a member's class before whether the member can act.

A class is a permanent fact, so a sleeping fighter is no more a caster or a turner than an awake one. A living member
whose class can never do the action gets the refusal an awake member of that class gets, and a member of the right
class who can't act keeps `session.command.member_incapacitated`. A dead member and an id that names no party member
keep the refusals they got before. Each refusal draws nothing, takes no clock time, and changes nothing.
"""

import json

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.classes import ClassDefinition
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.validation import Rejection
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import CastSpell, Command, EnterDungeon, PrepareSpells, TurnUndead
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes
from osrlib.persistence import session_state

UNABLE = (Condition.ASLEEP, Condition.PARALYSED, Condition.PETRIFIED)
NOBODY = "character-9999"


def _lay_brother() -> ClassDefinition:
    """A class of your own with the cleric's progression and neither its spells nor its turning."""
    document = load_classes().get("cleric").model_dump(mode="json")
    document.update(id="lay_brother", name="Lay brother")
    document["abilities"] = [
        ability for ability in document["abilities"] if ability["tag"] not in ("divine_magic", "turn_undead")
    ]
    return ClassDefinition.model_validate(document)


def _session() -> GameSession:
    """The stock party (a fighter, a thief, a 1st-level cleric, and a magic-user) and a lay brother, in town."""
    definition = _lay_brother()
    brother = Character(
        name="Odo",
        class_id=definition.id,
        custom_class=definition,
        race="human",
        level=1,
        xp=0,
        scores={ability: 11 for ability in AbilityScore},
        alignment="lawful",
        max_hp=6,
        current_hp=6,
    )
    party = Party(members=[*build_party().members, brother])
    return GameSession.new(party, build_adventure(wandering_chance=0), seed=5)


def _ids(session: GameSession) -> dict[str, str]:
    return {member.class_id: member.id for member in session.party.members}


def _in_encounter(session: GameSession) -> GameSession:
    session.execute(EnterDungeon(dungeon_id="delve"))
    skeletons = session.spawn("skeleton", 1)
    encounter_module.start_encounter(session, groups=[("skeleton", skeletons)], kind="spawned", distance_feet=30)
    return session


def _state(session: GameSession) -> str:
    streams = {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}
    return json.dumps({"state": session_state(session), "streams": streams, "clock": session.clock.rounds})


def _refused(session: GameSession, command: Command) -> tuple[Rejection, ...]:
    """Execute `command`, check that the session refused it and changed nothing, and return the rejections."""
    before = _state(session)
    result = session.execute(command)
    assert not result.accepted
    assert result.events == ()
    assert _state(session) == before, "a refusal draws nothing, takes no clock time, and changes nothing"
    return result.rejections


def _incapacitated(character_id: str) -> tuple[Rejection, ...]:
    return (Rejection(code="session.command.member_incapacitated", params={"character": character_id}),)


def _prepare(character_id: str) -> PrepareSpells:
    return PrepareSpells(character_id=character_id, selections=())


def _cast(character_id: str, spell_id: str = "light_mu") -> CastSpell:
    return CastSpell(character_id=character_id, spell_id=spell_id, mode="illuminate", targets=(character_id,))


def _not_a_caster(class_id: str) -> tuple[Rejection, ...]:
    return (Rejection(code="magic.memorize.not_a_caster", params={"class": class_id}),)


def _not_memorized(spell_id: str = "light_mu") -> tuple[Rejection, ...]:
    return (Rejection(code="magic.cast.not_memorized", params={"spell": spell_id, "reversed": False}),)


def _not_a_turner(class_id: str) -> tuple[Rejection, ...]:
    return (Rejection(code="magic.turning.not_a_turner", params={"class": class_id}),)


@pytest.mark.parametrize("condition", UNABLE)
def test_a_member_who_casts_nothing_is_refused_as_a_non_caster_whether_or_not_they_can_act(condition):
    session = _session()
    ids = _ids(session)
    outsiders = ("fighter", "thief", "lay_brother")
    awake = {
        class_id: (_refused(session, _prepare(ids[class_id])), _refused(session, _cast(ids[class_id])))
        for class_id in outsiders
    }
    for class_id in outsiders:
        grant_condition(session.member(ids[class_id]), condition, None)
        assert _refused(session, _prepare(ids[class_id])) == _not_a_caster(class_id)
        assert _refused(session, _cast(ids[class_id])) == _not_memorized()
        assert awake[class_id] == (_not_a_caster(class_id), _not_memorized())


def test_a_member_who_casts_nothing_and_cannot_act_gets_the_casts_earlier_refusals_as_an_awake_one_does():
    """Only the check of whether the member can act moves. The spell lookup still comes before the class."""
    session = _session()
    fighter = _ids(session)["fighter"]
    unknown = (Rejection(code="magic.cast.unknown_spell", params={"spell": "no_such_spell"}),)
    assert _refused(session, _cast(fighter, "no_such_spell")) == unknown
    grant_condition(session.member(fighter), Condition.ASLEEP, None)
    assert _refused(session, _cast(fighter, "no_such_spell")) == unknown


@pytest.mark.parametrize("condition", UNABLE)
def test_a_caster_who_cannot_act_is_still_incapacitated(condition):
    """A 1st-level cleric has no slots yet, but the class casts, so the cleric is a caster who can't act."""
    session = _session()
    ids = _ids(session)
    for class_id in ("cleric", "magic_user"):
        grant_condition(session.member(ids[class_id]), condition, None)
        assert _refused(session, _prepare(ids[class_id])) == _incapacitated(ids[class_id])
        assert _refused(session, _cast(ids[class_id])) == _incapacitated(ids[class_id])


@pytest.mark.parametrize("condition", UNABLE)
def test_a_member_who_cannot_turn_is_refused_as_a_non_turner_whether_or_not_they_can_act(condition):
    session = _in_encounter(_session())
    ids = _ids(session)
    for class_id in ("fighter", "magic_user", "lay_brother"):
        assert _refused(session, TurnUndead(character_id=ids[class_id])) == _not_a_turner(class_id)
        grant_condition(session.member(ids[class_id]), condition, None)
        assert _refused(session, TurnUndead(character_id=ids[class_id])) == _not_a_turner(class_id)


@pytest.mark.parametrize("condition", UNABLE)
def test_a_cleric_who_cannot_act_is_still_incapacitated_when_turning(condition):
    session = _in_encounter(_session())
    cleric = _ids(session)["cleric"]
    grant_condition(session.member(cleric), condition, None)
    assert _refused(session, TurnUndead(character_id=cleric)) == _incapacitated(cleric)


def test_a_dead_member_is_incapacitated_and_an_unknown_id_is_unknown():
    """ "Not a caster" and "not a turner" say nothing true about a member who has died or who isn't there."""
    session = _session()
    ids = _ids(session)
    nobody = (Rejection(code="session.command.unknown_member", params={"character": NOBODY}),)
    for class_id in ("fighter", "lay_brother", "cleric"):
        kill(session.member(ids[class_id]))
        assert _refused(session, _prepare(ids[class_id])) == _incapacitated(ids[class_id])
        assert _refused(session, _cast(ids[class_id])) == _incapacitated(ids[class_id])
    assert _refused(session, _prepare(NOBODY)) == nobody
    assert _refused(session, _cast(NOBODY)) == nobody
    _in_encounter(session)
    for class_id in ("fighter", "lay_brother", "cleric"):
        assert _refused(session, TurnUndead(character_id=ids[class_id])) == _incapacitated(ids[class_id])
    assert _refused(session, TurnUndead(character_id=NOBODY)) == nobody
