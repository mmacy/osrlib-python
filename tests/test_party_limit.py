"""A party in a session has at most `MAX_PARTY_MEMBERS` members, and a member's id has a bounded length (#965).

The player view answers some questions for every pair of members, so without a limit a save of a megabyte could hold a
server for a minute. The contract these tests state:

- `GameSession.new` and `load_game` refuse a party over the limit, or a member id that's too long.
- Each command that adds a member is accepted with one place left and refused with `party.full` when the party is full.
  The refusal draws nothing, takes no time, and changes nothing.
- A `RollRecruit` in a full party is refused the same way, because the party couldn't enrol the recruit.
- `load_game` refuses more applicants than a town can have, or an applicant id that's too long.
- The view reads each member's conditions and records once, and each act a feature offers once, and only combines the
  answers for each pair.
- The dead count, a member who leaves makes room, and a `JoinParty` an adventure sends into a full party is dropped with
  a note, as any refused consequence is.
"""

import json
from collections import Counter

import pytest

from companion_fixtures import GUIDE, WARD, hold_adventure, with_people
from osrlib.core.character import Character, roll_ability_scores
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.monsters import IdAllocator
from osrlib.core.npc import generate_npc_party
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import select_encounter_individuals
from osrlib.crawl import _feature_use, _items, _member_facts, _party_members, _waking, views
from osrlib.crawl._items import _take_rejections
from osrlib.crawl._peril import _flees_service
from osrlib.crawl._waking import _wake_rejections
from osrlib.crawl.adventure import _MAX_APPLICANTS, MAX_ID_LENGTH, PartySpec, RetainerCandidate, TownRetainers
from osrlib.crawl.commands import (
    AddMember,
    EnrolRecruit,
    EnterDungeon,
    JoinParty,
    LeaveBehind,
    OfferRetainer,
    RemoveMember,
    RollRecruit,
    SeekRetainers,
    SessionMode,
    SetFlag,
    SpawnMonsters,
    UseFeature,
)
from osrlib.crawl.dungeon import FeatureSpec, FeatureUseSpec, PriceSpec
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import MAX_PARTY_MEMBERS, Party, RetainerRecord
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec
from osrlib.crawl.views import FeatureUseView
from osrlib.data import load_encounter_tables
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game
from test_add_member import quiet_adventure
from test_hiring import ROLLS_10, assert_refused, sheet, stand
from test_party_lifecycle import FIGHTER
from test_remove_member import die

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


def saved(count: int, **first) -> dict:
    """A save of a new game whose member list was replaced by hand with `count` members."""
    document = json.loads(json.dumps(save_game(start(1))))
    party = document["payload"]["party_state"]["party"]
    member = party["members"][0]
    party["members"] = [{**member, "id": f"character-{number:04d}"} for number in range(1, count + 1)]
    party["members"][0].update(first)
    document["payload"]["party_state"]["allocator"]["counters"]["character"] = count
    return document


# ---------------------------------------------------------------------------- the commands


def add(session: GameSession):
    return AddMember(character=sheet("Newcomer"))


def join(session: GameSession):
    return JoinParty(character_ref="guide")


def enrol(session: GameSession):
    # A full party can't roll a recruit, but it can fill up while one waits.
    session.town_recruit = roll_ability_scores(RngStreams(master_seed=1).get("recruit"))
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


def test_a_full_party_cannot_roll_a_recruit():
    session = start(MAX_PARTY_MEMBERS - 1)
    run(session, RollRecruit())
    session = start(MAX_PARTY_MEMBERS)
    assert_refused(session, RollRecruit(), "party.full", **FULL)
    assert session.view(Visibility.PLAYER).town_roll_recruit_rejections == session.preview(RollRecruit())
    run(session, SeekRetainers())  # A search adds nobody.


