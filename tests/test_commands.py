"""Tests for the command models: discriminator, round-trips, modes, and the envelope."""

import json

import pytest
from pydantic import ValidationError

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    CONSEQUENCE_COMMAND_CLASSES,
    BattleDeclaration,
    Command,
    CommandResult,
    ConsequenceCommand,
    LeaveParty,
    MoveParty,
    ResolveBattleRound,
    SessionMode,
    SetBattlefield,
    SpawnMonsters,
    parse_command,
)
from osrlib.crawl.dungeon import Direction
from osrlib.errors import ContentValidationError

REFEREE_COMMANDS = {
    "apply_hazard",
    "lift_modifier",
    "grant_item",
    "grant_coins",
    "award_xp",
    "set_flag",
    "spawn_monsters",
    "spawn_npc_party",
    "set_door_state",
    "place_party",
    "advance_time",
    "identify_item",
    "roll_dice",
    "mark_trigger_fired",
    "add_journal_entry",
    "record_note",
    "activate_quest",
    "reveal_objective",
    "complete_objective",
    "complete_quest",
    "fail_quest",
    "end_encounter",
    "remove_item",
    "remove_coins",
    "add_member",
    "remove_member",
    "set_carrying_treasure",
    "set_trap_state",
    "damage_member",
    "heal_member",
    "set_member_condition",
    "clear_member_condition",
    "set_hidden_state",
    "increment_flag",
    "roll_flag",
    "resolve_area",
    "grant_valuable",
    "set_group_morale",
    "set_battlefield",
    "grant_control",
    "revoke_control",
    "set_retainer",
    "make_player_character",
    "set_reputation",
    "set_hiring_ill_will",
    "check_loyalty",
    "join_party",
    "leave_party",
    "hold_until_encounter_ends",
    "conclude_rest",
}

_BETWEEN_ENCOUNTERS = frozenset({SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING})

