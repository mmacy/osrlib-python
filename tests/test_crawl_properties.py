"""Property tests: the fuzz contract, spatial invariants, and the leak test."""

import json

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from crawl_fixtures import (
    QUEST_COMPLETION,
    QUEST_ID,
    QUEST_OFFER,
    build_adventure,
    build_fetch_quest,
    build_gated_adventure,
    build_party,
    build_portcullis_adventure,
    says_loyalty,
)
from osrlib.core.abilities import AbilityAdjustment, AbilityScore
from osrlib.core.character import Character
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import SaveCategory
from osrlib.core.effects import ActiveCondition, Condition, ModifierSpec
from osrlib.core.events import Visibility
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, SaveSpec
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    ActivateQuest,
    AdvanceTime,
    BattleDeclaration,
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    Evade,
    GrantItem,
    JoinParty,
    LeaveParty,
    LightSource,
    MoveCombatant,
    MoveParty,
    PlaceParty,
    Rest,
    RetainerBonus,
    SessionMode,
    SetBattlefield,
    SetDoorState,
    SetFlag,
    SetMemberCondition,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    Wait,
)
from osrlib.crawl.dungeon import Direction, LastingModifier, PartyLocation, TransitionSpec, TrapEffect, edge_key
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.region import HexDirection
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import TownEnteredPattern
from osrlib.crawl.views import EdgeView, EncounterGroupView, MapFeatureView, PlayerView
from osrlib.persistence import load_game, save_game, session_state
from test_tactical_properties import segment_squares

# "character-0005" is the id the first member an `AddMember` adds gets, so the fuzz can
# address a member who joined during play.
CHARACTER_IDS = [
    "character-0001",
    "character-0002",
    "character-0003",
    "character-0004",
    "character-0099",
    "character-0005",
]
# The ids the first applicants a `SeekRetainers` finds get, and one nobody for hire has.
APPLICANT_IDS = ["applicant-0001", "applicant-0002", "applicant-0003", "applicant-0004", "applicant-0099"]
ITEM_IDS = [
    "torch",
    "sword",
    "rations_standard",
    "waterskin",
    "iron_spikes",
    "gemstone_of_wishing",
    # The gated warren's bundled items: the fuzz must be able to grant, carry,
    # give, and drop what its doors and stairs ask for.
    "brass_key",
    "toll_token",
    # The planted magic instances (see plant_magic_items): the fuzz must be able
    # to equip, use, and drop them.
    "magic-item-9001",
    "magic-item-9002",
    "magic-item-9003",
]
DIRECTIONS = list(Direction)

VIGIL_ID = "the-vigil"
VIGIL_NAME = "A Vigil Nobody Asked For"
QUEST_GUIDANCE = "Steer the table toward the barrow road."
LEVEL_GUIDANCE = "Play the delve as a place somebody else already stripped."


def leaky_quest_adventure():
    """The shared delve with two quests: the fetch quest, and one the fuzz cannot reach.

    The fuzz's `quest_id` strategy samples the fetch quest's id alone, so the vigil
    can never leave `inactive`, which is what makes "an inactive quest never reaches
    the player view" a pin rather than a coincidence.
    """
    fetch = build_fetch_quest(
        narrative=NarrativeBlock(offer=QUEST_OFFER, completion=QUEST_COMPLETION, guidance=QUEST_GUIDANCE)
    )
    vigil = QuestSpec(
        id=VIGIL_ID,
        name=VIGIL_NAME,
        activation=TriggerClause(pattern=TownEnteredPattern()),
        objectives=(ObjectiveSpec(id="keep-watch", when=TriggerClause(pattern=TownEnteredPattern())),),
    )
    adventure = build_adventure()
    # A level that steers a narrator: authored data the engine reads nowhere and the
    # player view must never carry, whatever the fuzz walks over.
    delve = adventure.dungeons[0]
    levels = (delve.levels[0].model_copy(update={"guidance": LEVEL_GUIDANCE}), *delve.levels[1:])
    dungeons = (delve.model_copy(update={"levels": levels}),)
    return adventure.model_copy(update={"quests": (fetch, vigil), "dungeons": dungeons})


FUZZ_CHARACTERS = (
    CharacterSpec(id="fuzz-guide", name="Brenna", class_id="thief", level=2, appears_as="fighter"),
    CharacterSpec(
        id="fuzz-captive",
        name="Orla",
        class_id="magic_user",
        level=3,
        hit_points=9,
        item_ids=("dagger", "rations_standard"),
        xp_share_pct=0,
    ),
)
"""The people the fuzz can put in the party with `JoinParty` and take out with `LeaveParty`: one the session
generates whole and gives the class kit, and one with stated hit points and gear. The ids appear nowhere else, so a
player view that contains one has leaked the author's id."""

FUZZ_CURSE = LastingModifier(
    id="fuzz-curse",
    label="The hag's curse",
    modifiers=(ModifierSpec(kind="attack_bonus", value=-20), ModifierSpec(kind="damage_bonus", value=-20)),
    duration_unit=TimeUnit.TURN,
    duration_amount=2,
)
"""A modifier the fuzz lays and lifts. Its id, like a character's, must never reach the player view."""

_FUZZ_FALL = TransitionSpec(
    kind="chute",
    position=(0, 0),
    to_dungeon_id="delve",
    to_level_number=1,
    to_position=(1, 0),
    to_facing=Direction.EAST,
)
HAZARD_EFFECTS = (
    TrapEffect(kills=True, poison=True, save=SaveSpec(category=SaveCategory.DEATH)),
    TrapEffect(
        damage_dice="1d4",
        save=SaveSpec(category=SaveCategory.SPELLS, on_save="half"),
        condition=Condition.BLIND,
        condition_duration_dice="1d6",
        condition_duration_unit=TimeUnit.TURN,
        modifier=FUZZ_CURSE,
    ),
    TrapEffect(modifier=FUZZ_CURSE),
    TrapEffect(transition=_FUZZ_FALL, fall_feet=10),
    TrapEffect(transition=_FUZZ_FALL.model_copy(update={"to_level_number": 9})),
)
"""The effects the fuzz strikes members with: a killing poison, one with every other part, a curse alone, a fall that
moves the party, and one that leads to no level."""


def with_characters(adventure):
    """The adventure with `FUZZ_CHARACTERS` to join, so the fuzz reaches a party with companions in it."""
    return adventure.model_copy(update={"characters": FUZZ_CHARACTERS})


def plant_magic_items(session) -> None:
    """Give the first member unidentified magic items the fuzz can reach."""
    from osrlib.core.items import MagicItemInstance

    member = session.party.members[0]
    member.inventory.items.append(
        MagicItemInstance(instance_id="magic-item-9001", template_id="armour_plus_1", base_item_id="chainmail")
    )
    member.inventory.items.append(
        MagicItemInstance(instance_id="magic-item-9002", template_id="potion_of_giant_strength")
    )
    member.inventory.items.append(
        MagicItemInstance(
            instance_id="magic-item-9003",
            template_id="wand_of_fire_balls",
            charges_remaining=7,
            state={"secret": 1},
        )
    )


PENDING_COMMANDS: frozenset[str] = frozenset()
"""Command classes whose handler isn't built yet.

The fuzz leaves them out, because a stub handler raises. Their own tests fuzz them under
an xfail marker by passing `include_pending=True`.
"""

RECRUIT_SHAPES = ("fresh", "fresh", "with_id", "dead", "with_magic")
"""The characters the fuzz offers `AddMember`: mostly fresh ones, plus one shape for each refusal.

"fresh" is listed twice so the accepted path is the likelier draw.
"""