def test_the_dead_count_and_a_member_who_leaves_makes_room():
    session = start(MAX_PARTY_MEMBERS)
    die(session, "character-0100")
    assert_refused(session, add(session), "party.full", **FULL)
    run(session, LeaveBehind(character_id="character-0100"))
    run(session, add(session))
    assert_refused(session, add(session), "party.full", **FULL)
    run(session, RemoveMember(character_id="character-0050"))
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
    for command in (RollRecruit(), EnrolRecruit(**FIGHTER)):
        assert_refused(session, command, "town.recruit.party_full", player_characters=100, limit=6)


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
        (MAX_PARTY_MEMBERS, MAX_ID_LENGTH, None),
        (MAX_PARTY_MEMBERS + 1, 10, "the party has 101 members, and a party has at most 100"),
        (2, MAX_ID_LENGTH + 1, "party member 0's id is 201 characters long, and an id has at most 200"),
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


def with_applicants(count: int, **first) -> dict:
    """A save of a new game whose list of applicants was replaced by hand with `count` of them."""
    session = start(1)
    stand(session)
    document = json.loads(json.dumps(save_game(session)))
    town = document["payload"]["setting_state"]["towns"][session.adventure_state.key]
    applicant = town["applicants"][0]
    applicants = [{**applicant, "id": f"applicant-{number:04d}"} for number in range(1, count + 1)]
    applicants[0].update(first)
    town["applicants"] = applicants
    return document


def test_a_load_refuses_more_applicants_than_a_town_can_have():
    assert _MAX_APPLICANTS == 120
    assert len(load_game(with_applicants(_MAX_APPLICANTS)).hiring.applicants) == _MAX_APPLICANTS
    with pytest.raises(
        ContentValidationError, match="the save has 121 applicants for hire, and a town has at most 120"
    ):
        load_game(with_applicants(_MAX_APPLICANTS + 1))


def test_a_load_refuses_an_applicant_id_that_is_too_long():
    assert load_game(with_applicants(1, id="a" * MAX_ID_LENGTH)).hiring.applicants
    with pytest.raises(
        ContentValidationError, match="applicant 0's id is 201 characters long, and an id has at most 200"
    ):
        load_game(with_applicants(1, id="a" * (MAX_ID_LENGTH + 1)))


def test_the_limit_on_applicants_is_the_most_an_adventure_can_author():
    # The two limits are found by asking the model, so a change to either one fails here unless the limit follows it.
    def accepts(**fields) -> bool:
        try:
            TownRetainers(**fields)
        except ValueError:
            return False
        return True

    def candidates(count: int) -> tuple[RetainerCandidate, ...]:
        return tuple(
            RetainerCandidate(id=f"c{number}", name=f"C{number}", class_id="fighter", level=1)
            for number in range(count)
        )

    named = max(count for count in range(400) if accepts(candidates=candidates(count)))
    rolled = max(count for count in range(1, 400) if accepts(applicants_dice=f"{count}d2-{count}"))
    assert named + rolled == _MAX_APPLICANTS

    town = TownRetainers(applicants_dice=f"1d2+{rolled - 2}", candidates=candidates(named))
    adventure = quiet_adventure()
    adventure = adventure.model_copy(update={"town": adventure.town.model_copy(update={"retainers": town})})
    session, sizes = start(1, adventure), set()
    while _MAX_APPLICANTS not in sizes:
        run(session, SeekRetainers())
        sizes.add(len(session.hiring.applicants))
        assert max(sizes) <= _MAX_APPLICANTS
        assert len(sizes) <= 2
    document = json.loads(json.dumps(save_game(session)))
    assert save_game(load_game(document)) == document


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


