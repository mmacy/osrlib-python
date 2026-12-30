"""Tests for the people an adventure puts in the party: `Adventure.characters`, `JoinParty`, `LeaveParty`,
`TakeControl`, `Ruleset.companion_control`, and the trigger patterns that match a member who joined, left, or died.

The contract these tests state:

- An adventure lists the people who can join in `characters`. `validate_adventure` refuses a list the session
  couldn't play, and a `JoinParty`, a `LeaveParty`, or a member pattern that names a character the list lacks.
- `JoinParty` puts a character in the party as a companion at the back of the marching order. What the author
  didn't state, the session rolls on the `npc_party` stream as the kernel's `generate_npc_adventurer` does. Each
  character joins once in a game.
- `Ruleset.companion_control` says who gives a new companion's orders: the referee, or the first player character.
- `TakeControl` passes a companion a player controls to another player's character, and nothing else.
- `LeaveParty` takes a companion out by the one removal path, with the reason `left`. They keep their own gear,
  and what they carried for the party stays with it.
- A refused command draws nothing, takes no time, changes nothing, and creates no stream.

What the players see of a companion is in `test_companion_views.py`.
"""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

import test_save_types as save_types
from companion_fixtures import (
    CLERIC,
    ESCORT_FEE,
    FIRST_JOINED,
    GUIDE,
    LEAD,
    MAGE,
    PEOPLE,
    PLAYER_RUN,
    SEED,
    THIEF,
    WARD,
    hold_adventure,
    hold_session,
    people_session,
    with_people,
)
from crawl_fixtures import build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import DeathEvent, Visibility
from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_adventurer
from osrlib.core.rng import RngStreams, StreamName
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import _control
from osrlib.crawl.adventure import Adventure, CharacterSpec, validate_adventure
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    AddMember,
    CompleteQuest,
    DamageMember,
    EnterDungeon,
    FailQuest,
    GrantCoins,
    GrantControl,
    GrantItem,
    GrantValuable,
    JoinParty,
    LeaveParty,
    MakePlayerCharacter,
    MoveParty,
    RemoveMember,
    RevokeControl,
    SessionMode,
    SetFlag,
    SetRetainer,
    TakeControl,
    parse_command,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    ControlChangedEvent,
    ItemsGivenEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    parse_any_event,
)
from osrlib.crawl.interpreter import Interpreter, _matches
from osrlib.crawl.party import CompanionRecord, MemberKind, MemberLeaveReason, Party
from osrlib.crawl.session import GameSession, _remove_one_member
from osrlib.crawl.triggers import (
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.data import load_classes, load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import frozen_state, recruit, session_in, stream_states
from test_member_control import assert_free, assert_refused
from test_party_records import members_with_ids, retainer

SECOND_JOINED = "character-0006"


def join(session: GameSession, character_ref: str) -> str:
    """Have the character join, and return the id of the member they became."""
    result = session.execute(JoinParty(character_ref=character_ref))
    assert result.accepted, result.rejections
    return session.joined_characters[character_ref]


def validation_lines(adventure: Adventure) -> list[str]:
    """The lines `validate_adventure` reports for the adventure, or none when it passes."""
    try:
        validate_adventure(adventure, load_monsters(), load_equipment())
    except ContentValidationError as error:
        return str(error).splitlines()[1:]
    return []


def spec(**fields) -> CharacterSpec:
    return CharacterSpec(**{"id": "stranger", "name": "Mara", "class_id": "fighter", **fields})


# ---------------------------------------------------------------------- the adventure's characters


class TestTheCharacterSpec:
    def test_the_fields_and_their_defaults(self):
        mara = spec()
        assert list(CharacterSpec.model_fields) == [
            "id",
            "name",
            "class_id",
            "level",
            "scores",
            "hit_points",
            "alignment",
            "item_ids",
            "xp_share_pct",
            "appears_as",
        ]
        assert (mara.level, mara.scores, mara.hit_points, mara.alignment) == (1, None, None, None)
        assert (mara.item_ids, mara.xp_share_pct, mara.appears_as) == (None, 50, None)

    @pytest.mark.parametrize(
        "fields",
        [
            {"id": ""},
            {"name": ""},
            {"name": "   "},
            {"level": -1},
            {"hit_points": 0},
            {"xp_share_pct": -1},
            {"xp_share_pct": 101},
            {"alignment": "hungry"},
            {"scores": {"str": 10}},
            {"scores": {"str": 2, "int": 10, "wis": 10, "dex": 10, "con": 10, "cha": 10}},
            {"scores": {"str": 19, "int": 10, "wis": 10, "dex": 10, "con": 10, "cha": 10}},
            # Whole numbers only, as the rest of an adventure document takes them: no booleans, strings, or floats.
            {"level": True},
            {"level": "2"},
            {"level": 2.0},
            {"hit_points": True},
            {"hit_points": "8"},
            {"xp_share_pct": True},
            {"xp_share_pct": "50"},
            {"scores": {"str": "10", "int": 10, "wis": 10, "dex": 10, "con": 10, "cha": 10}},
            {"scores": {"str": 10.0, "int": 10, "wis": 10, "dex": 10, "con": 10, "cha": 10}},
            {"scores": {"str": True, "int": 10, "wis": 10, "dex": 10, "con": 10, "cha": 10}},
        ],
        ids=lambda fields: json.dumps(fields),
    )
    def test_a_value_no_character_can_have_fails_as_the_spec_is_built(self, fields):
        with pytest.raises(ValidationError):
            spec(**fields)

    def test_a_spec_is_frozen_and_round_trips_through_json(self):
        with pytest.raises(ValidationError):
            WARD.level = 2  # type: ignore[misc]
        for character in PEOPLE:
            assert CharacterSpec.model_validate_json(character.model_dump_json()) == character

    def test_an_adventure_with_no_characters_serializes_as_it_did_before_the_field_existed(self):
        plain = build_adventure()
        assert plain.characters == ()
        assert "characters" not in plain.model_dump(mode="json")
        assert "characters" not in json.loads(plain.model_dump_json())
        assert Adventure.model_validate(plain.model_dump(mode="json")) == plain

    def test_an_adventure_with_characters_round_trips(self):
        adventure = hold_adventure()
        document = json.loads(adventure.model_dump_json())
        assert [character["id"] for character in document["characters"]] == ["guide", "prisoner", "ward"]
        assert Adventure.model_validate(document) == adventure

    def test_the_serialization_schema_still_describes_every_field(self):
        schema = TypeAdapter(Adventure).json_schema(mode="serialization")
        assert {"name", "town", "dungeons", "triggers", "quests", "characters"} <= set(schema["properties"])

    def test_the_adventure_finds_a_character_by_id(self):
        adventure = hold_adventure()
        assert adventure.character("ward") is WARD
        with pytest.raises(ValueError, match="nobody"):
            adventure.character("nobody")

    def test_the_information_for_players_does_not_list_the_characters(self):
        # The player view is where a front end reads what to show before play, and it never has the list.
        session = hold_session()
        blob = session.view(Visibility.PLAYER).model_dump_json()
        for character in PEOPLE:
            assert character.name not in blob
            assert f'"{character.id}"' not in blob
        assert "characters" not in json.loads(blob)


class TestValidateAdventure:
    def test_the_hold_passes(self):
        assert validation_lines(hold_adventure()) == []

    @pytest.mark.parametrize(
        ("characters", "line"),
        [
            ((spec(), spec(name="Tam")), "character 'stranger': id is not unique"),
            ((spec(class_id="bard"),), "character 'stranger' has unknown class 'bard'"),
            ((spec(level=15),), "character 'stranger' has level 15, and fighter levels are 1-14"),
            ((spec(class_id="halfling", level=9),), "character 'stranger' has level 9, and halfling levels are 1-8"),
            ((spec(level=0),), "character 'stranger' has level 0, and fighter levels are 1-14"),
            ((spec(class_id="normal_human"),), "character 'stranger' has level 1, and normal_human levels are 0-0"),
            ((spec(appears_as="bard"),), "character 'stranger' appears as unknown class 'bard'"),
            ((spec(item_ids=("sword", "vorpal_spoon")),), "character 'stranger' carries unknown item 'vorpal_spoon'"),
        ],
        ids=[
            "duplicate",
            "class",
            "level",
            "demihuman level",
            "level 0 of a class",
            "normal human above level 0",
            "appears as",
            "item",
        ],
    )
    def test_a_character_the_session_could_not_play_is_refused(self, characters, line):
        assert validation_lines(with_people(hold_adventure(), *characters, triggers=(), quests=())) == [line]

    def test_every_problem_is_reported_at_once(self):
        characters = (spec(class_id="bard", item_ids=("vorpal_spoon",)), spec(id="other", level=40))
        lines = validation_lines(with_people(hold_adventure(), *characters, triggers=(), quests=()))
        assert lines == [
            "character 'stranger' has unknown class 'bard'",
            "character 'stranger' carries unknown item 'vorpal_spoon'",
            "character 'other' has level 40, and fighter levels are 1-14",
        ]

    @pytest.mark.parametrize("command_class", [JoinParty, LeaveParty])
    def test_a_consequence_that_names_an_undefined_character_is_refused(self, command_class):
        trigger = TriggerSpec(
            id="strays",
            when=MemberJoinedPattern(),
            consequences=(command_class(character_ref="nobody"),),
        )
        lines = validation_lines(with_people(hold_adventure(), triggers=(trigger,), quests=()))
        assert lines == ["trigger 'strays': consequence 0 references unknown character 'nobody'"]

    @pytest.mark.parametrize(
        "pattern",
        [
            MemberJoinedPattern(character_ref="nobody"),
            MemberLeftPattern(character_ref="nobody"),
            MemberDiedPattern(character_ref="nobody"),
        ],
        ids=["joined", "left", "died"],
    )
    def test_a_pattern_that_names_an_undefined_character_is_refused(self, pattern):
        trigger = TriggerSpec(id="strays", when=pattern)
        lines = validation_lines(with_people(hold_adventure(), triggers=(trigger,), quests=()))
        assert lines == ["trigger 'strays': pattern references unknown character 'nobody'"]

    def test_a_pattern_that_names_nobody_needs_no_character(self):
        triggers = tuple(
            TriggerSpec(id=f"any-{index}", when=pattern)
            for index, pattern in enumerate((MemberJoinedPattern(), MemberLeftPattern(), MemberDiedPattern()))
        )
        plain = build_adventure().model_copy(update={"triggers": triggers})
        assert validation_lines(plain) == []

    def test_a_session_never_starts_on_characters_it_could_not_play(self):
        broken = with_people(build_adventure(), spec(class_id="bard"))
        with pytest.raises(ContentValidationError, match="unknown class 'bard'"):
            GameSession.new(build_party(), broken, seed=SEED)

    def test_a_save_whose_adventure_has_such_a_character_does_not_load(self):
        document = json.loads(json.dumps(save_game(people_session())))
        document["payload"]["adventure"]["characters"][0]["class_id"] = "bard"
        with pytest.raises(ContentValidationError, match="unknown class 'bard'"):
            load_game(document)


# ---------------------------------------------------------------------- joining


class TestJoinParty:
    def test_the_command_is_a_referee_command_and_a_consequence(self):
        for command_class in (JoinParty, LeaveParty):
            assert (command_class.__doc__ or "").startswith("Referee:")
            assert command_class in CONSEQUENCE_COMMAND_CLASSES
            between_encounters = {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
            assert command_class.allowed_modes == between_encounters
        command = JoinParty(character_ref="guide")
        assert parse_command(command.model_dump(mode="json")) == command
        assert people_session().ordered_members(command) == ()
        with pytest.raises(ValidationError):
            JoinParty(character_ref="")

    def test_the_character_joins_as_a_companion_at_the_back_of_the_marching_order(self):
        session = people_session()
        result = session.execute(JoinParty(character_ref="guide"))
        assert result.accepted
        member = session.party.members[-1]
        assert [existing.id for existing in session.party.members] == [LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED]
        assert (member.id, member.name, member.class_id, member.level) == (FIRST_JOINED, "Brenna", "thief", 3)
        assert session.party.kind_of(FIRST_JOINED) is MemberKind.COMPANION
        assert session.party.companions == [
            CompanionRecord(member_id=FIRST_JOINED, controller_id=None, appears_as="fighter")
        ]
        assert session.joined_characters == {"guide": FIRST_JOINED}
        assert list(result.events) == [
            MemberAddedEvent(
                character_id=FIRST_JOINED,
                name="Brenna",
                class_id="thief",
                level=3,
                kind=MemberKind.COMPANION,
                controller_id=None,
                shown_class_id="fighter",
            )
        ]
        assert parse_any_event(result.events[0].model_dump(mode="json")) == result.events[0]

    def test_joining_takes_no_time(self):
        session = people_session()
        rounds = session.clock.rounds
        join(session, "guide")
        assert session.clock.rounds == rounds

    def test_what_the_author_did_not_state_is_rolled_as_the_kernel_rolls_it(self):
        session = people_session()
        member_id = join(session, "prisoner")
        member = session.party.member(member_id)
        # The same call on a fresh stream of the same seed: the alignment die, six 3d6, the hit dice, the spells.
        stream = RngStreams(master_seed=SEED).get(NPC_PARTY_STREAM)
        expected = generate_npc_adventurer("cleric", 2, stream=stream, name="Ansel")
        assert member.model_dump(exclude={"id"}) == expected.model_dump(exclude={"id"})
        assert session.streams.get(NPC_PARTY_STREAM).export_state() == stream.export_state()
        # Nothing was stated, so the class kit came with them: armour on, weapon in hand.
        assert member.inventory.worn_armour is not None and member.inventory.wielded

    def test_stated_scores_alignment_and_gear_are_kept_and_cost_no_draw(self):
        session = people_session()
        member = session.party.member(join(session, "ward"))
        assert dict(member.scores) == {AbilityScore(key): value for key, value in WARD.scores.items()}
        assert member.alignment == "lawful"
        assert (member.max_hp, member.current_hp) == (3, 3)
        assert member.inventory.items == [] and member.inventory.worn_armour is None
        # The kernel rolls the hit dice even when the points are stated, so the stream moves as it does without.
        stream = RngStreams(master_seed=SEED).get(NPC_PARTY_STREAM)
        expected = generate_npc_adventurer(
            "magic_user", 1, stream=stream, alignment=WARD.alignment, name="Lady Orla", scores=member.scores, kit=False
        )
        assert session.streams.get(NPC_PARTY_STREAM).export_state() == stream.export_state()
        assert member.memorized_spells == expected.memorized_spells
        assert member.spell_book == expected.spell_book

    def test_stated_hit_points_can_exceed_the_roll_or_fall_below_it(self):
        for stated in (1, 40):
            session = people_session(spec(hit_points=stated, level=3))
            member = session.party.member(join(session, "stranger"))
            assert (member.max_hp, member.current_hp) == (stated, stated)

    def test_stated_gear_is_one_lot_of_each_id_with_what_the_class_can_use_worn_and_in_hand(self):
        session = people_session(GUIDE)
        member = session.party.member(join(session, "guide"))
        assert member.inventory.worn_armour.template.id == "leather"
        assert [weapon.template.id for weapon in member.inventory.wielded] == ["sword"]
        assert [(item.template.id, item.quantity) for item in member.inventory.items] == [("rope", 1)]
        assert member.inventory.purse.total_coins == 0

    def test_gear_the_class_cannot_use_stays_in_the_pack(self):
        # A magic-user wears no armour and wields only a dagger, so the rest is carried.
        mage = spec(class_id="magic_user", item_ids=("chainmail", "sword", "dagger", "torch"))
        session = people_session(mage)
        member = session.party.member(join(session, "stranger"))
        assert member.inventory.worn_armour is None
        assert [weapon.template.id for weapon in member.inventory.wielded] == ["dagger"]
        carried = {item.template.id: item.quantity for item in member.inventory.items}
        assert carried == {"chainmail": 1, "sword": 1, "torch": load_equipment().get("torch").lot_size}

    def test_the_share_of_experience_is_the_author_s(self):
        session = people_session()
        join(session, "guide")
        join(session, "ward")
        assert [record.xp_share_pct for record in session.party.companions] == [50, 0]

    def test_member_ids_stay_monotonic_across_every_way_of_joining(self):
        session = people_session()
        assert join(session, "guide") == FIRST_JOINED
        assert session.execute(AddMember(character=recruit())).accepted
        assert session.party.members[-1].id == "character-0006"
        assert session.execute(LeaveParty(character_ref="guide")).accepted
        assert session.execute(RemoveMember(character_id="character-0006")).accepted
        # Neither freed id is given out again.
        assert join(session, "prisoner") == "character-0007"

    def test_a_game_no_character_joins_has_no_new_stream_and_saves_as_before(self):
        session = people_session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        assert StreamName.NPC_PARTY not in stream_states(session)
        payload = save_game(GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=SEED))["payload"]
        assert payload["adventure_state"]["joined_characters"] == {}
        assert "characters" not in payload["adventure"]

    @pytest.mark.parametrize("mode", ["encounter", "battle", "game_over", "victory"])
    def test_joining_waits_for_the_party_to_be_between_encounters(self, mode):
        session = session_in(mode)
        state, streams = frozen_state(session), stream_states(session)
        result = session.execute(JoinParty(character_ref="guide"))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]
        assert list(result.events) == []
        assert (frozen_state(session), stream_states(session)) == (state, streams)

    def test_an_undefined_character_is_refused(self):
        session = people_session()
        assert_refused(
            session, JoinParty(character_ref="nobody"), "party.join.unknown_character", character_ref="nobody"
        )
        assert stream_states(session) == {}, "a refusal creates no stream"

    def test_a_character_joins_once(self):
        session = people_session()
        member_id = join(session, "guide")
        again = JoinParty(character_ref="guide")
        refusal = {"character_ref": "guide", "character": member_id}
        assert_refused(session, again, "party.join.already_joined", **refusal)

        assert session.execute(LeaveParty(character_ref="guide")).accepted
        assert_refused(session, again, "party.join.already_joined", **refusal)

    def test_a_character_who_died_does_not_join_again(self):
        session = people_session()
        member_id = join(session, "ward")
        assert session.execute(DamageMember(character_id=member_id, amount=50)).accepted
        assert has_condition(session.party.member(member_id), Condition.DEAD)
        refusal = {"character_ref": "ward", "character": member_id}
        assert_refused(session, JoinParty(character_ref="ward"), "party.join.already_joined", **refusal)
        # Nor after a referee takes the body out.
        assert session.execute(RemoveMember(character_id=member_id)).accepted
        assert_refused(session, JoinParty(character_ref="ward"), "party.join.already_joined", **refusal)

    def test_the_message_names_the_companion(self):
        session = people_session(ruleset=PLAYER_RUN)
        event = session.execute(JoinParty(character_ref="guide")).events[0]
        assert format_message(event) == "Brenna, a level 3 thief, joins the party as character-0005, a companion."

    def test_the_message_for_a_companion_the_referee_controls_has_no_level(self):
        # The event's class the players see marks it, so the referee's line has the class and no level, as the
        # players' has.
        session = people_session()
        event = session.execute(JoinParty(character_ref="guide")).events[0]
        assert format_message(event) == "Brenna, a thief, joins the party as character-0005, a companion."

    @pytest.mark.parametrize(
        ("item_ids", "worn", "shield", "wielded", "packed"),
        [
            (("plate_mail", "leather"), "plate_mail", None, [], ["leather"]),
            (("leather", "plate_mail"), "leather", None, [], ["plate_mail"]),
            (("shield", "two_handed_sword", "sword"), None, "shield", ["sword"], ["two_handed_sword"]),
            (("two_handed_sword", "shield", "sword"), None, None, ["two_handed_sword"], ["shield", "sword"]),
            (("dagger", "sword", "mace"), None, None, ["dagger", "sword"], ["mace"]),
            (("sword", "shield", "shield", "dagger"), None, "shield", ["sword"], ["shield", "dagger"]),
            (("dagger", "dagger", "dagger"), None, None, ["dagger", "dagger"], ["dagger"]),
        ],
        ids=[
            "two armours",
            "two armours reversed",
            "shield first",
            "two-handed first",
            "three weapons",
            "two shields",
            "three daggers",
        ],
    )
    def test_the_gear_is_worn_and_held_in_the_order_listed_as_far_as_two_hands_go(
        self, item_ids, worn, shield, wielded, packed
    ):
        character = CharacterSpec(id="x", name="Hild", class_id="fighter", level=1, item_ids=item_ids)
        session = people_session(character)
        join(session, "x")
        inventory = session.party.member(FIRST_JOINED).inventory
        assert (inventory.worn_armour.template.id if inventory.worn_armour else None) == worn
        assert (inventory.shield.template.id if inventory.shield else None) == shield
        assert [weapon.template.id for weapon in inventory.wielded] == wielded
        assert [item.template.id for item in inventory.items for _ in range(item.quantity)] == packed

    def test_a_class_carries_what_it_can_t_use(self):
        character = CharacterSpec(
            id="x", name="Wen", class_id="magic_user", level=1, item_ids=("leather", "sword", "dagger")
        )
        session = people_session(character)
        join(session, "x")
        inventory = session.party.member(FIRST_JOINED).inventory
        assert inventory.worn_armour is None
        assert [weapon.template.id for weapon in inventory.wielded] == ["dagger"]
        assert [item.template.id for item in inventory.items] == ["leather", "sword"]