def recruit(shape: str) -> Character:
    """Build a level 1 fighter in one of the `RECRUIT_SHAPES`."""
    from osrlib.core.effects import ActiveCondition, Condition
    from osrlib.core.items import Inventory, MagicItemInstance

    character = Character(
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
    if shape == "with_id":
        character.id = "character-0002"
    elif shape == "dead":
        character.conditions = (ActiveCondition(condition=Condition.DEAD),)
    elif shape == "with_magic":
        character.inventory = Inventory(
            items=[MagicItemInstance(instance_id="magic-item-0001", template_id="potion_of_healing")]
        )
    return character


def command_strategy(*, include_pending: bool = False):
    """Schema-valid commands with plausible-to-nonsense field values.

    Args:
        include_pending: Whether to draw the classes in `PENDING_COMMANDS` too.
    """
    samples = []
    for command_class in ALL_COMMAND_CLASSES:
        name = command_class.__name__
        if name in PENDING_COMMANDS and not include_pending:
            continue
        if name == "AddMember":
            samples.append(st.builds(command_class, character=st.sampled_from(RECRUIT_SHAPES).map(recruit)))
            continue
        if name == "RemoveMember":
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    give_to=st.sampled_from([None, None, *CHARACTER_IDS]),
                )
            )
            continue
        if name in ("GrantControl", "RevokeControl", "MakePlayerCharacter"):
            # The ids reach a member, the four the fixture seats, and one no party holds, so the fuzz drives every
            # kind of member and controller through each command.
            fields = {"member_id": st.sampled_from(CHARACTER_IDS)}
            if name == "GrantControl":
                fields["character_id"] = st.sampled_from(CHARACTER_IDS)
            samples.append(st.builds(command_class, **fields))
            continue
        if name == "ApplyHazard":
            # Every part a trap's effect can have, a move that lands on the grid and off it, and a modifier one more
            # hazard replaces, on one member or two.
            samples.append(
                st.builds(
                    command_class,
                    character_ids=st.lists(st.sampled_from(CHARACTER_IDS), min_size=1, max_size=2, unique=True).map(
                        tuple
                    ),
                    effect=st.sampled_from(HAZARD_EFFECTS),
                    text=st.sampled_from(["", "A dart flies."]),
                )
            )
            continue
        if name == "LiftModifier":
            samples.append(
                st.builds(
                    command_class,
                    character_ids=st.sampled_from(CHARACTER_IDS).map(lambda member_id: (member_id,)),
                    modifier_id=st.sampled_from([FUZZ_CURSE.id, "x"]),
                )
            )
            continue
        if name == "OfferRetainer":
            # The ids reach the applicants of the first searches and one nobody for hire has, and the terms run from
            # an insult to a generous offer, so the fuzz reaches every refusal and every answer.
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    applicant_id=st.sampled_from(APPLICANT_IDS),
                    wage_cp_per_day=st.sampled_from([0, 100, 200, 400]),
                    treasure_share_pct=st.sampled_from([0, 50, 100]),
                )
            )
            continue
        if name == "SetReputation":
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    reputation=st.sampled_from([-2, -1, 0]),
                )
            )
            continue
        if name == "ChooseClass":
            # Every adventuring class, the normal human's own class, a demihuman class, and an id that names none, with
            # no spell book, a magic-user's book, and a book of the wrong size, so the fuzz reaches every refusal.
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    class_id=st.sampled_from(["cleric", "fighter", "magic_user", "thief", "normal_human", "elf", "x"]),
                    spell_ids=st.sampled_from([(), ("sleep",), ("sleep", "light")]),
                )
            )
            continue
        if name in ("LeaveBehind", "Rejoin"):
            samples.append(st.builds(command_class, character_id=st.sampled_from(CHARACTER_IDS)))
            continue
        if name == "CarryOn":
            named = st.lists(st.sampled_from(CHARACTER_IDS), min_size=1, max_size=2, unique=True).map(tuple)
            samples.append(st.builds(command_class, character_ids=named))
            continue
        if name == "EnrolRecruit":
            # Classes with and without a spell book and with requirements, one that names none, and legal and illegal
            # choices, so the fuzz enrols members and reaches every kind of refusal.
            samples.append(
                st.builds(
                    command_class,
                    name=st.sampled_from(["Ysolde", "Brisa"]),
                    class_id=st.sampled_from(["fighter", "thief", "magic_user", "elf", "normal_human", "x"]),
                    alignment=st.sampled_from(["lawful", "chaotic"]),
                    adjustment=st.sampled_from([None, None, AbilityAdjustment(lowered={"wis": 2}, raised={"str": 1})]),
                    starting_spell_ids=st.sampled_from([(), ("sleep",), ("light",)]),
                    extra_languages=st.sampled_from([(), (), ("elvish",), ("common",)]),
                )
            )
            continue
        if name == "SetHiringIllWill":
            samples.append(st.builds(command_class, ill_will=st.booleans()))
            continue
        if name == "CheckLoyalty":
            # A check on each kind of member, with a modifier at each end so some checks always pass and some
            # always fail, and the fuzz reaches a desertion and a departure.
            samples.append(
                st.builds(
                    command_class,
                    member_id=st.sampled_from(CHARACTER_IDS),
                    modifier=st.sampled_from([-12, 0, 12]),
                )
            )
            continue
        if name == "HoldUntilEncounterEnds":
            # The held command names a character to join or leave, one of `FUZZ_CHARACTERS` or nobody, or brings the
            # party home, and carries a trigger's stamp or none, so the fuzz holds commands that run, that the session
            # drops, and that a wipe drops.
            ref = st.sampled_from(["fuzz-guide", "fuzz-captive", "nobody"])
            stamp = st.sampled_from([None, "trigger:lever-east"])
            held = st.one_of(
                st.builds(JoinParty, character_ref=ref, source=stamp),
                st.builds(LeaveParty, character_ref=ref, source=stamp),
                st.builds(
                    PlaceParty,
                    location=st.just(PartyLocation(kind="town")),
                    ends_expedition=st.just(True),
                    source=stamp,
                ),
            )
            samples.append(st.builds(command_class, command=held))
            continue
        if name == "Rest":
            hidden = st.booleans()
            samples.append(
                st.one_of(
                    st.builds(command_class, kind=st.sampled_from(["turn", "night"]), hidden=hidden),
                    st.builds(command_class, kind=st.just("day"), hidden=hidden, days=st.sampled_from([1, 2, 5, 28])),
                )
            )
            continue
        if name == "Travel":
            samples.append(st.builds(command_class, direction=st.sampled_from(HexDirection), forced=st.booleans()))
            continue
        if name == "Wait":
            samples.append(st.builds(command_class, until_pursuit_ends=st.booleans()))
            continue
        if name == "ConcludeRest":
            samples.append(
                st.builds(
                    command_class,
                    reason=st.sampled_from(["completed", "death", "food"]),
                    days=st.integers(min_value=0, max_value=2),
                    days_asked=st.integers(min_value=2, max_value=28),
                    rounds_total=st.integers(min_value=0, max_value=10_000),
                )
            )
            continue
        if name in ("DismissRetainer", "PromoteRetainer"):
            samples.append(st.builds(command_class, member_id=st.sampled_from(CHARACTER_IDS)))
            continue
        if name == "SettleRetainers":
            # The bonuses reach a retainer, a player character, an id no party holds, and the same retainer twice,
            # and run from a copper piece to more than a party carries, so the fuzz reaches every refusal.
            bonus = st.builds(
                RetainerBonus,
                member_id=st.sampled_from(CHARACTER_IDS),
                bonus_cp=st.sampled_from([1, 100, 5_000, 10_000_000]),
            )
            samples.append(st.builds(command_class, bonuses=st.lists(bonus, max_size=3).map(tuple)))
            continue
        if name == "SetRetainer":
            samples.append(
                st.builds(
                    command_class,
                    member_id=st.sampled_from(CHARACTER_IDS),
                    employer_id=st.sampled_from([None, *CHARACTER_IDS]),
                    loyalty=st.sampled_from([None, 2, 7, 12]),
                    wage_cp_per_day=st.sampled_from([None, 0, 100, 1_000]),
                    treasure_share_pct=st.sampled_from([None, 0, 50, 100]),
                    xp_share_pct=st.sampled_from([None, 0, 50, 100]),
                    owed_cp=st.sampled_from([None, 0, 250]),
                    deserting=st.sampled_from([None, False, True]),
                )
            )
            continue
        if name in ("PlaceParty",):
            samples.append(
                st.builds(
                    command_class,
                    location=st.sampled_from(
                        [
                            PartyLocation(kind="town"),
                            PartyLocation(
                                kind="dungeon", dungeon_id="delve", level_number=1, position=(0, 0), facing="east"
                            ),
                            PartyLocation(
                                kind="dungeon", dungeon_id="delve", level_number=2, position=(2, 0), facing="south"
                            ),
                            PartyLocation(
                                kind="dungeon", dungeon_id="warren", level_number=1, position=(3, 0), facing="east"
                            ),
                            PartyLocation(
                                kind="dungeon", dungeon_id="warren", level_number=2, position=(0, 0), facing="east"
                            ),
                        ]
                    ),
                )
            )
            continue
        if name == "ResolveArea":
            # Keyed areas, an area with no keyed encounter, and an id that names no area, on known and unknown levels.
            samples.append(
                st.builds(
                    command_class,
                    dungeon_id=st.sampled_from(["delve", "warren", "keep"]),
                    level_number=st.integers(min_value=1, max_value=2),
                    area_id=st.sampled_from(["room_a", "crypt", "pit_room", "nowhere"]),
                )
            )
            continue
        if name == "SetTrapState":
            # Room traps by area and treasure traps by cache, with ids that name no trap and no area or feature,
            # so the fuzz reaches every state change and every refusal.
            trap_names = st.one_of(
                st.builds(dict, area_id=st.sampled_from(["pit_room", "room_a", "vault", "nowhere"])),
                st.builds(dict, feature_id=st.sampled_from(["chest", "niche", "vault", "nowhere"])),
            )
            samples.append(
                st.builds(
                    lambda names, cls=command_class, **fields: cls(**names, **fields),
                    trap_names,
                    dungeon_id=st.sampled_from(["delve", "warren", "keep"]),
                    level_number=st.integers(min_value=1, max_value=2),
                    state=st.sampled_from(["armed", "disarmed", "sprung"]),
                )
            )
            continue
        if name == "RemoveCoins":
            # Named coins and a price by value, so the fuzz reaches the change path and both refusals.
            samples.append(
                st.one_of(
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        coins=st.builds(Coins, gp=st.integers(min_value=0, max_value=50)),
                    ),
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        value_cp=st.integers(min_value=1, max_value=6_000),
                    ),
                )
            )
            continue
        if name == "DamageMember":
            samples.append(
                st.one_of(
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        amount=st.integers(min_value=1, max_value=12),
                        element=st.sampled_from([None, "fire", "acid"]),
                        destructive=st.booleans(),
                    ),
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        amount_dice=st.sampled_from(["1d6", "2d4-3", "1d10"]),
                    ),
                )
            )
            continue
        if name == "HealMember":
            samples.append(
                st.one_of(
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        amount=st.integers(min_value=1, max_value=12),
                        source=st.sampled_from(["magical", "natural"]),
                    ),
                    st.builds(command_class, character_id=st.sampled_from(CHARACTER_IDS), amount_dice=st.just("1d6+1")),
                )
            )
            continue
        if name == "GrantCoins":
            samples.append(
                st.one_of(
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        coins=st.builds(Coins, gp=st.integers(min_value=0, max_value=50)),
                    ),
                    st.builds(
                        command_class,
                        character_id=st.sampled_from(CHARACTER_IDS),
                        coins_dice=st.sampled_from(["1d6x10", "3d6", "1d4-2"]),
                        denomination=st.sampled_from(["cp", "gp", "pp"]),
                    ),
                )
            )
            continue
        if name == "GrantValuable":
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    kind=st.sampled_from(["gem", "jewellery"]),
                    name=st.sampled_from(["", "Black pearl"]),
                    value_gp=st.sampled_from([None, 0, 100]),
                    weight_coins=st.sampled_from([None, 0, 900]),
                )
            )
            continue
        if name in ("SetMemberCondition", "ClearMemberCondition"):
            conditions = st.sampled_from(["paralysed", "asleep", "petrified", "invisible", "weakened", "diseased"])
            extra = {"rounds": st.sampled_from([None, 1, 3])} if name == "SetMemberCondition" else {}
            samples.append(
                st.builds(command_class, character_id=st.sampled_from(CHARACTER_IDS), condition=conditions, **extra)
            )
            continue
        if name == "SetHiddenState":
            # Caches by id and transitions by cell, with ids and cells that name nothing hidden, so the fuzz reaches
            # every refusal.
            hidden_names = st.one_of(
                st.builds(dict, feature_id=st.sampled_from(["chest", "niche", "vault", "nowhere"])),
                st.builds(
                    dict,
                    x=st.integers(min_value=-1, max_value=4),
                    y=st.integers(min_value=-1, max_value=2),
                    side=st.one_of(st.none(), st.sampled_from(DIRECTIONS)),
                ),
            )
            samples.append(
                st.builds(
                    lambda names, cls=command_class, **fields: cls(**names, **fields),
                    hidden_names,
                    dungeon_id=st.sampled_from(["delve", "warren", "keep"]),
                    level_number=st.integers(min_value=1, max_value=2),
                    found=st.booleans(),
                )
            )
            continue
        if name == "SellTreasure":
            samples.append(
                st.builds(
                    command_class,
                    item_ids=st.lists(st.sampled_from(["valuable-0001", "torch"]), min_size=1, max_size=2).map(tuple),
                )
            )
            continue
        if name == "SpawnNpcParty":
            samples.append(
                st.builds(
                    command_class,
                    party_kind=st.sampled_from(["basic", "expert"]),
                    count_dice=st.sampled_from([None, "1d3"]),
                    distance_feet=st.integers(min_value=0, max_value=90),
                )
            )
            continue
        if name == "SpawnMonsters":
            samples.append(
                st.builds(
                    command_class,
                    template_id=st.sampled_from(["goblin", "skeleton", "gazebo"]),
                    count_fixed=st.integers(min_value=1, max_value=3),
                    distance_feet=st.integers(min_value=0, max_value=90),
                )
            )
            continue
        if name == "SetGroupMorale":
            samples.append(
                st.builds(
                    command_class,
                    group_id=st.sampled_from(["group-0001", "group-0002", "group-9999"]),
                    score=st.sampled_from([None, 2, 7, 12]),
                )
            )
            continue
        if name == "MoveCombatant":
            square = st.tuples(st.integers(min_value=-1, max_value=12), st.integers(min_value=-1, max_value=4))
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from(CHARACTER_IDS),
                    path=st.lists(square, min_size=1, max_size=6).map(tuple),
                    exit=st.sampled_from([None, "0,0:west", "0,1:west", "nowhere"]),
                )
            )
            continue
        if name == "DeclareTacticalRound":
            declaration = st.builds(
                TacticalDeclaration,
                character_id=st.sampled_from(CHARACTER_IDS),
                move=st.sampled_from([None, "fighting_withdrawal", "retreat"]),
            )
            samples.append(st.builds(command_class, declarations=st.lists(declaration, max_size=2).map(tuple)))
            continue
        if name == "TakeTacticalAction":
            action = st.builds(
                TacticalAction,
                character_id=st.sampled_from(CHARACTER_IDS),
                action=st.sampled_from(["attack", "hide", "hold", "open_door", "close_door"]),
                targets=st.sampled_from([(), ("monster-0001",), ("monster-0002",), ("monster-0001", "monster-0002")]),
                weapon_id=st.sampled_from([None, "sword", "short_bow"]),
                back_stab=st.booleans(),
                door_side=st.sampled_from([None, *Direction]),
            )
            samples.append(st.builds(command_class, action=action))
            continue
        if name == "EndTacticalTurn":
            samples.append(
                st.builds(
                    command_class,
                    character_id=st.sampled_from([None, *CHARACTER_IDS]),
                    delay=st.booleans(),
                )
            )
            continue
        if name == "SetBattlefield":
            samples.append(
                st.builds(
                    command_class,
                    battlefield=st.builds(
                        Battlefield,
                        width=st.integers(min_value=2, max_value=8),
                        height=st.integers(min_value=1, max_value=3),
                    ),
                    party_anchor=st.tuples(
                        st.integers(min_value=0, max_value=8), st.integers(min_value=0, max_value=3)
                    ),
                    monster_anchor=st.tuples(
                        st.integers(min_value=0, max_value=8), st.integers(min_value=0, max_value=3)
                    ),
                )
            )
            continue
        if name == "ResolveBattleRound":
            declaration = st.builds(
                BattleDeclaration,
                character_id=st.sampled_from(CHARACTER_IDS),
                action=st.sampled_from(
                    ["attack", "cast", "turn_undead", "move", "use_item", "give_item", "hold", "wake", "ready_item"]
                ),
                target_group_id=st.sampled_from([None, "group-0001", "group-9999"]),
                weapon_id=st.sampled_from([None, "sword", "crossbow"]),
                spell_id=st.sampled_from([None, "sleep", "fire_ball"]),
                spell_mode=st.sampled_from([None, "hd_budget", "damage"]),
                move=st.sampled_from([None, "close", "fighting_withdrawal", "retreat"]),
                item_id=st.sampled_from([None, "holy_water", "sword", "shield"]),
                targets=st.sampled_from([(), ("character-0002",), ("character-9999",)]),
                back_stab=st.booleans(),
            )
            samples.append(st.builds(command_class, declarations=st.tuples(declaration)))
            continue
        fields = {}
        for field_name, field in command_class.model_fields.items():
            if field_name == "command_type":
                continue
            annotation = str(field.annotation)
            if field_name in ("character_id", "recipient_id", "from_id") or (
                field_name == "target_id" and command_class.__name__ == "WakeMember"
            ):
                fields[field_name] = st.sampled_from(CHARACTER_IDS)
            elif field_name in ("item_id",):
                fields[field_name] = st.sampled_from(ITEM_IDS)
            elif field_name in ("item_ids",):
                fields[field_name] = st.lists(st.sampled_from(ITEM_IDS), min_size=1, max_size=2).map(tuple)
            elif field_name in ("order",):
                fields[field_name] = st.permutations(CHARACTER_IDS[:4]).map(tuple)
            elif field_name in ("direction", "facing"):
                fields[field_name] = st.sampled_from(DIRECTIONS)
            elif field_name == "coins" and command_class.__name__ == "ExchangeCoins":
                # An exchange of no coins fails validation, so the empty pile is filtered out.
                fields[field_name] = st.builds(
                    Coins,
                    **{
                        denomination: st.integers(min_value=0, max_value=30)
                        for denomination in "pp gp ep sp cp".split()
                    },
                ).filter(lambda coins: coins.total_coins > 0)
            elif field_name == "coins":
                fields[field_name] = st.builds(Coins, gp=st.integers(min_value=0, max_value=50))
            elif field_name == "into":
                fields[field_name] = st.sampled_from(["pp", "gp", "ep", "sp", "cp", "fewest"])
            elif field_name == "carrying":
                fields[field_name] = st.booleans()
            elif field_name in ("feature_id", "dungeon_id", "spell_id", "template_id", "key"):
                fields[field_name] = st.sampled_from(
                    [
                        "delve",
                        "warren",
                        "keep",
                        "chest",
                        "niche",
                        "vault",
                        "pile",
                        "sleep",
                        "goblin",
                        "lever",
                        "keep.lever",
                    ]
                )
            elif field_name == "service":
                fields[field_name] = st.sampled_from(["cure_light_wounds", "remove_curse", "raise_dead"])
            elif field_name == "kind" and "secret_doors" in annotation:
                fields[field_name] = st.sampled_from(["secret_doors", "room_traps", "construction"])
            elif field_name == "kind":
                fields[field_name] = st.sampled_from(["turn", "night", "day"])
            elif field_name == "drop":
                fields[field_name] = st.sampled_from(["none", "treasure", "food"])
            elif field_name == "mode":
                fields[field_name] = st.sampled_from(["hd_budget", "damage", "illuminate"])
            elif field_name == "value":
                # "pulled" is the value an authored trigger watches for, so the fuzz
                # reaches the firing path as well as the flag store.
                fields[field_name] = st.sampled_from([True, 7, "open", "pulled"])
            elif field_name == "character_ref":
                # The ids of `FUZZ_CHARACTERS`, and one no adventure defines. An adventure without the characters
                # refuses all three.
                fields[field_name] = st.sampled_from(["fuzz-guide", "fuzz-guide", "fuzz-captive", "nobody"])
            elif field_name == "member_id":
                fields[field_name] = st.sampled_from(CHARACTER_IDS)
            elif field_name == "quest_id":
                # Quest ids are a closed domain, so the fuzz drives the authored id
                # of the quest fixture (see test_quests.py) and an id no document
                # holds: the guards must reject both kinds without raising.
                fields[field_name] = st.sampled_from(["the-idol", "the-idol", "no-such-quest"])
            elif field_name == "objective_id":
                fields[field_name] = st.sampled_from(["recover-idol", "return-home", "no-such-objective"])
            elif field_name == "trigger_id":
                # "lever-east" is listed twice on purpose: the doubled weight makes a
                # re-mark of an already-marked trigger likely within a short sequence.
                fields[field_name] = st.sampled_from(["lever-east", "lever-east", "idol-lifted", "no-such-trigger"])
            elif field_name == "text":
                # Journal beats reach the player view verbatim, so these strings must
                # avoid every substring the leak tests below search the view blob for.
                fields[field_name] = st.sampled_from(
                    ["The lever grinds.", "A consequence was dropped.", "Nothing at all happens."]
                )
            elif field_name == "source":
                # The stamp the trigger and quest layers put on the commands they
                # issue: the fuzz drives both stamped and unstamped shapes.
                fields[field_name] = st.sampled_from([None, "trigger:lever-east", "quest:the_idol"])
            elif field_name == "amount" or field_name == "n":
                fields[field_name] = st.integers(min_value=0, max_value=100)
            elif field_name == "quantity":
                fields[field_name] = st.integers(min_value=1, max_value=6)
            elif field_name == "unit":
                fields[field_name] = st.sampled_from(["round", "turn"])
            elif field_name in ("x", "y", "level_number"):
                fields[field_name] = st.integers(min_value=0 if field_name != "level_number" else 1, max_value=4)
            elif field_name in ("open", "wedged", "discovered", "unlocked"):
                fields[field_name] = st.sampled_from([None, True, False])
            elif field_name in ("reversed", "resolve_area"):
                fields[field_name] = st.booleans()
            elif field_name == "outcome":
                fields[field_name] = st.sampled_from(["parley", "departed"])
            elif field_name in ("targets", "selections"):
                fields[field_name] = st.just(())
            elif field_name == "count_dice":
                fields[field_name] = st.just(None)
            elif field_name == "count_fixed":
                fields[field_name] = st.just(1)
            elif field_name == "distance_feet":
                fields[field_name] = st.integers(min_value=0, max_value=60)
            elif field_name == "expression":
                fields[field_name] = st.sampled_from(["1d6", "2d6", "3d6+1", "1d20", "1d4-1", "2d6×10", "d%"])
            else:
                fields[field_name] = st.just(field.default) if not field.is_required() else st.none()
        samples.append(st.builds(command_class, **fields))
    return st.one_of(samples)