# The referee commands that move the party or put monsters in front of it, each legal only
# where the session can accept it. A terminal session withholds all three, because each
# would resume play, except that `PlaceParty` stays legal in `game_over`, where carrying
# the fallen to town is the first step of the revival flow. `PlaceParty` can't move the
# party out of an open encounter. Both spawns work in a dungeon or on the road.
# Only `SpawnMonsters` can add a group to an open encounter.
SPAWN_AND_PLACE_CARVE_OUTS = {
    "place_party": frozenset(SessionMode) - _BETWEEN_ENCOUNTERS - {SessionMode.GAME_OVER},
    "spawn_monsters": frozenset(SessionMode)
    - frozenset(
        {SessionMode.EXPLORING, SessionMode.TRAVELING, SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
    ),
    "spawn_npc_party": frozenset(SessionMode) - frozenset({SessionMode.EXPLORING, SessionMode.TRAVELING}),
}

# The referee commands that act on an open encounter, so only the three modes that have
# one accept them: `EndEncounter` closes the encounter, and there's none to close in
# town, while exploring, or once the session has ended. `SetBattlefield` hands the
# encounter a field, which only an encounter or a battle on the grid can use under every
# ruleset. A tactical one also accepts it in `battle`, on the way to the grid on a hex.
_OPEN_ENCOUNTER = frozenset({SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL})
ENCOUNTER_BOUND_CARVE_OUTS = {
    "end_encounter": frozenset(SessionMode) - _OPEN_ENCOUNTER,
    "set_group_morale": frozenset(SessionMode) - _OPEN_ENCOUNTER,
    "set_battlefield": frozenset(SessionMode) - frozenset({SessionMode.ENCOUNTER, SessionMode.TACTICAL}),
    "hold_until_encounter_ends": frozenset(SessionMode) - _OPEN_ENCOUNTER,
}

# The referee commands that change who is in the party, so only the three modes where the
# party is between encounters accept them: an open encounter or battle has already
# settled surprise, the chase pace, and who declares, and an ended session would restart.
ROSTER_CARVE_OUTS = {
    "add_member": frozenset(SessionMode) - _BETWEEN_ENCOUNTERS,
    "remove_member": frozenset(SessionMode) - _BETWEEN_ENCOUNTERS,
    "join_party": frozenset(SessionMode) - _BETWEEN_ENCOUNTERS,
    "leave_party": frozenset(SessionMode) - _BETWEEN_ENCOUNTERS,
}

# The referee command that rolls a retainer's loyalty check in peril. A retainer who fails
# deserts and leaves the party, and an ended session has no danger to check for and takes no
# change to who is in the party, so the terminal modes withhold it.
LOYALTY_CARVE_OUTS = {
    "check_loyalty": frozenset({SessionMode.GAME_OVER, SessionMode.VICTORY, SessionMode.LEFT}),
}

# Every referee command's withheld modes, keyed by command type. A referee command
# missing from this map is legal in every mode but `returning`, which withholds them all.
REFEREE_CARVE_OUTS = SPAWN_AND_PLACE_CARVE_OUTS | ENCOUNTER_BOUND_CARVE_OUTS | ROSTER_CARVE_OUTS | LOYALTY_CARVE_OUTS


def _recruit() -> Character:
    """A fresh level 1 fighter with no id, the shape `AddMember` carries."""
    return Character(
        name="Ylva",
        class_id="fighter",
        race="human",
        level=1,
        xp=0,
        scores={ability: 12 for ability in AbilityScore},
        alignment="neutral",
        max_hp=7,
        current_hp=7,
    )


def sample_command(command_class):
    samples = {
        "MoveParty": dict(direction="north"),
        "TurnParty": dict(facing="east"),
        "ReorderParty": dict(order=("pc-2", "pc-1")),
        "OpenDoor": dict(direction="north"),
        "CloseDoor": dict(direction="north"),
        "ForceDoor": dict(direction="north", character_id="pc-1"),
        "WedgeDoor": dict(direction="north"),
        "ListenAtDoor": dict(direction="north", character_id="pc-1"),
        "PickLock": dict(direction="north", character_id="pc-1"),
        "Search": dict(character_id="pc-1", kind="secret_doors"),
        "InspectTreasure": dict(character_id="pc-1", feature_id="chest-1"),
        "RemoveTreasureTrap": dict(character_id="pc-1", feature_id="chest-1"),
        "TakeTreasure": dict(feature_id="chest-1"),
        "DropItems": dict(character_id="pc-1", item_ids=("torch",)),
        "GiveItems": dict(character_id="pc-1", recipient_id="pc-2", item_ids=("torch",)),
        "LightSource": dict(character_id="pc-1", item_id="torch"),
        "ExtinguishSource": dict(character_id="pc-1"),
        "EquipItem": dict(character_id="pc-1", item_id="sword"),
        "UnequipItem": dict(character_id="pc-1", item_id="sword"),
        "Rest": dict(kind="turn"),
        "PrepareSpells": dict(character_id="pc-1"),
        "LearnSpell": dict(character_id="pc-1", spell_id="sleep"),
        "CastSpell": dict(character_id="pc-1", spell_id="light", mode="illuminate"),
        "UseStairs": dict(),
        "EnterDungeon": dict(dungeon_id="delve"),
        "EndExpedition": dict(),
        "LeaveAdventure": dict(),
        "ResumeAdventure": dict(),
        "TravelToTown": dict(),
        "PurchaseEquipment": dict(character_id="pc-1", item_ids=("torch",)),
        "Parley": dict(character_id="pc-1"),
        "Evade": dict(drop="treasure"),
        "EngageBattle": dict(),
        "Wait": dict(),
        "PartWays": dict(),
        "Approach": dict(),
        "SetOut": dict(),
        "Travel": dict(direction="northeast", forced=True),
        "EnterTown": dict(),
        "LeaveDungeon": dict(),
        "TurnUndead": dict(character_id="pc-1"),
        "ResolveBattleRound": dict(
            declarations=(BattleDeclaration(character_id="pc-1", action="attack", target_group_id="group-1"),)
        ),
        "GrantItem": dict(character_id="pc-1", item_id="torch", quantity=6),
        "GrantCoins": dict(character_id="pc-1", coins={"gp": 100}),
        "AwardXP": dict(character_id="pc-1", amount=100),
        "SetFlag": dict(key="portcullis_open", value=True),
        "SpawnMonsters": dict(template_id="goblin", count_dice="2d4", distance_feet=60),
        "SetDoorState": dict(dungeon_id="delve", level_number=1, x=2, y=0, direction="south", open=True),
        "PlaceParty": dict(location={"kind": "town"}),
        "AdvanceTime": dict(n=2, unit="turn"),
        "UseItem": dict(character_id="character-0001", item_id="magic-item-0001"),
        "IdentifyItem": dict(character_id="character-0001", item_id="magic-item-0001"),
        "SpawnNpcParty": dict(party_kind="basic", distance_feet=60),
        "DeclareTacticalRound": dict(declarations=({"character_id": "pc-1", "move": "retreat"},)),
        "MoveCombatant": dict(character_id="pc-1", path=((1, 0), (2, 0)), exit=None),
        "EndTacticalTurn": dict(character_id="pc-1", delay=True),
        "TakeTacticalAction": dict(action={"character_id": "pc-1", "action": "attack", "targets": ("monster-0001",)}),
        "SetBattlefield": dict(battlefield={"width": 6, "height": 2}, party_anchor=(0, 0), monster_anchor=(5, 1)),
        "SellTreasure": dict(item_ids=("valuable-0001",)),
        "PurchaseHealing": dict(character_id="character-0001", service="cure_light_wounds"),
        "RollDice": dict(expression="2d6"),
        "MarkTriggerFired": dict(trigger_id="lever-east"),
        "AddJournalEntry": dict(text="The lever grinds; somewhere below, a portcullis rises."),
        "RecordNote": dict(text="The east lever is the only one that answers."),
        "ActivateQuest": dict(quest_id="the-idol"),
        "RevealObjective": dict(quest_id="the-idol", objective_id="return-home"),
        "CompleteObjective": dict(quest_id="the-idol", objective_id="recover-idol"),
        "CompleteQuest": dict(quest_id="the-idol"),
        "FailQuest": dict(quest_id="the-idol"),
        "ConcludeRest": dict(reason="food", days=3, days_asked=14, rounds_total=25_920),
        "EndEncounter": dict(outcome="parley", resolve_area=True),
        "RemoveItem": dict(character_id="pc-1", item_id="torch", quantity=2),
        "RemoveCoins": dict(character_id="pc-1", coins={"gp": 5}),
        "AddMember": dict(character=_recruit()),
        "RemoveMember": dict(character_id="character-0002", give_to="character-0001"),
        "ExchangeCoins": dict(character_id="character-0001", coins={"gp": 1903, "sp": 887}, into="fewest"),
        "SetCarryingTreasure": dict(character_id="character-0002", carrying=True),
        "SetTrapState": dict(dungeon_id="delve", level_number=1, area_id="pit_room", state="disarmed"),
        "TakeItems": dict(character_id="pc-2", from_id="pc-1", item_ids=("tinder_box",), coins={"gp": 3}),
        "SetPartyColumns": dict(columns=2),
        "DamageMember": dict(character_id="pc-1", amount=4, element="fire"),
        "HealMember": dict(character_id="pc-1", amount=3),
        "SetMemberCondition": dict(character_id="pc-1", condition="paralysed", rounds=6),
        "ClearMemberCondition": dict(character_id="pc-1", condition="paralysed"),
        "SetHiddenState": dict(dungeon_id="delve", level_number=1, feature_id="flagstone", found=True),
        "IncrementFlag": dict(key="crypt.skeletons_destroyed", by=2),
        "ApplyHazard": dict(character_ids=("pc-1", "pc-2"), effect=dict(damage_dice="1d6"), text="A dart flies."),
        "LiftModifier": dict(character_ids=("pc-1",), modifier_id="idol_curse"),
        "RollFlag": dict(key="crypt.rumour", expression="1d3"),
        "ResolveArea": dict(dungeon_id="delve", level_number=1, area_id="room_a"),
        "GrantValuable": dict(character_id="pc-1", kind="gem", name="Black pearl", value_gp=100),
        "SetGroupMorale": dict(group_id="group-0001", score=8),
        "WakeMember": dict(character_id="pc-1", target_id="pc-3"),
        "UseFeature": dict(feature_id="lever"),
        "ReadyItem": dict(character_id="pc-1", item_id="short_bow"),
        "GrantControl": dict(member_id="character-0004", character_id="character-0001"),
        "RevokeControl": dict(member_id="character-0004"),
        "SetRetainer": dict(member_id="character-0004", employer_id="character-0001", loyalty=8, wage_cp_per_day=200),
        "MakePlayerCharacter": dict(member_id="character-0004"),
        "SeekRetainers": dict(),
        "OfferRetainer": dict(
            character_id="pc-1", applicant_id="applicant-0001", wage_cp_per_day=100, treasure_share_pct=50
        ),
        "SetReputation": dict(character_id="character-0001", reputation=-1),
        "SetHiringIllWill": dict(ill_will=True),
        "CheckLoyalty": dict(member_id="character-0004", modifier=-1),
        "JoinParty": dict(character_ref="guide"),
        "LeaveParty": dict(character_ref="guide"),
        "TakeControl": dict(character_id="pc-1", member_id="character-0004"),
        "HoldUntilEncounterEnds": dict(command=LeaveParty(character_ref="guide", source="trigger:the-bridge")),
        "SettleRetainers": dict(bonuses=(dict(member_id="character-0004", bonus_cp=500),)),
        "DismissRetainer": dict(member_id="character-0004"),
        "PromoteRetainer": dict(member_id="character-0004"),
        "LeaveBehind": dict(character_id="character-0004"),
        "Rejoin": dict(character_id="character-0004"),
        "CarryOn": dict(character_ids=("character-0004",)),
        "RollRecruit": dict(),
        "EnrolRecruit": dict(
            name="Ysolde",
            class_id="magic_user",
            alignment="neutral",
            adjustment=dict(lowered={"wis": 2}, raised={"int": 1}),
            starting_spell_ids=("sleep",),
            extra_languages=("elvish",),
        ),
        "ChooseClass": dict(character_id="character-0004", class_id="magic_user", spell_ids=("sleep",)),
    }
    return command_class(**samples[command_class.__name__])


class TestDiscriminator:
    def test_every_command_declares_a_unique_command_type(self):
        types = [command_class.model_fields["command_type"].default for command_class in ALL_COMMAND_CLASSES]
        assert len(set(types)) == len(types)
        assert all(isinstance(value, str) and value for value in types)

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_round_trip_through_json(self, command_class):
        command = sample_command(command_class)
        payload = json.loads(json.dumps(command.model_dump(mode="json")))
        parsed = parse_command(payload)
        assert parsed == command
        assert type(parsed) is command_class

    def test_unknown_command_type_is_skippable(self):
        assert parse_command({"command_type": "cast_wish"}) is None

    def test_known_type_with_malformed_payload_raises(self):
        with pytest.raises(ContentValidationError):
            parse_command({"command_type": "move_party", "direction": "up"})

    def test_unknown_fields_tolerated(self):
        payload = MoveParty(direction=Direction.NORTH).model_dump(mode="json")
        payload["field_from_the_future"] = 7
        assert parse_command(payload) == MoveParty(direction=Direction.NORTH)


class TestModes:
    def test_every_command_declares_modes(self):
        for command_class in ALL_COMMAND_CLASSES:
            assert command_class.allowed_modes, command_class.__name__

    def test_a_tactical_ruleset_accepts_a_field_on_the_way_to_the_grid(self):
        assert SetBattlefield.allowed_modes_under(Ruleset()) == SetBattlefield.allowed_modes
        assert SetBattlefield.allowed_modes_under(Ruleset(combat_mode="tactical")) == _OPEN_ENCOUNTER

    def test_referee_commands_are_legal_everywhere_but_the_carve_outs(self):
        for command_class in ALL_COMMAND_CLASSES:
            command_type = command_class.model_fields["command_type"].default
            if command_type not in REFEREE_COMMANDS:
                continue
            withheld = REFEREE_CARVE_OUTS.get(command_type, frozenset())
            legal = frozenset(SessionMode) - withheld - {SessionMode.RETURNING}
            assert command_class.allowed_modes == legal, command_class.__name__

    def test_battle_round_is_battle_only(self):
        assert ResolveBattleRound.allowed_modes == frozenset({SessionMode.BATTLE})

    def test_the_tactical_play_commands_are_tactical_only(self):
        for name in ("DeclareTacticalRound", "MoveCombatant", "EndTacticalTurn", "TakeTacticalAction"):
            command_class = next(cls for cls in ALL_COMMAND_CLASSES if cls.__name__ == name)
            assert command_class.allowed_modes == frozenset({SessionMode.TACTICAL}), name

    def test_learn_spell_is_a_field_command(self):
        learn_spell = next(cls for cls in ALL_COMMAND_CLASSES if cls.__name__ == "LearnSpell")
        assert learn_spell.allowed_modes == _BETWEEN_ENCOUNTERS

    def test_turn_undead_is_encounter_only(self):
        # The one aggressive act with a pre-battle procedure of its own (pinned):
        # in battle it is a declaration kind, and exploration has no candidates.
        turn_undead = next(cls for cls in ALL_COMMAND_CLASSES if cls.__name__ == "TurnUndead")
        assert turn_undead.allowed_modes == frozenset({SessionMode.ENCOUNTER})


class TestConsequenceCensus:
    """The authored-consequence sub-union against the referee census it draws from."""

    def test_every_consequence_is_a_referee_command(self):
        types = {cls.model_fields["command_type"].default for cls in CONSEQUENCE_COMMAND_CLASSES}
        assert types <= REFEREE_COMMANDS

    def test_the_exclusions_are_the_lifecycle_family_identify_item_and_roll_dice(self):
        # `end_encounter` is a referee command outside all three exclusions, so the spec
        # puts it on the consequence surface and it's absent from this set.
        types = {cls.model_fields["command_type"].default for cls in CONSEQUENCE_COMMAND_CLASSES}
        assert REFEREE_COMMANDS - types == {
            # The interpreter's own vocabulary: it marks, journals, annotates, and
            # advances quest state on the author's behalf.
            "mark_trigger_fired",
            "add_journal_entry",
            "record_note",
            "activate_quest",
            "reveal_objective",
            "complete_objective",
            "complete_quest",
            "fail_quest",
            # Session-scoped instance ids no document can know.
            "identify_item",
            # A draw no authored construct reads.
            "roll_dice",
            # A whole character, which no adventure document carries.
            "add_member",
            # A player's character leaving play is the game's decision, not the adventure's.
            "remove_member",
            # A judgment about what one member carries now, which no document written before play can make.
            "set_carrying_treasure",
            # A referee's ruling on one member's state, which no document written before play can make.
            "set_member_condition",
            "clear_member_condition",
            # An encounter group's id, which the session assigns when the encounter opens.
            "set_group_morale",
            # A map of one fight, which only the referee running that fight can draw.
            "set_battlefield",
            # A member's session id, which no document written before play can know, and a ruling about who
            # gives that member's orders or what kind of member they are.
            "grant_control",
            "revoke_control",
            "set_retainer",
            "make_player_character",
            # A member's session id, and a ruling about what the town thinks of that member or of the party, which
            # no document written before play can make.
            "set_reputation",
            "set_hiring_ill_will",
            # What the interpreter sends for an authored command that has to wait for a fight to end.
            "hold_until_encounter_ends",
            # What the session writes at the end of a rest of several days.
            "conclude_rest",
        }

    def test_the_consequence_classes_are_a_subset_of_the_command_census(self):
        assert set(CONSEQUENCE_COMMAND_CLASSES) <= set(ALL_COMMAND_CLASSES)
        names = [cls.__name__ for cls in CONSEQUENCE_COMMAND_CLASSES]
        assert len(set(names)) == len(names)

    def test_the_character_addressing_consequences_are_the_selector_sites(self):
        # Two sites enumerate these classes by hand and must grow together when they do:
        # `Interpreter._expand` (which turns a party selector into concrete commands)
        # and `_validate_consequence` in adventure.py (which rejects a literal id). A new
        # consequence class carrying `character_id` that skipped both would silently
        # take a selector string as a character id.
        addressing = {cls.__name__ for cls in CONSEQUENCE_COMMAND_CLASSES if "character_id" in cls.model_fields}
        assert addressing == {
            "GrantItem",
            "GrantCoins",
            "AwardXP",
            "RemoveItem",
            "RemoveCoins",
            "DamageMember",
            "HealMember",
            "GrantValuable",
        }

    def test_the_union_members_are_the_census_in_order(self):
        # The union is spelled out for the type checker; this is the tripwire that
        # keeps the two spellings the same list.
        from typing import get_args

        union, _field = get_args(ConsequenceCommand)
        assert get_args(union) == CONSEQUENCE_COMMAND_CLASSES


class TestSpawnMonstersValidation:
    def test_exactly_one_count_form(self):
        with pytest.raises(ValueError):
            SpawnMonsters(template_id="goblin", distance_feet=60)
        with pytest.raises(ValueError):
            SpawnMonsters(template_id="goblin", count_dice="2d4", count_fixed=3, distance_feet=60)

    def test_count_dice_must_parse(self):
        with pytest.raises(ValidationError):
            SpawnMonsters(template_id="goblin", count_dice="lots", distance_feet=60)


class TestCommandResult:
    def test_rejected_results_carry_rejections_and_no_events(self):
        result = CommandResult(accepted=False, rejections=(Rejection(code="session.command.wrong_mode"),))
        assert not result.accepted
        assert result.events == ()

    def test_frozen(self):
        result = CommandResult(accepted=True)
        with pytest.raises(ValueError):
            result.accepted = False


def test_the_temple_price_list_and_the_purchase_command_name_the_same_services():
    """`HEALING_SERVICES` and `PurchaseHealing.service` are one closed set stated twice; this keeps them equal."""
    from typing import get_args

    from osrlib.crawl.commands import PurchaseHealing
    from osrlib.crawl.exploration import HEALING_SERVICES

    assert set(get_args(PurchaseHealing.model_fields["service"].annotation)) == set(HEALING_SERVICES)


@pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
def test_no_command_redeclares_a_field_of_the_base_class(command_class):
    """A field named as one of `Command`'s own takes its place, as `HealMember.source` did in 2.18.0 (#549)."""
    for name, field in Command.model_fields.items():
        if name == "command_type":
            continue
        assert command_class.model_fields[name].annotation == field.annotation, name
        assert command_class.model_fields[name].default == field.default, name