# ---------------------------------------------------------------------- who controls a new companion


class TestCompanionControl:
    def test_the_option_defaults_to_the_referee_and_takes_two_values(self):
        assert Ruleset().companion_control == "referee"
        assert Ruleset(companion_control="player").companion_control == "player"
        with pytest.raises(ValidationError):
            Ruleset(companion_control="everyone")  # type: ignore[arg-type]

    def test_under_referee_the_companion_joins_with_the_referee(self):
        session = people_session()
        event = session.execute(JoinParty(character_ref="guide")).events[0]
        assert event.controller_id is None
        assert session.party.controller_of(FIRST_JOINED) is None

    def test_under_player_the_first_player_character_in_marching_order_takes_them(self):
        session = people_session(ruleset=PLAYER_RUN)
        event = session.execute(JoinParty(character_ref="guide")).events[0]
        assert event == MemberAddedEvent(
            character_id=FIRST_JOINED,
            name="Brenna",
            class_id="thief",
            level=3,
            kind=MemberKind.COMPANION,
            controller_id=LEAD,
        )
        assert session.party.controller_of(FIRST_JOINED) == LEAD

    def test_a_retainer_or_a_companion_ahead_of_the_player_characters_is_passed_over(self):
        party = Party(
            members=members_with_ids(),
            retainers=[retainer(LEAD, CLERIC)],
            companions=[CompanionRecord(member_id=THIEF, controller_id=CLERIC)],
        )
        session = people_session(ruleset=PLAYER_RUN, party=party)
        join(session, "guide")
        assert session.party.controller_of(FIRST_JOINED) == CLERIC

    def test_a_dead_player_character_is_passed_over_while_another_lives(self):
        session = people_session(ruleset=PLAYER_RUN)
        assert session.execute(DamageMember(character_id=LEAD, amount=99)).accepted
        join(session, "guide")
        assert session.party.controller_of(FIRST_JOINED) == THIEF

    def test_with_no_player_character_alive_the_first_one_s_player_still_takes_them(self):
        # The player of a dead character is still at the table. The party stands because a companion does.
        party = Party(members=members_with_ids(), companions=[CompanionRecord(member_id=MAGE)])
        session = people_session(ruleset=PLAYER_RUN, party=party)
        for member_id in (LEAD, THIEF, CLERIC):
            assert session.execute(DamageMember(character_id=member_id, amount=99)).accepted
        assert session.mode is SessionMode.TOWN
        join(session, "guide")
        assert session.party.controller_of(FIRST_JOINED) == LEAD

    def test_with_no_player_character_at_all_the_referee_takes_them(self):
        members = members_with_ids()
        party = Party(members=members, companions=[CompanionRecord(member_id=member.id) for member in members])
        session = people_session(ruleset=PLAYER_RUN, party=party)
        event = session.execute(JoinParty(character_ref="guide")).events[0]
        assert event.controller_id is None
        assert event.shown_class_id == "fighter"

    def test_the_option_changes_no_draw(self):
        for character_ref in ("guide", "prisoner", "ward"):
            referee_run, player_run = people_session(), people_session(ruleset=PLAYER_RUN)
            join(referee_run, character_ref)
            join(player_run, character_ref)
            assert stream_states(referee_run) == stream_states(player_run)
            assert referee_run.party.members[-1] == player_run.party.members[-1]