FUZZ_RULESETS = (
    Ruleset(),
    Ruleset(combat_mode="tactical"),
    Ruleset(combat_mode="tactical", tactical_side_turns="combatants"),
    Ruleset(combat_mode="tactical", individual_initiative=True),
    Ruleset(combat_mode="tactical", companion_control="player"),
)
"""The rulesets the fuzz draws from: the abstract battle first, and then the grid under each turn ordering and with a
companion who joins run by a player. Every ruleset after the first is tactical, and the tactical tests rely on it."""

COMPANION_FUZZ_RULESETS = (*FUZZ_RULESETS, Ruleset(companion_control="player"))
"""`FUZZ_RULESETS` and the abstract battle with a companion who joins run by a player, for the tests whose adventure
has characters to join."""


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
    ruleset=st.sampled_from(COMPANION_FUZZ_RULESETS),
)
def test_fuzzed_command_sequences_never_raise_and_hold_the_invariants(seed, commands, ruleset):
    """The spec's fuzz contract: schema-valid commands reject, never throw, in an abstract battle and on the grid.

    A refused command costs nothing: the whole session state, the random number streams and the clock among it, is
    what it was before the command.
    """
    from osrlib.persistence import session_state

    session = GameSession.new(build_party(), with_characters(build_adventure()), seed=seed, ruleset=ruleset)
    plant_magic_items(session)
    last_rounds = session.clock.rounds
    for command in commands:
        before = session_state(session)
        result = session.execute(command)  # must never raise
        if not result.accepted:
            assert session_state(session) == before, (command.command_type, result.rejections)
        # The clock never decreases.
        assert session.clock.rounds >= last_rounds
        last_rounds = session.clock.rounds
        # The party never occupies a wall or an out-of-bounds cell.
        location = session.dungeon_state.location
        if location.kind == "dungeon":
            level = session.adventure.dungeon(location.dungeon_id).level(location.level_number)
            assert level.in_bounds(location.position)