def test_a_builder_refuses_a_count_over_its_limit_before_any_draw():
    streams = RngStreams(master_seed=1)
    stream, treasure, allocator = streams.get("character_creation"), streams.get("treasure"), IdAllocator()
    session = start(1)
    before = (stream.export_state(), treasure.export_state(), save_game(session))
    friends = crowd(3).members
    row = load_encounter_tables().for_level(1).rows[0].entry
    for refused in (
        lambda: generate_party(98, ruleset=Ruleset(), stream=stream, members=friends),
        lambda: generate_party(0, ruleset=Ruleset(), stream=stream, members=crowd(101).members),
        lambda: generate_party(10**9, ruleset=Ruleset(), stream=stream),
        lambda: generate_npc_party(
            "basic", count=101, npc_stream=stream, treasure_stream=treasure, allocator=allocator
        ),
        lambda: session.spawn("goblin", 101),
        lambda: select_encounter_individuals(row, 101, stream),
    ):
        with pytest.raises(ValueError, match="100"):
            refused()
    assert (stream.export_state(), treasure.export_state(), save_game(session)) == before
    assert not allocator.counters
    assert len(generate_party(97, ruleset=Ruleset(), stream=stream, members=friends).characters) == 97
    assert len(session.spawn("goblin", 100)) == 100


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


def test_an_authored_join_into_a_full_party_is_dropped_with_a_note():
    trigger = TriggerSpec(id="door", when=AT_THE_DOOR, consequences=JOIN_AND_MORE)
    session = authored(MAX_PARTY_MEMBERS - 1, triggers=(trigger,))
    assert len(session.party.members) == MAX_PARTY_MEMBERS
    assert list(session.joined_characters) == [GUIDE.id], "the first one took the last place"
    assert notes(session) == ["trigger door: consequence 1 (join_party) dropped (party.full)"]
    assert session.flags["after"] is True, "the consequences after the dropped one still run"


# ---------------------------------------------------------------------------- the view's answers for each pair


def deserters(count: int, *, encounter: bool) -> GameSession:
    """A session of `count` members, every one but the last a deserting retainer of the last."""
    document = saved(count)
    if encounter:
        session = load_game(document)
        run(session, EnterDungeon(dungeon_id="delve"))
        run(session, SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance="indifferent"))
        document = json.loads(json.dumps(save_game(session)))
    *others, employer = [member["id"] for member in document["payload"]["party_state"]["party"]["members"]]
    terms = {"loyalty": 7, "wage_cp_per_day": 100, "treasure_share_pct": 50, "xp_share_pct": 50, "deserting": True}
    document["payload"]["party_state"]["party"]["retainers"] = [
        RetainerRecord(member_id=other, employer_id=employer, controller_id=employer, **terms).model_dump(mode="json")
        for other in others
    ]
    return load_game(document)


def test_the_view_answers_each_pair_as_the_command_does():
    session = deserters(7, encounter=False)
    names = (Condition.DEAD, Condition.PETRIFIED, Condition.ASLEEP, Condition.PARALYSED, Condition.CONFUSED)
    for member, condition in zip(session.party.members, names, strict=False):
        member.conditions = (ActiveCondition(condition=condition),) * 2
    view, members = session.view(Visibility.PLAYER), session.party.members
    for answers, check in (
        (view.take_items_rejections, _take_rejections),
        (view.wake_member_rejections, _wake_rejections),
    ):
        assert answers == {
            target.id: {
                actor.id: tuple(check(session, actor.id, target.id)[2]) for actor in members if actor is not target
            }
            for target in members
        }


def test_the_view_reads_each_member_once_and_not_for_each_pair(monkeypatch):
    # Reading them for each pair made the view of 100 members, 99 of them deserters, take half a minute.
    session, calls = deserters(6, encounter=True), Counter()
    for module, name in (
        (_party_members, "_read_member_able"),
        (_member_facts, "_standing_player_characters"),
        (_waking, "_sleeper_rejection"),
        (_items, "_take_source_rejection"),
    ):
        read = getattr(module, name)

        def counted(*args, name=name, read=read):
            calls[name] += 1
            return read(*args)

        for place in {module, views}:
            if hasattr(place, name):
                monkeypatch.setattr(place, name, counted)
    session.view(Visibility.PLAYER)
    assert calls == {
        "_read_member_able": 6,
        "_standing_player_characters": 1,
        "_sleeper_rejection": 6,
        "_take_source_rejection": 6,
    }