# ---------------------------------------------------------------------- taking control


class TestTakeControl:
    def test_the_command_is_a_play_command_legal_while_the_game_is_on(self):
        assert not (TakeControl.__doc__ or "").startswith("Referee:")
        in_play = {mode for mode in SessionMode if not mode.terminal and mode is not SessionMode.RETURNING}
        assert TakeControl.allowed_modes == in_play
        assert TakeControl not in CONSEQUENCE_COMMAND_CLASSES
        command = TakeControl(character_id=THIEF, member_id=FIRST_JOINED)
        assert parse_command(command.model_dump(mode="json")) == command

    def test_a_player_takes_a_companion_another_player_controls(self):
        session = people_session(ruleset=PLAYER_RUN)
        join(session, "guide")
        events = assert_free(session, TakeControl(character_id=THIEF, member_id=FIRST_JOINED))
        assert events == [
            ControlChangedEvent(character_id=FIRST_JOINED, controller_id=THIEF, previous_controller_id=LEAD)
        ]
        assert session.party.controller_of(FIRST_JOINED) == THIEF
        assert session.party.kind_of(FIRST_JOINED) is MemberKind.COMPANION

    def test_it_orders_the_character_who_takes_the_companion(self):
        session = people_session(ruleset=PLAYER_RUN)
        join(session, "guide")
        command = TakeControl(character_id=THIEF, member_id=FIRST_JOINED)
        assert session.ordered_members(command) == (THIEF,)

    def test_the_new_controller_can_be_dead(self):
        session = people_session(ruleset=PLAYER_RUN)
        join(session, "guide")
        assert session.execute(DamageMember(character_id=CLERIC, amount=99)).accepted
        assert_free(session, TakeControl(character_id=CLERIC, member_id=FIRST_JOINED))
        assert session.party.controller_of(FIRST_JOINED) == CLERIC

    def test_it_is_accepted_in_an_encounter_and_a_battle(self):
        for mode in ("encounter", "battle"):
            session = session_in(mode)
            session.party.companions = [CompanionRecord(member_id=MAGE, controller_id=LEAD)]
            assert_free(session, TakeControl(character_id=THIEF, member_id=MAGE))
            assert session.party.controller_of(MAGE) == THIEF

    def test_a_companion_the_referee_controls_stays_the_referee_s(self):
        session = people_session()
        join(session, "guide")
        take = TakeControl(character_id=THIEF, member_id=FIRST_JOINED)
        assert_refused(session, take, "party.control.referee_controls", character=FIRST_JOINED)
        # A referee hands the companion over, and then the players pass them on.
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert_free(session, take)
        assert session.execute(RevokeControl(member_id=FIRST_JOINED)).accepted
        assert_refused(session, take, "party.control.referee_controls", character=FIRST_JOINED)

    def test_a_retainer_is_never_passed_among_the_players(self):
        session = people_session()
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        take = TakeControl(character_id=THIEF, member_id=MAGE)
        assert_refused(session, take, "party.control.retainer", character=MAGE, employer=LEAD)
        assert session.execute(RevokeControl(member_id=MAGE)).accepted
        assert_refused(session, take, "party.control.retainer", character=MAGE, employer=LEAD)

    def test_the_other_refusals_in_the_order_the_session_checks_them(self):
        session = people_session(ruleset=PLAYER_RUN)
        join(session, "guide")
        join(session, "prisoner")
        unknown = "session.command.unknown_member"
        stranger = "character-0099"
        assert_refused(session, TakeControl(character_id=THIEF, member_id=stranger), unknown, character=stranger)
        assert_refused(session, TakeControl(character_id=stranger, member_id=FIRST_JOINED), unknown, character=stranger)
        assert_refused(
            session,
            TakeControl(character_id=THIEF, member_id=CLERIC),
            "party.control.player_character",
            character=CLERIC,
        )
        assert_refused(
            session,
            TakeControl(character_id=SECOND_JOINED, member_id=FIRST_JOINED),
            "party.control.controller_not_player_character",
            character=SECOND_JOINED,
            kind="companion",
        )
        assert_refused(
            session,
            TakeControl(character_id=LEAD, member_id=FIRST_JOINED),
            "party.control.unchanged",
            character=FIRST_JOINED,
        )

    @pytest.mark.parametrize("mode", ["game_over", "victory"])
    def test_it_is_refused_once_the_game_has_ended(self, mode):
        session = session_in(mode)
        result = session.execute(TakeControl(character_id=THIEF, member_id=MAGE))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]

    def test_the_record_survives_a_save_and_a_replay(self):
        session = people_session(ruleset=PLAYER_RUN)
        join(session, "guide")
        assert session.execute(TakeControl(character_id=CLERIC, member_id=FIRST_JOINED)).accepted
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert restored.party.controller_of(FIRST_JOINED) == CLERIC
        assert session_state(restored) == session_state(session)