LONG_REST_FOOD = 60
"""The rations the fuzz packs for a long rest, enough for the four members to rest a fortnight."""


def exploring_with_food(seed: int, ruleset: Ruleset, wandering_chance: int) -> GameSession:
    """The party at the way in to the delve with food and water, so a rest of several days is accepted.

    With a `wandering_chance` of 0, nothing interrupts a rest that is the party's next command.
    """
    adventure = with_characters(build_adventure(wandering_chance))
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset)
    plant_magic_items(session)
    for item_id, quantity in (("rations_iron", LONG_REST_FOOD), ("waterskin", 1)):
        assert session.execute(GrantItem(character_id="character-0003", item_id=item_id, quantity=quantity)).accepted
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    return session


def in_a_chase(seed: int, ruleset: Ruleset, wandering_chance: int) -> GameSession:
    """The party in flight from orcs that run as fast as it does, so a wait until the pursuit ends is accepted."""
    session = exploring_with_food(seed, ruleset, wandering_chance)
    orcs = SpawnMonsters(
        template_id="orc", count_fixed=3, distance_feet=60, stance=ReactionResult.HOSTILE, aware=True, party_aware=True
    )
    assert session.execute(orcs).accepted
    assert session.execute(Evade()).accepted
    assert session.encounter is not None and session.encounter.pursuit is not None
    return session


LONG_COMMANDS = {
    "rest": (
        exploring_with_food,
        st.builds(Rest, kind=st.just("day"), days=st.integers(min_value=2, max_value=28), hidden=st.booleans()),
        Rest(kind="day", days=2),
    ),
    "wait": (in_a_chase, st.just(Wait(until_pursuit_ends=True)), Wait(until_pursuit_ends=True)),
}
"""Each long command: the setup in which the session accepts it, the commands to draw from, and the one the explicit
example runs."""


@pytest.mark.slow
@pytest.mark.parametrize("kind", LONG_COMMANDS)
def test_fuzzed_commands_around_a_long_one_hold_the_invariants(kind):
    """A few commands, a long rest or a long wait, and a few more: nothing raises, and a refusal changes nothing.

    The mixed fuzz draws long commands too, but the session refuses nearly all of them, because few sequences lead to
    a chase or a stocked camp. This one starts there.

    When the long command comes first and no monsters wander, nothing can refuse it or cut it to one step, so every
    such example has to run several steps, and the explicit example is always one of them. The test therefore fails if
    the setup stops reaching long commands, whatever Hypothesis draws. In the other examples, the commands before the
    long one or a wandering monster can stop it, so they assert only the invariants.
    """
    setup, long_commands, shortest = LONG_COMMANDS[kind]

    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(
        seed=st.integers(min_value=0, max_value=2**32),
        before=st.lists(command_strategy(), max_size=2),
        long_command=long_commands,
        after=st.lists(command_strategy(), max_size=4),
        ruleset=st.sampled_from(COMPANION_FUZZ_RULESETS),
        wandering_chance=st.sampled_from([0, 1]),
    )
    @example(seed=0, before=[], long_command=shortest, after=[], ruleset=Ruleset(), wandering_chance=0)
    def play(seed, before, long_command, after, ruleset, wandering_chance):
        session = setup(seed, ruleset, wandering_chance)
        for command in (*before, long_command, *after):
            state, rounds, logged = session_state(session), session.clock.rounds, len(session.command_log)
            result = session.execute(command)  # must never raise
            if not result.accepted:
                assert session_state(session) == state, (command.command_type, result.rejections)
            if command is long_command and not before and wandering_chance == 0:
                steps = [entry for entry in session.command_log[logged:] if isinstance(entry, type(long_command))]
                assert result.accepted and len(steps) > 1, (ruleset, result.rejections, steps)
            assert session.clock.rounds >= rounds
            streams = session.streams.export_states()
            session.view(Visibility.PLAYER)
            session.view(Visibility.REFEREE)
            assert session.streams.export_states() == streams
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

    play()


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
)
def test_gated_content_only_ever_rejects_and_never_leaks_its_wiring(seed, commands):
    """The fuzz contract over authored gates: doors and stairs that want something."""
    session = GameSession.new(build_party(), build_gated_adventure(), seed=seed)
    session.execute(GrantItem(character_id="character-0001", item_id="brass_key"))
    for command in commands:
        session.execute(command)  # must never raise
    blob = session.view(Visibility.PLAYER).model_dump_json()
    # A gate's wiring serializes under the `"requires"` key. The bare word also appears in the rejection code
    # `exploration.action.requires_light`, which the view's attempt rejections carry, so the check looks for the key.
    for wiring in ('"requires"', "condition_type", "has_item", "guidance", "sentinel", "ferryman"):
        assert wiring not in blob


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
)
def test_triggered_content_never_raises_and_never_leaks_its_wiring(seed, commands):
    """The fuzz contract with the interpreter registered: a keep whose door answers a lever.

    The interpreter reacts to whatever the fuzz produces by issuing its own commands,
    so this drives the firing path, the drop-and-note path, and the cascade bound
    together (none of which may raise) and then reads the player view, which must
    show the journal beats and none of the wiring behind them.
    """
    from osrlib.crawl.interpreter import Interpreter

    session = GameSession.new(build_party(), build_portcullis_adventure(), seed=seed)
    session.register_listener(Interpreter(session))
    # The prologue guarantees one real firing before the fuzz starts; what the fuzz
    # then does to a keep with its portcullis up is the point.
    session.execute(EnterDungeon(dungeon_id="keep"))
    session.execute(SetFlag(key="keep.lever", value="pulled"))
    assert session.fired_triggers == ["portcullis-rises"]
    for command in commands:
        session.execute(command)  # must never raise
    assert session.listener_state == {Interpreter.key: {}}, "the interpreter holds nothing, whatever it saw"
    blob = session.view(Visibility.PLAYER).model_dump_json()
    for wiring in (
        "pattern_type",
        "consequences",
        "fired_triggers",
        "portcullis-rises",
        "guard-ambush",
        "Chain rattles",  # the fired beat is the referee's line
        '"requires"',  # the key, because `exploration.action.requires_light` is a rejection code the view carries
        "condition_type",
        "guidance",
    ):
        assert wiring not in blob, wiring


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=12),
    ruleset=st.sampled_from(COMPANION_FUZZ_RULESETS),
)
def test_randomly_driven_sessions_save_and_load_round_trip(seed, commands, ruleset):
    from osrlib.persistence import load_game, save_game, session_state

    session = GameSession.new(build_party(), with_characters(build_adventure()), seed=seed, ruleset=ruleset)
    for command in commands:
        session.execute(command)
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)


GROUP_VIEW_KEYS = {
    "id",
    "label",
    "label_plural",
    "family_id",
    "categories",
    "intro",
    "count",
    "distance_feet",
    "visible_conditions",
    "condition_counts",
    "fled",
    "fleeing",
    "pursuing",
    "members",
    "member_distance_feet",
    "front_rank",
    "lit",
    "seen_by",
    "approaching",
    "waiting_or_unseen",
}
"""Every key a monster group may have in the player view. A new key is a decision about what the players see."""


def test_the_group_view_has_exactly_the_reviewed_keys():
    # The property test below reaches an encounter in only some of its examples, so this pins the model directly: a
    # field added to the group view fails here on every run until it is added to the reviewed set.
    assert set(EncounterGroupView.model_fields) == GROUP_VIEW_KEYS


