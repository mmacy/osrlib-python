"""A party in a session has at most `MAX_PARTY_MEMBERS` members, and a member's id has a bounded length (#965).

The player view answers some questions for every pair of members, so without a limit a save of a megabyte could hold a
server for a minute. The contract these tests state:

- `GameSession.new` and `load_game` refuse a party over the limit, or a member id that's too long, before any work that
  grows with the pairs of members.
- Each command that adds a member is accepted with one place left and refused with `party.full` when the party is full.
  The refusal draws nothing, takes no time, and changes nothing.
- The dead count, a member who leaves makes room, and a `JoinParty` an adventure sends into a full party is dropped with
  a note, as any refused consequence is.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from companion_fixtures import GUIDE, WARD, hold_adventure, with_people
from osrlib.core.character import Character, party_to_document
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import party as party_module
from osrlib.crawl.adventure import PartySpec
from osrlib.crawl.commands import (
    AddMember,
    EndEncounter,
    EnrolRecruit,
    EnterDungeon,
    HoldUntilEncounterEnds,
    JoinParty,
    LeaveBehind,
    LeaveParty,
    OfferRetainer,
    RemoveMember,
    RollRecruit,
    SeekRetainers,
    SessionMode,
    SetFlag,
    SpawnMonsters,
)
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import MAX_PARTY_MEMBERS, Party, RetainerRecord
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import _MAX_MEMBER_ID_LENGTH, GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game
from test_add_member import quiet_adventure
from test_hiring import ROLLS_10, assert_refused, sheet, stand
from test_party_lifecycle import FIGHTER
from test_remove_member import die
from test_validation_cost import _instructions

LEAD = "character-0001"
FULL = {"members": MAX_PARTY_MEMBERS, "limit": MAX_PARTY_MEMBERS}
AT_THE_DOOR = DungeonEnteredPattern(dungeon_id="hold")


def crowd(count: int, **first) -> Party:
    """A party of `count` fighters with no ids, the first with the fields in `first`."""
    members = [sheet(f"Member {number}") for number in range(count)]
    return Party(members=[members[0].model_copy(update=first), *members[1:]])


def start(count: int, adventure=None, *, seed: int = ROLLS_10) -> GameSession:
    return GameSession.new(crowd(count), adventure or with_people(quiet_adventure()), seed=seed)


def run(session: GameSession, command) -> list:
    result = session.execute(command)
    assert result.accepted, (command, result.rejections)
    return list(result.events)


def saved(count: int, *, retainers: bool = False, **first) -> dict:
    """A save of a new game whose member list was replaced by hand with `count` members."""
    document = json.loads(json.dumps(save_game(start(1))))
    party = document["payload"]["party"]
    member = party["members"][0]
    party["members"] = [{**member, "id": f"character-{number:04d}"} for number in range(1, count + 1)]
    party["members"][0].update(first)
    document["payload"]["allocator"]["counters"]["character"] = count
    if retainers:
        terms = {"loyalty": 7, "wage_cp_per_day": 100, "treasure_share_pct": 50, "xp_share_pct": 50}
        party["retainers"] = [
            RetainerRecord(member_id=other["id"], employer_id=LEAD, controller_id=LEAD, **terms).model_dump(mode="json")
            for other in party["members"][1:]
        ]
    return document


# ---------------------------------------------------------------------------- the commands


def add(session: GameSession):
    return AddMember(character=sheet("Newcomer"))


def join(session: GameSession):
    return JoinParty(character_ref="guide")


def enrol(session: GameSession):
    run(session, RollRecruit())
    return EnrolRecruit(**FIGHTER)


def offer(session: GameSession):
    applicant = stand(session)
    return OfferRetainer(character_id=LEAD, applicant_id=applicant.id, wage_cp_per_day=100, treasure_share_pct=50)


@pytest.mark.parametrize("prepare", [add, join, enrol, offer])
def test_a_command_takes_the_last_place_and_is_refused_in_a_full_party(prepare):
    session = start(MAX_PARTY_MEMBERS - 1)
    run(session, prepare(session))
    assert len(session.party.members) == MAX_PARTY_MEMBERS

    session = start(MAX_PARTY_MEMBERS)
    assert_refused(session, prepare(session), "party.full", **FULL)


def test_the_dead_count_and_a_member_who_leaves_makes_room():
    session = start(MAX_PARTY_MEMBERS)
    die(session, "character-0100")
    assert_refused(session, add(session), "party.full", **FULL)
    run(session, LeaveBehind(character_id="character-0100"))
    run(session, add(session))
    assert_refused(session, add(session), "party.full", **FULL)
    run(session, RemoveMember(character_id="character-0050"))
    run(session, add(session))


def test_companions_and_retainers_count():
    session = start(MAX_PARTY_MEMBERS - 2)
    run(session, join(session))
    run(session, offer(session))
    assert (len(session.party.companions), len(session.party.retainers)) == (1, 1)
    assert_refused(session, add(session), "party.full", **FULL)
    run(session, LeaveParty(character_ref="guide"))
    run(session, add(session))


def test_the_refusals_a_command_had_come_first():
    session = start(MAX_PARTY_MEMBERS)
    for command, code in (
        (AddMember(character=sheet().model_copy(update={"id": "x"})), "party.add.id_assigned"),
        (JoinParty(character_ref="nobody"), "party.join.unknown_character"),
        (
            OfferRetainer(character_id=LEAD, applicant_id="nobody", wage_cp_per_day=1, treasure_share_pct=1),
            "town.hiring.unknown_applicant",
        ),
    ):
        assert [rejection.code for rejection in session.execute(command).rejections] == [code]
    limited = quiet_adventure().model_copy(update={"party": PartySpec(min_level=1, max_level=3, max_size=6)})
    session = start(MAX_PARTY_MEMBERS, limited)
    assert_refused(session, EnrolRecruit(**FIGHTER), "town.recruit.party_full", player_characters=100, limit=6)


def test_the_view_shows_the_refusal_of_an_offer_and_an_enrolment():
    session = start(MAX_PARTY_MEMBERS)
    enrolment, hire = enrol(session), offer(session)
    view = session.view(Visibility.PLAYER)
    shown = (
        (enrolment, view.town_enrol_recruit_rejections["fighter"]),
        (hire, view.town_offer_rejections[LEAD][hire.applicant_id]),
    )
    for command, rejections in shown:
        assert [rejection.code for rejection in rejections] == ["party.full"]
        assert rejections == tuple(session.execute(command).rejections)
        assert rejections == session.preview(command)


# ---------------------------------------------------------------------------- a new session and a save


@pytest.mark.parametrize(
    ("count", "length", "problem"),
    [
        (MAX_PARTY_MEMBERS, _MAX_MEMBER_ID_LENGTH, None),
        (MAX_PARTY_MEMBERS + 1, 10, "the party has 101 members, and a party has at most 100"),
        (2, _MAX_MEMBER_ID_LENGTH + 1, "party member 0's id is 201 characters long, and an id has at most 200"),
    ],
)
def test_a_new_session_and_a_load_refuse_a_party_over_a_limit(count, length, problem):
    long_id = "m" * length
    party, document = crowd(count, id=long_id), saved(count, id=long_id)
    if problem is None:
        session = GameSession.new(party, quiet_adventure(), seed=1)
        assert load_game(save_game(session)).member(long_id).id == long_id
        assert len(load_game(document).party.members) == count
        return
    with pytest.raises(ContentValidationError, match=problem) as refusal:
        GameSession.new(party, quiet_adventure(), seed=1)
    assert long_id not in str(refusal.value) or length <= 40
    assert [member.id for member in party.members] == [long_id, *[None] * (count - 1)], "nobody was given an id"
    with pytest.raises(ContentValidationError, match=problem):
        load_game(document)


def test_a_replay_refuses_a_starting_party_over_the_limit():
    with pytest.raises(ContentValidationError, match="101 members"):
        replay_game(1, party_to_document(crowd(101).members), quiet_adventure(), Ruleset(), [])


@pytest.mark.parametrize("retainers", [False, True])
def test_a_save_with_a_huge_party_is_refused_in_time_that_grows_with_its_size(retainers):
    def refuse(count: int) -> int:
        document = saved(count, retainers=retainers)

        def load() -> None:
            with pytest.raises(ContentValidationError, match=f"the party has {count} members"):
                load_game(document)

        return _instructions(load)

    refuse(200)  # The first call also loads the catalogs.
    size = 1600 // 3
    one, two, three = (refuse(size * times) for times in (1, 2, 3))
    # Work for each pair of members adds at least `size * size` instructions more in the second step than in the first.
    assert (three - two) - (two - one) < size * size / 2, f"{one}, {two}, and {three} instructions"


def test_a_members_records_are_counted_once_for_the_whole_list(monkeypatch):
    # `list.count` runs no bytecode, so the count of instructions can't show a scan of the list for each record.
    counted = []
    monkeypatch.setattr(party_module, "Counter", lambda ids: counted.append(len(ids)) or {name: 1 for name in ids})
    with pytest.raises(ContentValidationError, match="the party has 300 members"):
        load_game(saved(300, retainers=True))
    assert counted == [299]


# ---------------------------------------------------------------------------- generated parties


def test_a_generated_party_leaves_room_for_the_members_it_joins():
    stream = RngStreams(master_seed=1).get("character_creation")
    spec = PartySpec(min_level=1, max_level=1, min_size=100)
    dead = sheet("Dead").model_copy(
        update={"conditions": (ActiveCondition(condition=Condition.DEAD),), "current_hp": 0}
    )
    friends: list[Character] = [sheet("Friend"), dead]
    rolled = generate_party(ruleset=Ruleset(), stream=stream, party_spec=spec, members=friends)
    assert len(rolled.characters) == MAX_PARTY_MEMBERS - len(friends)
    crowded = crowd(MAX_PARTY_MEMBERS + 5).members
    assert not generate_party(ruleset=Ruleset(), stream=stream, party_spec=spec, members=crowded).characters


# ---------------------------------------------------------------------------- what an adventure sends


def notes(session: GameSession) -> list[str]:
    return [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]


def authored(count: int, **fields) -> GameSession:
    """A game of the hold, with these triggers or quests alone, and the party gone into it."""
    adventure = hold_adventure().model_copy(update={"triggers": (), "quests": (), **fields})
    session = GameSession.new(crowd(count), adventure, seed=3)
    session.register_listener(Interpreter(session))
    run(session, EnterDungeon(dungeon_id="hold"))
    return session


JOIN_AND_MORE = (JoinParty(character_ref=GUIDE.id), JoinParty(character_ref=WARD.id), SetFlag(key="after", value=True))


@pytest.mark.parametrize("by", ["trigger", "quest"])
def test_an_authored_join_into_a_full_party_is_dropped_with_a_note(by):
    if by == "trigger":
        trigger = TriggerSpec(id="door", when=AT_THE_DOOR, consequences=JOIN_AND_MORE)
        fields, slot = {"triggers": (trigger,)}, "trigger door: consequence"
    else:
        objective = ObjectiveSpec(id="enter", when=TriggerClause(pattern=AT_THE_DOOR))
        quest = QuestSpec(id="door", name="Door", objectives=(objective,), rewards=JOIN_AND_MORE)
        fields, slot = {"quests": (quest,)}, "quest door: reward"
    session = authored(MAX_PARTY_MEMBERS - 1, **fields)
    assert len(session.party.members) == MAX_PARTY_MEMBERS
    assert list(session.joined_characters) == [GUIDE.id], "the first one took the last place"
    assert notes(session) == [f"{slot} 1 (join_party) dropped (party.full)"]
    assert session.flags["after"] is True, "the consequences after the dropped one still run"


def test_a_held_join_is_dropped_when_the_party_is_full_as_the_encounter_closes():
    session = authored(MAX_PARTY_MEMBERS)
    run(session, SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance="indifferent"))
    assert session.mode is SessionMode.ENCOUNTER
    run(session, HoldUntilEncounterEnds(command=JoinParty(character_ref=GUIDE.id)))
    run(session, EndEncounter(outcome="parley"))
    assert notes(session) == ["referee: held command 0 (join_party) dropped (party.full)"]
    assert not session.joined_characters


# ---------------------------------------------------------------------------- random play


def adding_commands():
    applicants = [f"applicant-{number:04d}" for number in range(1, 9)]
    members = st.sampled_from([LEAD, "character-0002", "character-0098", "character-0100", "character-0101"])
    return st.one_of(
        st.just(AddMember(character=sheet("Newcomer"))),
        st.sampled_from([JoinParty(character_ref=ref) for ref in ("guide", "prisoner", "ward")]),
        st.just(RollRecruit()),
        st.just(EnrolRecruit(**FIGHTER)),
        st.just(SeekRetainers()),
        st.builds(
            OfferRetainer,
            character_id=members,
            applicant_id=st.sampled_from(applicants),
            wage_cp_per_day=st.just(600),
            treasure_share_pct=st.just(100),
        ),
        st.builds(LeaveBehind, character_id=members),
        st.builds(RemoveMember, character_id=members),
        st.just(LeaveParty(character_ref="guide")),
    )


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    count=st.integers(min_value=MAX_PARTY_MEMBERS - 3, max_value=MAX_PARTY_MEMBERS),
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(adding_commands(), min_size=1, max_size=15),
)
def test_play_never_takes_a_party_over_the_limit_and_its_save_loads(count, seed, commands):
    session = start(count, seed=seed)
    for command in commands:
        before = len(session.party.members)
        result = session.execute(command)
        assert len(session.party.members) <= MAX_PARTY_MEMBERS
        if any(rejection.code == "party.full" for rejection in result.rejections):
            assert before == MAX_PARTY_MEMBERS
        document = json.loads(json.dumps(save_game(session)))
        assert save_game(load_game(document)) == document


def test_whether_a_player_character_stands_is_read_in_one_pass_of_the_records():
    # The view asks for each pair of members whether a deserter flees, which asks this. Reading each member's kind here
    # made the view of 100 members, 99 of them deserters, take half a minute.
    def ask(count: int) -> int:
        document = saved(count, retainers=True)
        document["payload"]["party"]["members"].reverse()  # The one player character comes last.
        party = load_game(document).party
        return _instructions(lambda: party_module._player_character_stands(party))

    ask(10)
    one, two, three = (ask(size) for size in (30, 60, 90))
    assert (three - two) - (two - one) < 30 * 30, f"{one}, {two}, and {three} instructions"