# ---------------------------------------------------------------------- leaving


class TestLeaveParty:
    def test_the_companion_leaves_by_the_one_removal_path_with_the_reason_left(self):
        session = people_session()
        join(session, "guide")
        events = assert_free(session, LeaveParty(character_ref="guide"))
        assert events == [
            MemberRemovedEvent(
                character_id=FIRST_JOINED,
                name="Brenna",
                given_to=LEAD,
                reason=MemberLeaveReason.LEFT,
                waits_in_town=False,
            )
        ]
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC, MAGE]
        assert session.party.companions == []
        # The session still knows who the character was, so they don't join a second time.
        assert session.joined_characters == {"guide": FIRST_JOINED}
        assert format_message(events[0]) == (
            "Brenna parts from the party, and character-0001 takes their coins and treasure."
        )
        assert parse_any_event(events[0].model_dump(mode="json")) == events[0]

    def test_a_referee_s_removal_keeps_the_reason_removed(self):
        session = people_session()
        join(session, "guide")
        result = session.execute(RemoveMember(character_id=FIRST_JOINED))
        (removed,) = [event for event in result.events if isinstance(event, MemberRemovedEvent)]
        assert removed.reason is MemberLeaveReason.REMOVED
        assert MemberRemovedEvent(character_id=LEAD, name="Brakk").reason is MemberLeaveReason.REMOVED
        # An event written before the field existed reads as a referee's removal.
        old = removed.model_dump(mode="json")
        del old["reason"]
        assert parse_any_event(old).reason is MemberLeaveReason.REMOVED

    def test_the_reasons_are_the_shared_contract_s(self):
        assert [reason.value for reason in MemberLeaveReason] == [
            "removed",
            "deserted",
            "quit",
            "dismissed",
            "left",
            "left_behind",
            "retired",
        ]

    def test_their_own_gear_leaves_with_them_and_the_party_s_goods_stay(self):
        session = people_session()
        member_id = join(session, "guide")
        assert session.execute(GrantCoins(character_id=member_id, coins={"gp": 30, "sp": 4})).accepted
        assert session.execute(GrantValuable(character_id=member_id, kind="gem", name="Opal", value_gp=100)).accepted
        assert session.execute(GrantItem(character_id=member_id, item_id="potion_of_healing")).accepted
        lead_before = session.party.member(LEAD).inventory.model_copy(deep=True)

        result = session.execute(LeaveParty(character_ref="guide"))

        given, removed = result.events
        assert isinstance(given, ItemsGivenEvent) and isinstance(removed, MemberRemovedEvent)
        assert (given.character_id, given.recipient_id) == (member_id, LEAD)
        assert given.item_ids == ("magic-item-0001", "valuable-0001")
        assert given.coins.model_dump() == {"pp": 0, "gp": 30, "ep": 0, "sp": 4, "cp": 0}
        assert removed.given_to == LEAD and removed.reason is MemberLeaveReason.LEFT
        lead = session.party.member(LEAD).inventory
        assert lead.purse.gp == lead_before.purse.gp + 30 and lead.purse.sp == lead_before.purse.sp + 4
        assert [valuable.name for valuable in lead.valuables] == ["Opal"]
        assert [item.instance_id for item in lead.items if hasattr(item, "instance_id")] == ["magic-item-0001"]
        # The leather, the sword, and the rope went with her: nobody in the party has them.
        carried = {
            instance.template.id
            for member in session.party.members
            for instance in member.inventory.all_instances()
            if not hasattr(instance, "instance_id")
        }
        assert "rope" not in carried
        assert (
            format_message(removed) == "Brenna parts from the party, and character-0001 takes their coins and treasure."
        )

    def test_an_item_the_adventure_depends_on_stays_with_the_party(self):
        from crawl_fixtures import build_gated_adventure

        session = GameSession.new(build_party(), with_people(build_gated_adventure()), seed=SEED)
        member_id = join(session, "guide")
        assert session.execute(GrantItem(character_id=member_id, item_id="brass_key")).accepted
        assert session.execute(GrantItem(character_id=member_id, item_id="torch", quantity=2)).accepted

        result = session.execute(LeaveParty(character_ref="guide"))

        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.item_ids == ("brass_key",)
        held = [
            item.template.id for item in session.party.member(LEAD).inventory.items if not hasattr(item, "instance_id")
        ]
        assert "brass_key" in held

    def test_the_goods_go_to_the_first_other_member_who_can_act(self):
        session = people_session()
        member_id = join(session, "guide")
        assert session.execute(GrantCoins(character_id=member_id, coins={"gp": 5})).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=99)).accepted
        result = session.execute(LeaveParty(character_ref="guide"))
        assert result.events[-1].given_to == THIEF

    @pytest.mark.parametrize(
        "reason",
        [
            MemberLeaveReason.LEFT,
            MemberLeaveReason.QUIT,
            MemberLeaveReason.DISMISSED,
            MemberLeaveReason.DESERTED,
            MemberLeaveReason.REMOVED,
        ],
        ids=str,
    )
    def test_the_reason_decides_what_stays_with_the_party(self, reason):
        session = people_session()
        member_id = join(session, "guide")
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantCoins(character_id=member_id, coins={"gp": 30})).accepted
        assert session.execute(GrantValuable(character_id=member_id, kind="gem", name="Opal", value_gp=100)).accepted
        assert session.execute(GrantItem(character_id=member_id, item_id="potion_of_healing")).accepted
        found = session.party_valuation_cp() - session.treasure_snapshot_cp
        member = session.party.member(member_id)
        _control._drop_record(session.party, member_id)
        # The command that takes the member out names who takes the goods, except for a deserter, who leaves with them.
        recipient = None if reason is MemberLeaveReason.DESERTED else session.party.member(LEAD)

        events = _remove_one_member(session, member, recipient, removed_with=None, reason=reason)

        lead = session.party.member(LEAD).inventory
        kept_by_lead = (
            lead.purse.gp >= 30,
            [valuable.name for valuable in lead.valuables],
            [item.template_id for item in lead.items if hasattr(item, "instance_id")],
            any(not hasattr(item, "instance_id") and item.template.id == "rope" for item in lead.items),
        )
        removed = events[-1]
        if reason is MemberLeaveReason.REMOVED:
            # A referee's removal with a recipient hands over everything, the rope included.
            assert kept_by_lead == (True, ["Opal"], ["potion_of_healing"], True)
            assert removed.given_to == LEAD
        elif reason is MemberLeaveReason.DESERTED:
            # A deserter takes it all, since the adventure depends on none of it.
            assert kept_by_lead == (False, [], [], False)
            assert removed.given_to is None
        else:
            # A member who leaves in good order keeps their own gear and hands over the party's goods.
            assert kept_by_lead == (True, ["Opal"], ["potion_of_healing"], False)
            assert removed.given_to == LEAD
        assert removed.reason is reason
        if reason is not MemberLeaveReason.DESERTED:
            # Nothing of value left the party, or what left came off the baseline, so the award doesn't change.
            assert session.party_valuation_cp() - session.treasure_snapshot_cp == found

    def test_a_companion_who_carries_nothing_of_the_party_s_hands_nothing_over(self):
        session = people_session()
        join(session, "prisoner")
        (removed,) = session.execute(LeaveParty(character_ref="prisoner")).events
        # The event names who would have taken the party's goods, as for a retainer who quits.
        assert removed.given_to == LEAD

    def test_a_dead_companion_leaves_as_a_body(self):
        session = people_session()
        member_id = join(session, "ward")
        assert session.execute(DamageMember(character_id=member_id, amount=50)).accepted
        (removed,) = session.execute(LeaveParty(character_ref="ward")).events
        assert removed.reason is MemberLeaveReason.LEFT

    @pytest.mark.parametrize("mode", ["encounter", "battle", "game_over", "victory"])
    def test_nobody_leaves_in_the_middle_of_an_encounter_or_after_the_end(self, mode):
        session = session_in(mode)
        result = session.execute(LeaveParty(character_ref="guide"))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]

    def test_the_refusals(self):
        session = people_session()
        leave = LeaveParty(character_ref="guide")
        assert_refused(
            session, LeaveParty(character_ref="nobody"), "party.leave.unknown_character", character_ref="nobody"
        )
        assert_refused(session, leave, "party.leave.not_in_party", character_ref="guide")
        member_id = join(session, "guide")
        assert session.execute(LeaveParty(character_ref="guide")).accepted
        assert_refused(session, leave, "party.leave.not_in_party", character_ref="guide")
        assert member_id == FIRST_JOINED

    def test_a_character_who_became_another_kind_of_member_is_not_taken_out(self):
        session = people_session()
        guide, prisoner = join(session, "guide"), join(session, "prisoner")
        assert session.execute(MakePlayerCharacter(member_id=guide)).accepted
        assert session.execute(SetRetainer(member_id=prisoner, employer_id=LEAD)).accepted
        assert_refused(
            session,
            LeaveParty(character_ref="guide"),
            "party.leave.not_companion",
            character=guide,
            kind="player_character",
        )
        assert_refused(
            session,
            LeaveParty(character_ref="prisoner"),
            "party.leave.not_companion",
            character=prisoner,
            kind="retainer",
        )

    def test_the_last_member_standing_does_not_leave(self):
        session = people_session()
        join(session, "guide")
        for member_id in (LEAD, THIEF, CLERIC, MAGE):
            assert session.execute(DamageMember(character_id=member_id, amount=99)).accepted
        assert session.mode is SessionMode.TOWN, "the companion stands, so the game goes on"
        assert_refused(session, LeaveParty(character_ref="guide"), "party.remove.last_standing", character=FIRST_JOINED)