EDGE_VIEW_KEYS = {
    "kind",
    "door_open",
    "door_wedged",
    "door_stuck",
    "door_locked",
    "door_held",
    "door_wizard_locked",
    "trap_state",
    "listen_rejections",
    "pick_lock_rejections",
}
"""Every key an edge may have in the player view. A new key is a decision about what the players see."""

MAP_FEATURE_VIEW_KEYS = {
    "id",
    "kind",
    "description",
    "cell",
    "area_id",
    "trap_state",
    "emptied",
    "guarded",
    "inspect_rejections",
    "remove_trap_rejections",
    "use_label",
    "use_rejections",
    "uses",
}
"""Every key a map feature may have in the player view. A new key is a decision about what the players see."""

TACTICAL_VIEW_KEYS = {
    "width",
    "height",
    "origin",
    "phase",
    "seen",
    "blocked",
    "walls",
    "exits",
    "combatants",
    "waiting",
    "monster_entry",
    "left",
    "round_open",
    "acting",
    "session_played",
    "movement_left",
    "casting",
    "npc_casting",
    "disrupted",
    "declarations",
    "delayed",
    "round",
    "order",
    "side_acting",
    "doors",
    "effects",
    "bodies",
}


PLAYER_VIEW_KEYS = {
    "expedition_open",
    "expedition_members",
    "award_survivors",
    "victory_pending",
    "fallen_members",
    "party_fallen",
    "adventure_name",
    "adventure_description",
    "town_name",
    "town_description",
    "town_services",
    "town_offered_services",
    "town_service_kinds",
    "town_features",
    "town_sell_rejections",
    "town_healing_prices",
    "town_healing_rejections",
    "town_healing_caster_levels",
    "town_healing_mode_rejections",
    "town_healing_mode_names",
    "town_healing_funds_gp",
    "town_applicants",
    "town_offer_rejections",
    "town_seek_retainers_rejections",
    "town_retainer_search_fee_gp",
    "town_hiring_ill_will",
    "town_settle_rejections",
    "town_settle_funds_cp",
    "town_dismiss_rejections",
    "promote_rejections",
    "town_leave_behind_rejections",
    "town_rejoin_rejections",
    "town_recruit",
    "town_roll_recruit_rejections",
    "town_enrol_recruit_rejections",
    "town_enter_dungeon_rejections",
    "class_choice_rejections",
    "party",
    "companions",
    "away",
    "location",
    "clock_rounds",
    "mode",
    "explored",
    "dungeons",
    "can_travel_to_town",
    "features_here",
    "door_targets",
    "search_rejections",
    "piles",
    "effects",
    "spell_names",
    "reversed_spell_names",
    "spell_levels",
    "spell_ranges",
    "reversed_spell_ranges",
    "spell_range_texts",
    "reversed_spell_range_texts",
    "spell_modes",
    "reversed_spell_modes",
    "item_names",
    "item_names_plural",
    "valuable_names",
    "valuable_phrases",
    "fatigued",
    "exhausted",
    "deprivation",
    "journal",
    "quests",
    "encounter",
    "supplies",
    "take_items_rejections",
    "party_columns",
    "party_columns_rejections",
    "rank_width",
    "hour",
    "daytime",
    "party_light",
    "start_hour",
    "rests",
    "travel",
    "wake_member_rejections",
    "marching_order",
}
"""Every top-level key of the player view. A new key is a decision about what the players see."""


def test_the_edge_feature_and_player_views_have_exactly_the_reviewed_keys():
    assert set(EdgeView.model_fields) == EDGE_VIEW_KEYS
    assert set(MapFeatureView.model_fields) == MAP_FEATURE_VIEW_KEYS
    assert set(PlayerView.model_fields) == PLAYER_VIEW_KEYS


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=10**12, max_value=2**64),
    commands=st.lists(command_strategy(), min_size=1, max_size=15),
    ruleset=st.sampled_from(COMPANION_FUZZ_RULESETS),
)
def test_the_player_view_never_leaks(seed, commands, ruleset):
    """The leak property test: fuzzed sessions, not one fixture (pinned)."""
    session = GameSession.new(build_party(), with_characters(leaky_quest_adventure()), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    # The fetch quest is activated up front so a quest projection is certainly in the
    # blob below, whatever the fuzz then does to it; the vigil is authored and never
    # activated, because the fuzz's quest ids reach only the fetch quest.
    session.execute(ActivateQuest(quest_id=QUEST_ID))
    # Unidentified magic items ride along under ids the fuzz never uses (the
    # 8000s, because ITEM_IDS carries only the 9000s), so these must stay masked
    # whatever the command sequence does.
    from osrlib.core.items import MagicItemInstance

    member = session.party.members[0]
    member.inventory.items.append(
        MagicItemInstance(instance_id="magic-item-8001", template_id="potion_of_giant_strength")
    )
    member.inventory.items.append(
        MagicItemInstance(
            instance_id="magic-item-8002",
            template_id="wand_of_fire_balls",
            charges_remaining=7,
            state={"secret": 1},
        )
    )
    for command in commands:
        session.execute(command)
    view = session.view(Visibility.PLAYER)
    blob = view.model_dump_json()
    # Unidentified items mask behind category display names: no true ids, no
    # charges, no per-item state, no sentience, and no hoard not yet found.
    assert "potion_of_giant_strength" not in blob
    assert "wand_of_fire_balls" not in blob
    assert "charges" not in blob
    assert "sensory_powers" not in blob and "drains_remaining" not in blob and '"secret"' not in blob
    assert "cache-" not in blob
    # The seed lives only in the save (13+ digit seeds can't collide with content).
    assert str(seed) not in blob
    # Session flags are referee-only: the view carries no flag store at all.
    parsed_view = json.loads(blob)
    assert "flags" not in parsed_view
    # A retainer's loyalty score is the referee's, whatever the fuzz made of the party's records.
    assert not says_loyalty(blob)
    # The ids an author gives the adventure's characters are the author's, whoever joined.
    assert "fuzz-guide" not in blob and "fuzz-captive" not in blob
    assert FUZZ_CURSE.id not in blob, "the players see a lasting modifier by its label and its handle"
    # A companion the referee controls has the reduced form and no sheet, and everyone else has a sheet.
    hidden = {record.member_id for record in session.party.companions if record.controller_id is None}
    assert {companion.id for companion in view.companions} == hidden
    assert [member.id for member in view.party] == [
        member.id for member in session.party.members if member.id not in hidden
    ]
    assert {effect.character_id for effect in view.effects if effect.kind != "light"}.isdisjoint(hidden)
    # Unexplored geometry, trap specs, and secret doors stay hidden: every
    # projected cell is either walked (`explored`) or persisted map memory
    # (`seen`: the live light reveal is folded into it after every accepted
    # command, so nothing the view shows escapes the two sets).
    mapped = {
        (dungeon_level, tuple(cell))
        for source in (session.dungeon_state.explored, session.dungeon_state.seen)
        for dungeon_level, cells in source.items()
        for cell in cells
    }
    parsed = json.loads(blob)
    for level_view in parsed["explored"]:
        key = f"{level_view['dungeon_id']}:{level_view['level_number']}"
        for cell in level_view["cells"]:
            assert (key, tuple(cell)) in mapped
    assert "TrapSpec" not in blob and "trap_ref" not in blob
    # Monster internals: no HP fields beyond the party's own.
    if parsed.get("encounter"):
        for group in parsed["encounter"]["groups"]:
            assert set(group) == GROUP_VIEW_KEYS
            assert all(set(member) == {"id", "status", "helpless", "conditions"} for member in group["members"])
        # The fuzzed commands here almost never open a tactical battle, so the property below checks its view.
        assert parsed["encounter"]["tactical"] is None or session.mode.value == "tactical"
    # Referee-visibility outcomes never appear (views carry no events at all).
    assert "exploration.detection.rolled" not in blob
    # Gate wiring is content wiring, and content wiring is the game's secret: the
    # edge projection carries kind and door state only, never the condition that
    # guards the door, its narrative block, or the guidance inside it. `"requires"` is checked as a key, because the
    # rejection code `exploration.action.requires_light` in the attempt rejections contains the bare word.
    for wiring in ('"requires"', "condition_type", "has_item", "guidance", "refusal"):
        assert wiring not in blob
    # The view carries chosen beats as flat strings (a quest's offer under
    # `narrative`, nothing else) and never a narrative block: no field name of one
    # is ever a key here.
    for block_field in ('"refusal"', '"success"', '"fired"', '"offer"', '"progress"', '"completion"', '"guidance"'):
        assert block_field not in blob
    # Quest wiring is the game's secret exactly as trigger wiring is: no clause, no
    # pattern, no reward, and no quest the party has not been given. (A clause dump
    # always carries `pattern_type`, and a condition dump `condition_type` above, so
    # the bare `conditions` key (which a member's own sheet owns) needs no pin.)
    for wiring in ("pattern_type", "reveal_when", "activation", "rewards", "concludes_adventure", "award_xp"):
        assert wiring not in blob
    assert VIGIL_ID not in blob and VIGIL_NAME not in blob, "an inactive quest is not the party's business"
    assert QUEST_COMPLETION not in json.dumps(parsed["quests"]), (
        "the quest list carries the offer beat alone; the completion beat's home is the journal"
    )
    assert QUEST_GUIDANCE not in blob, "steering for a narrator is never shown to the table"
    assert LEVEL_GUIDANCE not in blob, "a level's ambient guidance is referee-side by construction"
    # Only active and failed quests, only revealed objectives, whatever the fuzz did to the block.
    assert {entry["id"]: entry["status"] for entry in parsed["quests"]} == {
        quest_id: state.status for quest_id, state in session.quests.items() if state.status in ("active", "failed")
    }
    for quest_view in parsed["quests"]:
        state = session.quests[quest_view["id"]]
        assert [entry["id"] for entry in quest_view["objectives"]] == [
            objective_id for objective_id, objective in state.objectives.items() if objective.revealed
        ]
    # The attempt rejections answer only for the party's cell: the doors on its sides and the caches the feature
    # commands accept there. A door's lock is hidden until someone tries it, so `not_locked` appears only on a door
    # the party has unlocked or has learned has no lock.
    assert set(parsed) == PLAYER_VIEW_KEYS
    location = session.dungeon_state.location
    party_edges = (
        {edge_key(location.position, direction) for direction in Direction} if location.position is not None else set()
    )
    for level_view in parsed["explored"]:
        here = (level_view["dungeon_id"], level_view["level_number"]) == (location.dungeon_id, location.level_number)
        for key_text, edge in level_view["edges"].items():
            assert set(edge) == EDGE_VIEW_KEYS
            if edge["listen_rejections"] or edge["pick_lock_rejections"]:
                assert here and key_text in party_edges and edge["kind"] == "door", key_text
            for rejections in edge["pick_lock_rejections"].values():
                if any(rejection["code"] == "exploration.lock.not_locked" for rejection in rejections):
                    door_ref = f"{level_view['dungeon_id']}:{level_view['level_number']}:{key_text}"
                    door = session.dungeon_state.doors[door_ref]
                    assert door.unlocked or door.known_not_locked or (door.open and door.opened_by_party), door_ref
        for feature_view in level_view["features"]:
            assert set(feature_view) == MAP_FEATURE_VIEW_KEYS
            if feature_view["inspect_rejections"] or feature_view["remove_trap_rejections"]:
                assert here and feature_view["id"] in parsed["features_here"]
    if parsed["search_rejections"]:
        assert parsed["mode"] == "exploring"


def test_odometer_never_drifts_from_the_closed_form():
    """Ping-pong movement: turns and odometer match the closed-form arithmetic."""
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=3)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        result = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in result.events):
            break
    start_turns = session.clock.turns
    threshold = 3 * 120
    accrued = 0
    turns = 0
    explored: set = {(0, 0)}
    position = (0, 0)
    for step in range(150):
        direction = Direction.EAST if position == (0, 0) else Direction.WEST
        target = (1, 0) if direction is Direction.EAST else (0, 0)
        result = session.execute(MoveParty(direction=direction))
        assert result.accepted
        accrued += 10 if target in explored else 30
        explored.add(target)
        if accrued >= threshold:
            accrued = 0
            turns += 1
        position = target
        assert session.odometer_thirds == accrued, f"drift at step {step}"
    assert session.clock.turns - start_turns == turns