PAID = PriceSpec(value_cp=100_000_000)
SHUT = GateSpec(condition=FlagEqualsCondition(key="open", value=True))


def acts(count: int) -> tuple[FeatureSpec, ...]:
    """Features with two uses each: one free, or with a gate the party doesn't meet, and one it can't pay for."""
    return tuple(
        FeatureSpec(
            id=f"feature-{number}",
            kind="custom",
            uses=(
                FeatureUseSpec(id="act", label="Act", requires=SHUT if number % 2 else None),
                FeatureUseSpec(id="buy", label="Buy", price=PAID),
            ),
        )
        for number in range(count)
    )


def with_acts(session: GameSession, count: int) -> GameSession:
    """The session's game with `count` features in the town, and as many on the cell the party stands on."""
    document = json.loads(json.dumps(save_game(session)))
    adventure, cell = (
        document["payload"]["adventure"],
        document["payload"]["adventure_state"]["dungeon"]["location"]["position"],
    )
    features = [feature.model_dump(mode="json") for feature in acts(count)]
    adventure["town"]["features"] = features
    if cell is not None:
        adventure["dungeons"][0]["levels"][0]["features"] = [{**feature, "cell": cell} for feature in features]
    return load_game(document)


def shown_acts(session: GameSession) -> list[tuple[str, FeatureUseView]]:
    view = session.view(Visibility.PLAYER)
    features = view.town_features if session.mode is SessionMode.TOWN else view.explored[0].features
    return [(feature.id, use) for feature in features for use in feature.uses]


@pytest.mark.parametrize("everyone", [None, Condition.ASLEEP])
def test_the_view_answers_each_act_and_member_as_the_command_does(everyone):
    session = with_acts(deserters(5, encounter=True), 3)
    session.party.members[1].conditions = (ActiveCondition(condition=Condition.PARALYSED),)
    session.party.members[2].conditions = (ActiveCondition(condition=Condition.CONFUSED),)
    if everyone is not None:
        for member in session.party.members:
            member.conditions = (ActiveCondition(condition=everyone),)
    shown = shown_acts(session)
    assert len(shown) == 6
    for feature_id, use in shown:
        assert use.rejections == session.preview(UseFeature(feature_id=feature_id, use_id=use.id))
        assert use.member_rejections == {
            member.id: session.preview(UseFeature(feature_id=feature_id, use_id=use.id, character_id=member.id))
            for member in session.party.members
        }


def test_the_view_reads_each_act_once_for_the_whole_party(monkeypatch):
    # Finding the feature again for each member made the view of 1,000 town features and 100 members take a minute.
    def reads(members: int, features: int) -> int:
        session, calls = with_acts(deserters(members, encounter=False), features), []
        with monkeypatch.context() as patch:
            for name in ("_resolve_current_feature", "_gate_refusal", "_can_pay"):
                read = getattr(_feature_use, name)
                patch.setattr(
                    _feature_use, name, lambda *args, read=read, **kwargs: calls.append(1) or read(*args, **kwargs)
                )
            session.view(Visibility.PLAYER)
        return len(calls)

    assert reads(3, 4) == reads(9, 4) > 0


def test_the_facts_of_one_view_are_not_kept_for_the_next_question():
    session = deserters(3, encounter=True)
    first, _, last = session.party.members
    assert session.view(Visibility.PLAYER).take_items_rejections[last.id][first.id][0].code.endswith("member_deserting")
    die(session, last.id)
    assert session._member_facts is None
    assert not _flees_service(session, first.id), "nobody is left to desert"
    assert session.view(Visibility.PLAYER).take_items_rejections[last.id][first.id] == ()