# ---------------------------------------------------------------------- the patterns


def watching(session: GameSession, *patterns) -> list[str]:
    """Register an interpreter over one trigger for each pattern, each setting a flag, and return the flags' keys."""
    keys = [f"seen.{index}" for index in range(len(patterns))]
    triggers = tuple(
        TriggerSpec(id=key, when=pattern, consequences=(SetFlag(key=key, value=True),), repeatable=True)
        for key, pattern in zip(keys, patterns, strict=True)
    )
    session.adventure = session.adventure.model_copy(update={"triggers": triggers})
    session.register_listener(Interpreter(session))
    return keys


def seen(session: GameSession) -> list[str]:
    return sorted(key for key in session.flags if key.startswith("seen."))


class TestThePatterns:
    def test_each_pattern_parses_from_its_document_form(self):
        adapter = TypeAdapter(TriggerPattern)
        for pattern in (
            MemberJoinedPattern(),
            MemberJoinedPattern(character_ref="guide", kind="companion"),
            MemberLeftPattern(character_ref="guide", reason="left"),
            MemberDiedPattern(character_ref="ward"),
        ):
            assert adapter.validate_python(pattern.model_dump(mode="json")) == pattern
        assert MemberJoinedPattern().pattern_type == "member_joined"
        assert MemberLeftPattern().pattern_type == "member_left"
        assert MemberDiedPattern().pattern_type == "member_died"
        for bad in ({"character_ref": ""}, {"kind": "pet"}):
            with pytest.raises(ValidationError):
                MemberJoinedPattern(**bad)
        with pytest.raises(ValidationError):
            MemberLeftPattern(reason="bored")  # type: ignore[arg-type]

    def test_joined_matches_by_character_and_by_kind(self):
        session = people_session()
        keys = watching(
            session,
            MemberJoinedPattern(),
            MemberJoinedPattern(character_ref="guide"),
            MemberJoinedPattern(character_ref="ward"),
            MemberJoinedPattern(kind="companion"),
            MemberJoinedPattern(kind="player_character"),
        )
        join(session, "guide")
        assert seen(session) == [keys[0], keys[1], keys[3]]

    def test_joined_with_no_character_matches_a_member_a_referee_adds(self):
        session = people_session()
        keys = watching(
            session,
            MemberJoinedPattern(),
            MemberJoinedPattern(kind="player_character"),
            MemberJoinedPattern(kind="companion"),
        )
        assert session.execute(AddMember(character=recruit())).accepted
        assert seen(session) == keys[:2]

    def test_left_matches_by_character_and_by_reason(self):
        session = people_session()
        join(session, "guide")
        join(session, "prisoner")
        keys = watching(
            session,
            MemberLeftPattern(),
            MemberLeftPattern(character_ref="guide"),
            MemberLeftPattern(character_ref="prisoner"),
            MemberLeftPattern(reason="left"),
            MemberLeftPattern(reason="removed"),
            MemberLeftPattern(character_ref="guide", reason="removed"),
        )
        assert session.execute(LeaveParty(character_ref="guide")).accepted
        assert seen(session) == [keys[0], keys[1], keys[3]]

    def test_left_tells_a_referee_s_removal_from_a_companion_s_leaving(self):
        session = people_session()
        member_id = join(session, "guide")
        keys = watching(
            session,
            MemberLeftPattern(character_ref="guide", reason="left"),
            MemberLeftPattern(character_ref="guide", reason="removed"),
            MemberLeftPattern(character_ref="guide"),
        )
        assert session.execute(RemoveMember(character_id=member_id)).accepted
        assert seen(session) == keys[1:]

    def test_died_matches_the_character_and_no_one_else(self):
        session = people_session()
        ward = join(session, "ward")
        join(session, "guide")
        keys = watching(
            session,
            MemberDiedPattern(),
            MemberDiedPattern(character_ref="ward"),
            MemberDiedPattern(character_ref="guide"),
        )
        assert session.execute(DamageMember(character_id=LEAD, amount=99)).accepted
        assert seen(session) == [keys[0]], "a player character's death is a member's, and not the ward's"
        assert session.execute(DamageMember(character_id=ward, amount=99)).accepted
        assert seen(session) == keys[:2]

    def test_a_character_who_has_not_joined_matches_nothing(self):
        session = people_session()
        keys = watching(session, MemberDiedPattern(character_ref="ward"), MemberLeftPattern(character_ref="ward"))
        assert session.execute(DamageMember(character_id=MAGE, amount=99)).accepted
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        assert seen(session) == [] and keys

    def test_died_does_not_match_the_death_of_a_monster_or_of_an_npc_adventurer(self):
        session = session_in("battle")
        monster_id = next(iter(session.monsters))
        anyone, the_ward = MemberDiedPattern(), MemberDiedPattern(character_ref="ward")
        death = DeathEvent(code="combat.death.died", target_id=monster_id)
        assert not _matches(anyone, death, session) and not _matches(the_ward, death, session)
        session.npcs["npc-0001"] = session.party.members[0].model_copy(update={"id": "npc-0001"})
        assert not _matches(anyone, DeathEvent(code="combat.death.died", target_id="npc-0001"), session)
        assert _matches(anyone, DeathEvent(code="combat.death.died", target_id=MAGE), session)
        # Fire or acid that destroys a body for good reports a second event, which is no second death.
        assert not _matches(anyone, DeathEvent(code="combat.death.permanent", target_id=MAGE), session)