@settings(max_examples=50, deadline=None)
@given(
    gp=st.integers(min_value=0, max_value=500),
    gems=st.integers(min_value=0, max_value=5),
    jewellery=st.integers(min_value=0, max_value=3),
    potions=st.integers(min_value=0, max_value=3),
    scrolls=st.integers(min_value=0, max_value=2),
    wands=st.integers(min_value=0, max_value=2),
    rod=st.booleans(),
    staff=st.booleans(),
    ring=st.booleans(),
    bag=st.booleans(),
    sword=st.booleans(),
    armour=st.booleans(),
)
def test_weights_match_the_closed_form_with_valuables_and_magic_items_aboard(
    gp, gems, jewellery, potions, scrolls, wands, rod, staff, ring, bag, sword, armour
):
    """The plan's closed form: treasure weight is purse + valuables + the five
    priced magic categories (all of it in an identified bag, which weighs the smaller of it and 600), and
    enchanted arms weigh as equipment: base weight, armour halved."""
    from osrlib.core.items import (
        CoinPurse,
        Inventory,
        MagicItemInstance,
        ValuableInstance,
        equipment_weight_coins,
        treasure_weight_coins,
    )

    inventory = Inventory(purse=CoinPurse(gp=gp))
    counter = iter(range(1, 100))

    def add(template_id: str, **kwargs) -> None:
        inventory.items.append(
            MagicItemInstance(instance_id=f"magic-item-{next(counter):04d}", template_id=template_id, **kwargs)
        )

    for index in range(gems):
        inventory.valuables.append(
            ValuableInstance(instance_id=f"valuable-g{index}", kind="gem", value_gp=50, weight_coins=1)
        )
    for index in range(jewellery):
        inventory.valuables.append(
            ValuableInstance(instance_id=f"valuable-j{index}", kind="jewellery", value_gp=300, weight_coins=10)
        )
    for _ in range(potions):
        add("potion_of_healing")
    for _ in range(scrolls):
        add("scroll_of_protection_from_undead")
    for _ in range(wands):
        add("wand_of_fire_balls")
    if rod:
        add("rod_of_cancellation")
    if staff:
        add("staff_of_healing")
    if ring:
        add("ring_of_protection")
    if bag:
        add("bag_of_holding", identified=True)
    if sword:
        add("sword_plus_1", base_item_id="sword")
    if armour:
        add("armour_plus_1", base_item_id="chainmail")

    # The TreasureWeight rows, hard-coded: potion 10, scroll 1, wand 10, rod 20,
    # staff 40; rings weigh zero; the bag's printed loaded weight is 600, and the
    # largest loose total here is far under its 10,000-coin capacity.
    loose = (
        gp
        + gems * 1
        + jewellery * 10
        + potions * 10
        + scrolls * 1
        + wands * 10
        + (20 if rod else 0)
        + (40 if staff else 0)
    )
    expected_treasure = min(loose, 600) if bag else loose
    assert treasure_weight_coins(inventory) == expected_treasure
    # Sword 60 as printed; chainmail 400 halved to 200 per RAW.
    assert equipment_weight_coins(inventory) == (60 if sword else 0) + (200 if armour else 0)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    ops=st.lists(st.tuples(st.sampled_from(["grant", "drop"]), st.integers(min_value=0, max_value=300)), max_size=8),
)
# The falsifying example from issue 718: six grants that, all on one member, passed the 1,600-coin maximum load.
@example(seed=0, ops=[("grant", 1), ("grant", 300), ("grant", 300), ("grant", 300), ("grant", 300), ("grant", 300)])
def test_the_valuation_delta_never_awards_negative(seed, ops):
    """Whatever gets granted and abandoned, the award clamps at zero and XP never falls."""
    from osrlib.crawl.commands import DropItems, GrantCoins, TravelToTown

    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed)
    member = session.party.members[0]
    # A pre-departure purse the party can abandon below its snapshot.
    session.execute(GrantCoins(character_id=member.id, coins=Coins(gp=100)))
    session.execute(EnterDungeon(dungeon_id="delve"))
    before = [m.xp for m in session.party.members]
    # Grants go to the party in turn, so no one carries enough to be overloaded (the most coins any member holds
    # here is far under the 1,600-coin maximum load) and `TravelToTown` stays acceptable. Drops come out of the
    # first member's purse, the one with the pre-departure gold, so the party still ends below its snapshot.
    grants = 0
    for op, amount in ops:
        if op == "grant":
            recipient = session.party.members[grants % len(session.party.members)]
            grants += 1
            session.execute(GrantCoins(character_id=recipient.id, coins=Coins(gp=amount)))
        else:
            session.execute(DropItems(character_id=member.id, item_ids=(), coins=Coins(gp=amount)))
    result = session.execute(TravelToTown())
    assert result.accepted
    for event in result.events:
        if event.code == "session.xp.adventure_award":
            assert event.treasure_xp >= 0
            assert event.monster_xp >= 0
            assert event.share >= 0
    assert all(m.xp >= b for m, b in zip(session.party.members, before, strict=True))


TACTICAL_FIELD = Battlefield(width=12, height=4, blocked=((6, 0), (6, 1)), exits=("0,1:west", "0,2:west"))
"""A room 60' by 20' with a pillar in its middle and a way out on its west side."""

MEMBER_IDS = tuple(f"character-000{number}" for number in range(1, 5))


ARMED = {
    "character-0001": ("two_handed_sword",),
    "character-0002": ("short_sword",),
    "character-0003": ("sling", "sling_stones"),
    "character-0004": ("dagger",),
}
"""What each member wields in an armed tactical fuzz battle."""


TACTICAL_FOES = ("goblin", "white_dragon", "basilisk", "troll", "npc")
"""The foes of a fuzzed tactical battle: goblins, a dragon, a gazer, a regenerating monster, or an NPC band."""