# ---------------------------------------------------------------------- the author's scenario


def play_the_hold(session: GameSession) -> list:
    """Walk the hold end to end, and return each command's result. The ward dies on the stair."""
    commands = [
        EnterDungeon(dungeon_id="hold"),
        MoveParty(direction=Direction.EAST),
        MoveParty(direction=Direction.EAST),
        MoveParty(direction=Direction.EAST),
        DamageMember(character_id="character-0006", amount=10),
        MoveParty(direction=Direction.EAST),
    ]
    results = []
    for command in commands:
        result = session.execute(command)
        assert result.accepted, (command, result.rejections)
        results.append(result)
    return results


def codes(result) -> list[str]:
    return [event.code for event in result.events]


class TestTheAuthorsScenario:
    def test_the_guide_and_the_ward_join_at_the_door_as_one_trigger_s_two_consequences(self):
        session = hold_session()
        result = session.execute(EnterDungeon(dungeon_id="hold"))
        assert codes(result) == [
            "exploration.location.entered",
            "session.trigger.fired",
            "session.member.added",
            "session.member.added",
            "session.quest.activated",
        ]
        assert [member.name for member in session.party.members][4:] == ["Brenna", "Lady Orla"]
        assert session.joined_characters == {"guide": "character-0005", "ward": "character-0006"}
        assert session.quests["escort"].status == "active"
        assert all(command.source == "trigger:met-at-the-door" for command in session.command_log[1:3])

    def test_a_prisoner_written_as_a_monster_joins_when_the_encounter_ends(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        result = session.execute(MoveParty(direction=Direction.EAST))
        # The acolyte in the cell is a monster. The trigger ends the encounter and has the character join.
        assert codes(result)[-5:] == [
            "encounter.stance.changed",
            "session.trigger.fired",
            "encounter.ended",
            "session.member.added",
            "session.journal.entry_added",
        ]
        assert session.mode is SessionMode.EXPLORING and session.encounter is None
        prisoner = session.party.members[-1]
        assert (prisoner.name, prisoner.class_id, prisoner.level) == ("Ansel", "cleric", 2)
        assert session.party.kind_of(prisoner.id) is MemberKind.COMPANION
        assert session.journal[-1].text == "Ansel walks out of the cell with us."

    def test_the_guide_leaves_on_a_trigger(self):
        session = hold_session()
        results = play_the_hold(session)
        assert codes(results[3]) == [
            "exploration.party.moved",
            "exploration.location.entered",
            "session.trigger.fired",
            "session.member.removed",
            "session.trigger.fired",
            "session.flag.set",
        ]
        (left,) = [event for event in results[3].events if isinstance(event, MemberRemovedEvent)]
        assert (left.name, left.reason) == ("Brenna", MemberLeaveReason.LEFT)
        assert session.flags["guide.gone"] is True
        assert "Brenna" not in [member.name for member in session.party.members]

    def test_the_escort_quest_fails_when_the_ward_dies(self):
        session = hold_session()
        gold = session.member(LEAD).inventory.purse.gp
        results = play_the_hold(session)
        assert codes(results[4])[-1] == "session.quest.failed"
        assert session.command_log[-2] == FailQuest(quest_id="escort", source="quest:escort")
        assert session.journal[-1].text == "Lady Orla is dead, and the escort has failed."
        (shown,) = session.view(Visibility.PLAYER).quests
        assert (shown.name, shown.status) == ("The Lady's Road", "failed")
        # The party reached the shrine, and the objective stayed open: nobody was delivered, and nobody is paid.
        assert session.dungeon_state.location.position == (4, 0)
        assert codes(results[5]) == ["exploration.party.moved", "exploration.location.entered"]
        assert session.quests["escort"].status == "failed"
        assert session.quests["escort"].objectives["deliver"].complete is False
        refused = session.execute(CompleteQuest(quest_id="escort", grant_rewards=True))
        assert [(rejection.code, rejection.params) for rejection in refused.rejections] == [
            ("session.command.quest_state", {"quest": "escort", "state": "failed"})
        ]
        assert session.member(LEAD).inventory.purse.gp == gold

    def test_the_escort_quest_ignores_another_member_s_death(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        assert session.execute(DamageMember(character_id=MAGE, amount=99)).accepted
        assert session.quests["escort"].status == "active"

    def test_the_escort_quest_completes_when_the_ward_arrives_alive(self):
        session = hold_session()
        gold = session.member(LEAD).inventory.purse.gp
        session.execute(EnterDungeon(dungeon_id="hold"))
        for _ in range(4):
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert session.quests["escort"].objectives["deliver"].complete is True
        assert session.quests["escort"].status == "completed"
        assert session.member(LEAD).inventory.purse.gp == gold + ESCORT_FEE.gp
        # She dies after she arrived, and the quest stays completed.
        assert session.execute(DamageMember(character_id="character-0006", amount=10)).accepted
        assert session.quests["escort"].status == "completed"

    @pytest.mark.parametrize("ruleset", [Ruleset(), PLAYER_RUN], ids=["referee", "player"])
    def test_a_save_at_every_command_boundary_loads_and_plays_on_to_the_same_end(self, ruleset):
        straight = hold_session(ruleset)
        play_the_hold(straight)
        log = list(straight.command_log)
        played = [command for command in log if command.source is None]
        assert len(log) > len(played), "the triggers' commands are in the log too"

        for stop in range(len(played) + 1):
            session = hold_session(ruleset)
            for command in played[:stop]:
                assert session.execute(command).accepted
            document = json.loads(json.dumps(save_game(session)))
            restored = load_game(document)
            assert session_state(restored) == session_state(session), stop
            assert restored.joined_characters == session.joined_characters
            assert restored.view(Visibility.PLAYER) == session.view(Visibility.PLAYER)
            restored.register_listener(Interpreter(restored))
            for command in played[stop:]:
                assert restored.execute(command).accepted
            assert session_state(restored) == session_state(straight), stop

    def test_the_game_replays_from_its_seed_and_its_log(self):
        from osrlib.core.character import party_to_document

        party = build_party()
        document = party_to_document(party.members)
        session = GameSession.new(party, hold_adventure(), seed=SEED)
        session.register_listener(Interpreter(session))
        play_the_hold(session)
        replayed = replay_game(SEED, document, hold_adventure(), Ruleset(), session.command_log)
        # A replay runs no listener, so it has no listener state and none of the events a listener wrote.
        expected = session_state(session, include_event_log=False)
        expected["adventure_state"]["listener_state"] = {}
        assert session_state(replayed, include_event_log=False) == expected

    def test_a_save_with_a_joined_character_the_adventure_lacks_does_not_load(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["adventure_state"]["joined_characters"]["stowaway"] = "character-0009"
        with pytest.raises(ContentValidationError, match="joined_characters names 'stowaway'"):
            load_game(document)

    def test_a_save_that_gives_a_character_an_id_the_session_never_gave_out_does_not_load(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        document = json.loads(json.dumps(save_game(session)))
        assert document["payload"]["adventure_state"]["joined_characters"] == {
            "guide": "character-0005",
            "ward": "character-0006",
        }
        document["payload"]["adventure_state"]["joined_characters"]["prisoner"] = "character-0007"
        with pytest.raises(ContentValidationError, match="hasn't given out"):
            load_game(document)

    def test_a_save_that_names_a_member_who_left_loads(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        assert session.execute(LeaveParty(character_ref="guide")).accepted
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert restored.joined_characters == {"guide": "character-0005", "ward": "character-0006"}

    def test_a_save_that_gives_two_characters_one_member_does_not_load(self):
        session = hold_session()
        session.execute(EnterDungeon(dungeon_id="hold"))
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["adventure_state"]["joined_characters"]["ward"] = "character-0005"
        with pytest.raises(ContentValidationError, match="who is another's"):
            load_game(document)

    def test_a_save_from_before_the_block_existed_loads_with_nobody_joined(self):
        document = json.loads(json.dumps(save_game(hold_session())))
        del document["payload"]["adventure_state"]["joined_characters"]
        assert load_game(document).joined_characters == {}


# ---------------------------------------------------------------------- a corrupted save

CORRUPTIONS: dict[str, object] = {
    **save_types.WRONG,
    "negative": -1,
    "huge": 10**9,
    "fraction": 1.5,
    "empty string": "",
    "a member who isn't there": "character-9999",
    "another member": "character-0001",
}
"""One value of each JSON type, and the values a number or an id in these blocks could be wrongly given."""

COMPANION_BLOCKS = (
    ("adventure_state", "joined_characters"),
    ("party_state", "party", "companions"),
    ("adventure", "characters"),
)
"""The parts of a save that exist for companions: who joined as whom, the records, and the people to join."""


def _use_the_companions(game: GameSession) -> None:
    """Build both views and send each companion command, the way a client would after a load."""
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    for ref in ("guide", "prisoner", "ward", "nobody"):
        game.execute(JoinParty(character_ref=ref))
    for member in list(game.party.members):
        game.execute(TakeControl(character_id=LEAD, member_id=member.id))
        game.execute(DamageMember(character_id=member.id, amount=1))
    for _ in range(2):
        game.execute(MoveParty(direction=Direction.EAST))
    game.view(Visibility.PLAYER)
    for ref in ("guide", "prisoner", "ward", "nobody"):
        game.execute(LeaveParty(character_ref=ref))
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    load_game(json.loads(json.dumps(save_game(game))))


@pytest.mark.slow
def test_a_save_with_a_corrupted_companion_block_is_refused_or_plays():
    # A load that isn't refused has to give a session that builds its views and takes commands without raising.
    session = hold_session()
    assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    document = json.loads(json.dumps(save_game(session)))
    assert set(document["payload"]["adventure_state"]["joined_characters"]) == {"guide", "ward", "prisoner"}
    outcomes = {"refused": 0, "played": 0}
    for path, _value in save_types._nodes(document["payload"]):
        if not any(path[: len(block)] == block for block in COMPANION_BLOCKS):
            continue
        for label, new in CORRUPTIONS.items():
            corrupted = save_types._changed(document, path, new)
            try:
                try:
                    game = load_game(corrupted)
                except ContentValidationError:
                    outcomes["refused"] += 1
                    continue
                _use_the_companions(game)
                outcomes["played"] += 1
            except Exception as error:
                where = "/".join(map(str, path))
                raise AssertionError(f"{where} = {label} raised {error!r}") from error
    assert outcomes["refused"] > 100 and outcomes["played"] > 10


# ---------------------------------------------------------------------- replaying a party with records


class TestReplayWithRecords:
    def test_a_game_started_with_records_replays_when_the_records_are_passed(self):
        from osrlib.core.character import party_to_document

        retainers = [retainer(MAGE, LEAD)]
        companions = [CompanionRecord(member_id=CLERIC, controller_id=THIEF, xp_share_pct=25)]
        members = members_with_ids()
        document = party_to_document(members)
        adventure = with_people(build_adventure(wandering_chance=0))
        party = Party(members=members, retainers=list(retainers), companions=list(companions))
        session = GameSession.new(party, adventure, seed=SEED)
        for command in (
            JoinParty(character_ref="guide"),
            EnterDungeon(dungeon_id="delve"),
            MoveParty(direction=Direction.EAST),
            LeaveParty(character_ref="guide"),
        ):
            assert session.execute(command).accepted

        replayed = replay_game(
            SEED, document, adventure, Ruleset(), session.command_log, retainers=retainers, companions=companions
        )

        assert session_state(replayed, include_event_log=False) == session_state(session, include_event_log=False)
        assert replayed.party.retainers == session.party.retainers
        assert replayed.party.companions == session.party.companions

    def test_without_the_records_the_replay_starts_from_player_characters_as_it_always_has(self):
        from osrlib.core.character import party_to_document

        members = members_with_ids()
        replayed = replay_game(SEED, party_to_document(members), build_adventure(), Ruleset(), [])
        assert replayed.party.retainers == [] and replayed.party.companions == []

    def test_records_that_do_not_fit_the_party_are_refused(self):
        from osrlib.core.character import party_to_document

        document = party_to_document(members_with_ids())
        stray = [CompanionRecord(member_id="character-0099")]
        with pytest.raises(ContentValidationError):
            replay_game(SEED, document, build_adventure(), Ruleset(), [], companions=stray)


def test_a_refusal_never_creates_the_stream_a_join_would_use():
    session = people_session()
    for command in (
        JoinParty(character_ref="nobody"),
        LeaveParty(character_ref="guide"),
        TakeControl(character_id=LEAD, member_id=THIEF),
    ):
        state = frozen_state(session)
        assert not session.execute(command).accepted
        assert frozen_state(session) == state
        assert stream_states(session) == {}


def test_the_class_of_a_character_who_joins_is_one_the_kernel_builds():
    classes = load_classes()
    for class_id in ("cleric", "dwarf", "elf", "fighter", "halfling", "magic_user", "thief"):
        session = people_session(spec(class_id=class_id, level=2))
        member = session.party.member(join(session, "stranger"))
        assert member.class_id == class_id and member.level == 2
        assert member.xp == classes.get(class_id).row(2).xp