def tactical_battle_session(
    seed: int,
    ruleset: Ruleset,
    supplied: bool,
    invisible: bool,
    doors: bool = False,
    armed: bool = False,
    foes: str = "goblin",
) -> GameSession:
    """A lit party in a tactical battle with two of `foes`, on a supplied field or one built from the map.

    With `doors` set, and no supplied field, the battle is fought in the loop of `test_tactical_doors`, whose field has
    a door between two of its cells and a door exit. With `armed` set, the members wield weapons, two of them missile
    weapons, and the fighter a slow one. With `foes` of `"npc"`, the battle is against a basic band of three NPC
    adventurers, whose casters hold *fire ball* and *magic missile* and whose first member carries a potion of
    healing.
    """
    from test_tactical_doors import loop_adventure

    doors = doors and not supplied
    adventure = loop_adventure() if doors else build_adventure(wandering_chance=0)
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt" if doors else "delve"))
    if armed:
        for member_id, items in ARMED.items():
            for item_id in items:
                session.execute(
                    GrantItem(character_id=member_id, item_id=item_id, quantity=20 if item_id == "sling_stones" else 1)
                )
                if item_id != "sling_stones":
                    session.execute(EquipItem(character_id=member_id, item_id=item_id))
    # The magic-user carries the light in an armed party, since a two-handed sword leaves the fighter no hand free.
    bearer = "character-0004" if armed else "character-0001"
    session.execute(GrantItem(character_id=bearer, item_id="torch", quantity=6))
    session.execute(GrantItem(character_id=bearer, item_id="tinder_box"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id=bearer, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    # The casters hold spells of each targeting kind, and the members carry a device, a scroll, a potion, and oil.
    session.party.members[3].memorized_spells = [
        MemorizedSpell(spell_id=spell_id)
        for spell_id in ("sleep", "fire_ball", "lightning_bolt", "web", "charm_person")
    ]
    session.party.members[2].memorized_spells = [MemorizedSpell(spell_id="cure_light_wounds")]
    session.party.members[3].inventory.items.extend(
        [
            MagicItemInstance(
                instance_id="magic-item-9001", template_id="wand_of_cold", identified=True, charges_remaining=3
            ),
            MagicItemInstance(
                instance_id="magic-item-9002",
                template_id="spell_scroll_1",
                identified=True,
                state={"spell_list": "magic_user", "spells": ("sleep",)},
            ),
        ]
    )
    session.party.members[1].inventory.items.append(
        MagicItemInstance(instance_id="magic-item-9003", template_id="potion_of_healing", identified=True)
    )
    session.execute(GrantItem(character_id="character-0002", item_id="oil_flask", quantity=2))
    session.execute(GrantItem(character_id="character-0003", item_id="mirror"))
    if foes == "npc":
        from osrlib.crawl import _treasure

        band, _, _ = _treasure._field_npc_party(session, "basic", 3)
        goblins = list(band.members)
        label = encounter_module._group_labels(session, goblins)[0]
        for npc in goblins:
            if npc.class_id in ("magic_user", "elf"):
                npc.level = 5
                npc.memorized_spells = (MemorizedSpell(spell_id="fire_ball"), MemorizedSpell(spell_id="magic_missile"))
        goblins[0].inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9201", template_id="potion_of_healing", identified=True)
        )
    else:
        label = foes
        goblins = session.spawn(foes, 2)
    if invisible:
        goblins[0].conditions = (
            *goblins[0].conditions,
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100"),
        )
    encounter_module.start_encounter(
        session,
        groups=[(label, goblins)],
        kind="spawned",
        distance_feet=150 if doors else 40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    if supplied:
        session.execute(SetBattlefield(battlefield=TACTICAL_FIELD, party_anchor=(2, 1), monster_anchor=(9, 2)))
    session.execute(EngageBattle())
    return session


_STEPS = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]


def _past(square: tuple[int, int]) -> st.SearchStrategy[tuple[int, int]]:
    """A square 1, 3, or a billion steps from `square` in one of the eight directions, often off the field."""
    return st.builds(
        lambda step, k: (square[0] + step[0] * k, square[1] + step[1] * k),
        st.sampled_from(_STEPS),
        st.sampled_from([1, 3, 10**9]),
    )


_FUZZ_SPELLS = {
    "sleep": "hd_budget",
    "fire_ball": "damage",
    "lightning_bolt": "damage",
    "web": "entangle",
    "charm_person": "charm",
    "cure_light_wounds": "heal",
}
"""The spells the fuzzed casters hold, each with its mode: a budget, a sphere, a line, a cube, a target, a touch."""


def _against_trolls(session: GameSession) -> bool:
    """Whether a regenerating monster that gets back up fights in the session's battle."""
    return any(
        getattr(getattr(session.combatant(monster_id), "template", None), "id", None) == "troll"
        for group in session.encounter.groups
        for monster_id in group.monster_ids
    )


@st.composite
def tactical_command(draw, session: GameSession):
    """A tactical command or a referee command, built from where the combatants stand now."""
    view = session.view(Visibility.PLAYER).encounter
    acting = list(view.tactical.acting) if view is not None and view.tactical is not None else []
    # The members whose turn it is are drawn as often as all the others, so their actions are played.
    member = draw(st.sampled_from([*MEMBER_IDS, "monster-0001", "character-0099", *acting * 6]))
    kind = draw(
        st.sampled_from(
            [
                "declare",
                "move",
                "move",
                "move",
                "act",
                "act",
                "act",
                "door",
                "end",
                "end",
                "damage",
                "sleep",
                "set_door",
                # The referee advances the clock, which can bring a fallen troll back to life on a taken square.
                *(["advance"] if _against_trolls(session) else []),
            ]
        )
    )
    if session.battle.grid.round is None and draw(st.integers(0, 3)):
        kind = "declare"  # most draws between rounds open one, so the actions get played
    if kind == "declare":
        moves = draw(st.lists(st.sampled_from(MEMBER_IDS), max_size=2, unique=True))
        move = draw(st.sampled_from(["fighting_withdrawal", "retreat", None]))
        weapon = draw(st.sampled_from([None, None, None, "sword", "two_handed_sword"]))
        guard = draw(st.sampled_from([None, None, "avert_eyes", "mirror"]))
        declarations = [
            TacticalDeclaration(character_id=mover, move=move, weapon_id=weapon, gaze_defense=guard) for mover in moves
        ]
        spell = draw(st.sampled_from([None, *_FUZZ_SPELLS]))
        scroll = draw(st.sampled_from([None, None, None, "magic-item-9002", "magic-item-9001"]))
        if spell is not None or scroll is not None:
            # A caster, the magic-user most often, declares a spell or a scroll, and sometimes a move or a weapon too.
            caster = draw(st.sampled_from(["character-0004", "character-0004", "character-0003", "character-0001"]))
            declarations = [declaration for declaration in declarations if declaration.character_id != caster]
            declarations.append(
                TacticalDeclaration(
                    character_id=caster,
                    spell_id=spell,
                    item_id=scroll,
                    move=draw(st.sampled_from([None, None, None, "retreat"])),
                    weapon_id=draw(st.sampled_from([None, None, None, "dagger"])),
                )
            )
        return DeclareTacticalRound(declarations=tuple(declarations))
    if kind == "act":
        monsters = [monster_id for group in session.encounter.groups for monster_id in group.monster_ids]
        squares = [(0, 0), (40, 40), *(where.square for where in session.battle.grid.positions.values())]
        squares.extend((x + dx, y + dy) for x, y in squares[2:4] for dx, dy in _STEPS[:3])
        # The field's corners and the middles of its edges, so a line's aim lands on an edge.
        field = session.battle.grid.battlefield
        (west, north), east, south = field.origin, field.origin[0] + field.width - 1, field.origin[1] + field.height - 1
        edges = [(x, y) for x in (west, (west + east) // 2, east) for y in (north, (north + south) // 2, south)]
        action = draw(
            st.sampled_from(
                [
                    "attack",
                    "attack",
                    "attack",
                    "hide",
                    "hold",
                    "cast",
                    "cast",
                    "use_item",
                    "turn_undead",
                    "give_item",
                    "wake",
                    "ready_item",
                ]
            )
        )
        here = session.battle.grid.positions.get(member)
        # A cone's aim often points past the user's own square, which goes off the field from an edge.
        aims = [st.none(), st.sampled_from(squares), st.sampled_from(edges)]
        if here is not None:
            aims.append(_past(here.square))
        spell_id, spell_mode = draw(st.sampled_from([(None, None), *_FUZZ_SPELLS.items()]))
        item_id = draw(
            st.sampled_from(
                [None, "magic-item-9001", "magic-item-9002", "magic-item-9003", "oil_flask", "sword", "dagger"]
            )
        )
        round_ = session.battle.grid.round
        declared = round_.declarations.get(member) if round_ is not None else None
        if declared is not None and (declared.spell_id or declared.item_id) and draw(st.integers(0, 3)):
            # Most of the time a declared caster casts or reads what they declared, so the casts get played.
            action = "use_item" if declared.item_id is not None else "cast"
            item_id = declared.item_id
            spell_id = declared.spell_id or "sleep"
            spell_mode = _FUZZ_SPELLS.get(spell_id, "hd_budget")
        elif member in acting and any(
            getattr(item, "instance_id", None) == "magic-item-9001" for item in session.member(member).inventory.items
        ):
            if draw(st.booleans()):
                # The bearer of the wand of cold often points its cone, so cones from the field's edges get played.
                action, item_id, spell_id, spell_mode = "use_item", "magic-item-9001", None, None
        return TakeTacticalAction(
            action=TacticalAction(
                character_id=member,
                action=action,
                targets=draw(
                    st.sampled_from(
                        [(), ("monster-9999",), *((monster,) for monster in monsters), *((m,) for m in MEMBER_IDS)]
                    )
                ),
                weapon_id=draw(st.sampled_from([None, None, "sword", "dagger", "short_bow", "two_handed_sword"])),
                back_stab=draw(st.booleans()),
                spell_id=spell_id,
                spell_mode=spell_mode,
                item_id=item_id,
                aim=(aim := draw(st.one_of(*aims))),
                # A line's `toward` often points past its aim, which goes off the field from an edge.
                toward=draw(st.one_of(st.none(), st.sampled_from(squares), _past(aim or (0, 0)))),
            )
        )
    if kind == "door":
        return TakeTacticalAction(
            action=TacticalAction(
                character_id=member,
                action=draw(st.sampled_from(["open_door", "close_door"])),
                door_side=draw(st.sampled_from([None, *Direction])),
            )
        )
    if kind == "set_door":
        # A referee opens or shuts a door of the loop, or of the delve, which the field follows.
        dungeon = session.dungeon_state.location.dungeon_id or "delve"
        x, y, direction = draw(
            st.sampled_from(
                [(5, 0, Direction.WEST), (1, 0, Direction.WEST), (2, 0, Direction.SOUTH), (4, 1, Direction.SOUTH)]
            )
        )
        return SetDoorState(dungeon_id=dungeon, level_number=1, x=x, y=y, direction=direction, open=draw(st.booleans()))
    if kind == "end":
        return EndTacticalTurn(character_id=draw(st.sampled_from([None, member])), delay=draw(st.booleans()))
    if kind == "damage":
        return DamageMember(character_id=draw(st.sampled_from(MEMBER_IDS)), amount=draw(st.integers(1, 4)))
    if kind == "advance":
        return AdvanceTime(n=draw(st.integers(1, 12)), unit=draw(st.sampled_from(["round", "round", "turn"])))
    if kind == "sleep":
        return SetMemberCondition(character_id=draw(st.sampled_from(MEMBER_IDS)), condition=Condition.ASLEEP)
    grid = session.battle.grid
    where = grid.positions.get(member)
    square = where.square if where is not None else (0, 0)
    path = [square]
    for _ in range(draw(st.integers(0, 5))):
        dx, dy = draw(st.sampled_from(_STEPS))
        path.append((path[-1][0] + dx, path[-1][1] + dy))
    exit_key = draw(st.sampled_from([None, None, None, *grid.battlefield.exits]))
    return MoveCombatant(character_id=member, path=tuple(path), exit=exit_key)


def check_tactical_view(session: GameSession) -> None:
    """The player view of a tactical battle has the reviewed keys and shows no monster the party can't see."""
    from osrlib.crawl._tactical_battle import _seen_monsters
    from osrlib.crawl._tactical_monsters import _bodies

    parsed = json.loads(session.view(Visibility.PLAYER).model_dump_json())
    tactical = parsed["encounter"]["tactical"]
    assert tactical is not None
    assert set(tactical) == TACTICAL_VIEW_KEYS
    grid = session.battle.grid
    invisible = {
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if any(held.condition is Condition.INVISIBLE for held in session.combatant(monster_id).conditions)
    }
    seen = _seen_monsters(session, grid)
    for combatant in tactical["combatants"]:
        assert set(combatant) == {"id", "group_id", "square", "facing", "side", "able", "turn_over"}
        assert combatant["side"] == ("party" if combatant["group_id"] is None else "monsters")
        assert combatant["turn_over"] is (grid.round is not None and combatant["id"] in grid.round.finished)
        if combatant["group_id"] is not None:
            # A monster is listed only while a member can see it, and an invisible one never.
            assert combatant["id"] in seen and combatant["id"] not in invisible
    listed = {combatant["id"] for combatant in tactical["combatants"]}
    assert tactical["round"] == session.battle.round
    if grid.round is None:
        assert tactical["order"] == [] and tactical["side_acting"] is None
    elif session.ruleset.individual_initiative:
        # The order names only the combatants the view lists, in the round's order.
        assert tactical["order"] == [combatant_id for combatant_id in grid.round.order if combatant_id in listed]
        assert tactical["side_acting"] is None
    else:
        assert tactical["order"] == [] and tactical["side_acting"] in ("party", "monsters", None)
        if tactical["acting"]:
            assert tactical["side_acting"] == "party"
    if tactical["seen"] is None:
        assert tactical["doors"] == [] and tactical["effects"] == []
    else:
        shown_squares = {tuple(square) for square in tactical["seen"]}
        for door in tactical["doors"]:
            assert {tuple(square) for square in door["squares"]} <= shown_squares
            for square, side in zip(door["squares"], door["sides"], strict=True):
                ref = grid.field.door_on(tuple(square), side)
                assert ref is not None and grid.field.door_is_open(ref) is door["open"]
        for effect in tactical["effects"]:
            assert {tuple(square) for square in effect["squares"]} <= shown_squares
    bodies = _bodies(session, grid)
    assert [body["id"] for body in tactical["bodies"]] == list(bodies)
    for body in tactical["bodies"]:
        # Every body on the field is listed, in the light or not, on the square where the creature fell.
        assert set(body) == {"id", "group_id", "square"}
        assert tuple(body["square"]) == bodies[body["id"]] == grid.positions[body["id"]].square
    members = {member.id for member in session.party.members}
    for caster_id in tactical["disrupted"]:
        assert caster_id in members or caster_id in seen
    told = set(grid.round.npc_casts_seen) if grid.round is not None else set()
    for cast in tactical["npc_casting"]:
        # An NPC's cast is listed only while the party sees the NPC, and only when the players heard it declared.
        assert set(cast) == {"id", "group_id", "spell_id"}
        assert cast["id"] in seen and cast["id"] in told
    assert set(tactical["declarations"]) <= members
    assert set(tactical["delayed"]) <= members
    if tactical["seen"] is None:
        assert (tactical["width"], tactical["height"]) == (grid.battlefield.width, grid.battlefield.height)
        assert tuple(tactical["origin"]) == grid.battlefield.origin
    else:
        # A derived battlefield gives no size and shows only squares of cells in the party's map memory, the squares
        # of the combatants and the bodies it lists, and the squares along the open lines of sight to them.
        assert tactical["width"] is None and tactical["height"] is None and tactical["origin"] is None
        location = session.dungeon_state.location
        key = f"{location.dungeon_id}:{location.level_number}"
        memory = {
            tuple(cell)
            for source in (session.dungeon_state.explored, session.dungeon_state.seen)
            for cell in source.get(key, ())
        }
        shown = {tuple(combatant["square"]) for combatant in (*tactical["combatants"], *tactical["bodies"])}
        squares = {tuple(square) for square in tactical["seen"]}
        lines = sight_line_squares(session, tactical)
        # Every square of an open line from a member to a listed monster or a body is seen (#783).
        assert lines <= squares
        for square in squares:
            # Squares are numbered on the level, two to a cell.
            assert grid.field.cell_of(square) == (square[0] // 2, square[1] // 2)
            assert grid.field.cell_of(square) in memory or square in shown or square in lines
        assert {tuple(square) for square in tactical["blocked"]} <= squares
        check_shown_edges(grid.battlefield, squares, tactical)


def sight_line_squares(session: GameSession, tactical: dict) -> set[tuple[int, int]]:
    """The squares along the open lines of sight from the members who can see to the view's monsters and bodies.

    The members are the living ones on the field who aren't blind. A line's squares are the ones the segment between
    the two squares' centres passes through.
    """
    from osrlib.core import tactical as kernel

    battlefield = session.battle.grid.battlefield
    members = {member.id: member for member in session.party.living_members()}
    eyes = [
        tuple(combatant["square"])
        for combatant in tactical["combatants"]
        if combatant["id"] in members
        and not any(held.condition is Condition.BLIND for held in members[combatant["id"]].conditions)
    ]
    targets = [tuple(combatant["square"]) for combatant in tactical["combatants"] if combatant["group_id"] is not None]
    targets += [tuple(body["square"]) for body in tactical["bodies"]]
    squares: set[tuple[int, int]] = set()
    for here in eyes:
        for there in targets:
            if kernel.has_line_of_sight(battlefield, here, there):
                squares.update(segment_squares(here, there))
    return squares


def check_shown_edges(battlefield, squares: set[tuple[int, int]], tactical: dict) -> None:
    """The walls and exits of a derived battlefield's view are the ones beside seen squares, in canonical keys.

    Every key names the north or west side of a square. A wall is one of the battlefield's beside a seen square, or
    the side of a seen open square where the ground ends: the square past it is off the battlefield or a blocked
    square the party hasn't seen, and the edge is no exit (#784). Every such side is listed, as a wall or as an exit.
    """
    from osrlib.core import tactical as kernel

    def sides(key: str) -> tuple[tuple[int, int], tuple[int, int]]:
        place, side = key.split(":")
        x, y = (int(part) for part in place.split(","))
        assert side in ("north", "west"), key
        return ((x, y - 1), (x, y)) if side == "north" else ((x - 1, y), (x, y))

    blocked = set(battlefield.blocked)
    walls, exits = tactical["walls"], tactical["exits"]

    def ends_at(square: tuple[int, int], beyond: tuple[int, int]) -> bool:
        if square not in squares or square in blocked:
            return False
        return not battlefield.in_bounds(beyond) or (beyond in blocked and beyond not in squares)

    for keys in (walls, exits):
        assert len(keys) == len(set(keys))
        assert all(any(square in squares for square in sides(key)) for key in keys)
    assert set(exits) == {key for key in battlefield.exits if any(square in squares for square in sides(key))}
    for key in walls:
        a, b = sides(key)
        assert key in battlefield.walls or (key not in battlefield.exits and (ends_at(a, b) or ends_at(b, a))), key
    assert {key for key in battlefield.walls if any(square in squares for square in sides(key))} <= set(walls)
    for square in squares:
        for side in (kernel.Facing.NORTH, kernel.Facing.EAST, kernel.Facing.SOUTH, kernel.Facing.WEST):
            dx, dy = side.vector
            if ends_at(square, (square[0] + dx, square[1] + dy)):
                key = kernel.edge_key(square, side)
                assert key in walls or key in exits, (square, side.value)


@pytest.mark.slow
@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    ruleset=st.sampled_from(FUZZ_RULESETS[1:]),
    supplied=st.booleans(),
    invisible=st.booleans(),
    doors=st.booleans(),
    foes=st.sampled_from(TACTICAL_FOES),
    data=st.data(),
)
def test_fuzzed_tactical_battles_show_the_players_only_what_they_see(
    seed, ruleset, supplied, invisible, doors, foes, data
):
    """Fuzzed tactical and referee commands never raise, and after each one the battle's player view keeps its keys.

    The fuzz above rarely opens a tactical battle, because a battle needs a dungeon, monsters, and an engagement in
    that order, so this starts one from a fixture and fuzzes the battle itself.
    """
    from osrlib.crawl._tactical_battle import _present
    from osrlib.crawl._tactical_doors import _field_problems
    from osrlib.persistence import load_game, save_game, session_state

    session = tactical_battle_session(seed, ruleset, supplied, invisible, doors, foes=foes)
    assert session.mode is SessionMode.TACTICAL
    for _ in range(data.draw(st.integers(1, 25))):
        if session.mode is not SessionMode.TACTICAL:
            break
        check_tactical_view(session)
        result = session.execute(data.draw(tactical_command(session)))  # must never raise
        if session.mode is SessionMode.TACTICAL:
            # The field follows the dungeon's door states after every command.
            assert _field_problems(session, session.battle.grid) == []
            # No two combatants share a square (#735).
            squares = list(_present(session, session.battle.grid).values())
            assert len(squares) == len(set(squares)), _present(session, session.battle.grid)
        if result.accepted:
            # The session's own save loads back to the same state.
            assert session_state(load_game(json.loads(json.dumps(save_game(session))))) == session_state(session)
    if session.mode is SessionMode.TACTICAL:
        check_tactical_view(session)


def test_a_cleric_turns_undead_at_an_npc_party_on_the_grid():
    """A battle the fuzz above found with this seed: the turning raised out of `execute`.

    `@example` takes no `st.data()`, so this plays the one command that raised.
    """
    session = tactical_battle_session(332580, FUZZ_RULESETS[1], False, False, foes="npc")
    session.battle.monsters_hold_rounds = 1
    assert session.execute(DeclareTacticalRound()).accepted
    cleric = MEMBER_IDS[2]
    while cleric not in (acting := session.view(Visibility.PLAYER).encounter.tactical.acting):
        assert session.execute(EndTacticalTurn(character_id=acting[0])).accepted

    result = session.execute(TakeTacticalAction(action=TacticalAction(character_id=cleric, action="turn_undead")))

    assert result.accepted, result.rejections
    assert "magic.turning.failed" in [event.code for event in result.events]
