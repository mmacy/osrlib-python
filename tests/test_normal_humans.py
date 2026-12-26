"""Tests for the normal human: the level-0 class, the experience they earn, and the class they choose.

The contract these tests state:

- The `normal_human` class compiles from the SRD's Normal Human page and the NH rows of its combat tables. Its one
  level is level 0, and it's the only built-in class whose characters may be level 0.
- A normal human fights, saves, and is put to sleep with the numbers the SRD prints for them, and counts as 1 Hit
  Die against a spell that spends a Hit Dice budget.
- A normal human gains experience as a plain member or as a retainer, and keeps all of it at level 0. Once they have
  any, `ChooseClass` makes them a 1st-level cleric, fighter, magic-user, or thief. They keep their name, scores,
  alignment, gear, and experience (up to one short of 2nd level), and their hit points rise to the new class's roll
  when that roll is higher. Gear the new class can't use goes to the pack.
- Each refusal costs nothing: no draw, no time, no change, and no `advancement` stream where there was none.
- A town names a normal human for hire at level 0, and the search keeps rolling classed applicants as before.
- Saves, loads, and replays carry a normal human before and after the choice.
"""

import json
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from companion_fixtures import PLAYER_RUN, people_session
from crawl_fixtures import _member, build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import (
    ADVANCEMENT_STREAM,
    Character,
    choose_class,
    create_character,
    party_from_document,
    party_to_document,
    validate_chosen_class,
)
from osrlib.core.classes import ClassDefinition, SavingThrows, drain_levels, level_title
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import SaveCategory, effective_hd, saving_throw
from osrlib.core.effects import Condition
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance, equip, purchase, validate_equip
from osrlib.core.npc import generate_npc_adventurer, npc_defeat_xp
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import CharacterSpec, RetainerCandidate, TownRetainers, validate_adventure
from osrlib.crawl.commands import (
    AddMember,
    AdvanceTime,
    AwardXP,
    BattleDeclaration,
    ChooseClass,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantCoins,
    GrantControl,
    GrantItem,
    IdentifyItem,
    JoinParty,
    OfferRetainer,
    ResolveBattleRound,
    RevokeControl,
    SeekRetainers,
    SetBattlefield,
    SetMemberCondition,
    SetRetainer,
    SettleRetainers,
    TacticalAction,
    TakeTacticalAction,
    TravelToTown,
    parse_command,
)
from osrlib.crawl.events import (
    ClassChosenEvent,
    MemberAddedEvent,
    RetainerHiredEvent,
    RetainerPaidEvent,
    WagePaidEvent,
    XpAwardedEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import build_player_view
from osrlib.data import load_classes, load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import SEED, engage, enter, guard_adventure, into_guardroom, quiet_adventure, stream_states
from test_casting import Harness, build_caster
from test_confused_party import confuse
from test_crawl_properties import command_strategy
from test_remove_member import die
from test_tactical_battle import PHASES, monster_ids, put

SRD = Path(__file__).parent.parent / "srd"

PIP = "character-0005"
"""The id the session gives the normal human, who marches behind the stock party."""

LEAD = "character-0001"

OPEN_CLASSES = ("cleric", "fighter", "magic_user", "thief")
"""The built-in classes a normal human can take: the four human classes."""

DEMIHUMAN_CLASSES = ("dwarf", "elf", "halfling")


# ---------------------------------------------------------------------- fixtures


def normal_human(name: str = "Pip", *, xp: int = 0, hp: int = 3, wis: int = 12) -> Character:
    """A normal human with no id, every score 12 but Wisdom, and `hp` hit points."""
    scores = {ability: 12 for ability in AbilityScore}
    scores[AbilityScore.WIS] = wis
    return Character(
        name=name,
        class_id="normal_human",
        race="human",
        level=0,
        xp=xp,
        scores=scores,
        alignment="neutral",
        max_hp=hp,
        current_hp=hp,
    )


def nh_party(*, first: bool = False, **fields) -> Party:
    """The stock party with a normal human behind them, or in front of them when `first`."""
    members = build_party().members
    pip = normal_human(**fields)
    return Party(members=[pip, *members] if first else [*members, pip])


def nh_session(adventure=None, *, seed: int = SEED, ruleset: Ruleset | None = None, **fields) -> GameSession:
    """A session in town with the stock party and Pip, a normal human, as `character-0005`."""
    session = GameSession.new(
        nh_party(**fields), adventure if adventure is not None else quiet_adventure(), seed=seed, ruleset=ruleset
    )
    assert session.member(PIP).class_id == "normal_human"
    return session


def frozen(session: GameSession) -> str:
    return json.dumps(session_state(session), sort_keys=True)


def assert_refused(session: GameSession, command, code: str | list[str], **params) -> None:
    """The command is refused with `code` alone, at no cost: no draws, no new stream, no time, no change."""
    state = frozen(session)
    streams = stream_states(session)
    if isinstance(command, ChooseClass):
        # Every refusal test starts without the stream the choice draws on, so the comparison below also proves
        # that the refusal never creates it.
        assert ADVANCEMENT_STREAM not in streams
    rounds = session.clock.rounds
    logged = len(session.command_log)
    recorded = len(session.event_log)
    result = session.execute(command)
    assert not result.accepted
    assert [rejection.code for rejection in result.rejections] == (code if isinstance(code, list) else [code])
    if params:
        assert result.rejections[0].params == params
    assert list(result.events) == []
    assert stream_states(session) == streams, "a refusal draws nothing and creates no stream"
    assert session.clock.rounds == rounds, "a refusal spends no time"
    assert len(session.command_log) == logged, "a refusal is not logged"
    assert len(session.event_log) == recorded, "a refusal records no event"
    assert frozen(session) == state, "a refusal changes nothing"


def choose(session: GameSession, class_id: str, *, member_id: str = PIP, spell_ids=()) -> ClassChosenEvent:
    result = session.execute(ChooseClass(character_id=member_id, class_id=class_id, spell_ids=spell_ids))
    assert result.accepted, result.rejections
    event = result.events[0]
    assert isinstance(event, ClassChosenEvent)
    return event


def armour_class(session: GameSession) -> int:
    (member,) = [member for member in build_player_view(session).party if member.id == PIP]
    return member.armour_class


def book_for(class_id: str) -> tuple[str, ...]:
    return ("sleep",) if class_id == "magic_user" else ()


# ---------------------------------------------------------------------- the class, against the SRD


def _stat(name: str) -> str:
    page = (SRD / "Normal_Human.md").read_text()
    match = re.search(rf"^\| {re.escape(name)} \| (.+?) \|$", page, re.MULTILINE)
    assert match is not None, name
    return match.group(1)


def _table_row(label: str, number: int) -> list[str]:
    """The cells of the `number`th row headed `label` in the SRD's Combat Tables page, without the label."""
    page = (SRD / "Combat_Tables.md").read_text()
    rows = [line for line in page.splitlines() if line.startswith(f"| {label} |")]
    return [cell.strip().strip("*") for cell in rows[number].strip("|").split("|")][1:]


class TestTheClassAgainstTheSrd:
    def test_thac0_matches_the_stat_block_and_the_attack_matrix(self):
        row = load_classes().get("normal_human").row(0)
        assert _stat("THAC0") == f"{row.thac0} [{row.attack_bonus:+d}]" == "20 [-1]"
        assert _table_row("NH", 0)[0] == "20 [-1]"

    def test_saves_match_the_stat_block_and_the_saving_throw_table(self):
        saves = load_classes().get("normal_human").row(0).saves
        assert saves == SavingThrows(death=14, wands=15, paralysis=16, breath=17, spells=18)
        assert _stat("Saving Throws") == "D14 W15 P16 B17 S18 (NH)"
        assert _table_row("NH", 1) == ["14", "15", "16", "17", "18"]

    def test_the_hit_die_is_the_d4_the_srd_rolls_for_half_a_hit_die(self):
        definition = load_classes().get("normal_human")
        assert _stat("Hit Dice") == "½ (2hp)"
        assert "½ (roll 1d4)" in (SRD / "Game_Statistics_%28Monsters%29.md").read_text()
        assert definition.hit_die == 4
        assert definition.row(0).hit_dice.die == 4
        assert definition.row(0).hit_dice.count == 1
        assert definition.row(0).hit_dice.con_applies, "osrlib's ruling: CON applies to the d4"

    def test_one_level_and_no_title_xp_table_or_prime_requisite(self):
        definition = load_classes().get("normal_human")
        assert (definition.min_level, definition.max_level) == (0, 0)
        assert [row.level for row in definition.progression] == [0]
        assert definition.row(0).xp == 0
        assert definition.prime_requisites == ()
        assert definition.xp_tiers == ()
        assert definition.level_titles == ()
        assert level_title(definition, 0) is None
        assert definition.race == "human"
        assert definition.requirements == {}
        with pytest.raises(ValueError):
            definition.row(1)

    def test_every_other_built_in_class_starts_at_level_1(self):
        lowest = {definition.id: definition.min_level for definition in load_classes().classes}
        assert lowest.pop("normal_human") == 0
        assert set(lowest.values()) == {1}

    def test_the_osrlib_rulings_are_recorded_as_overrides(self):
        definition = load_classes().get("normal_human")
        assert definition.overrides_applied == ("armour", "languages", "progression.0.hit_dice.con_applies", "weapons")
        assert definition.armour.kind == "any" and definition.armour.shields_allowed
        assert definition.weapons.kind == "any"
        assert definition.languages == ("common",)


# ---------------------------------------------------------------------- level 0


class TestLevelZero:
    def test_a_normal_human_is_level_0_and_no_other_level(self):
        assert normal_human().level == 0
        with pytest.raises(ValidationError, match="normal_human is capped at level 0"):
            Character.model_validate({**normal_human().model_dump(), "level": 1})

    @pytest.mark.parametrize("class_id", [*OPEN_CLASSES, *DEMIHUMAN_CLASSES])
    def test_no_other_built_in_class_is_level_0(self, class_id):
        document = {**_member("Ylva", class_id).model_dump(), "level": 0}
        with pytest.raises(ValidationError, match=f"{class_id} levels are 1-"):
            Character.model_validate(document)

    def test_create_character_rolls_a_level_0_normal_human(self):
        for seed in range(20):
            created = create_character(
                name="Pip",
                class_id="normal_human",
                alignment=Alignment.NEUTRAL,
                ruleset=Ruleset(),
                stream=RngStreams(master_seed=seed).get("creation"),
            ).character
            assert created.level == 0
            assert 1 <= created.max_hp <= 4 + 3
            assert created.saves == SavingThrows(death=14, wands=15, paralysis=16, breath=17, spells=18)
            assert created.thac0 == 20
            assert "common" in created.languages

    def test_a_drain_kills_a_normal_human_who_has_no_level_to_lose(self):
        pip = normal_human()
        pip.id = PIP
        result = drain_levels(
            pip, pip.definition, levels=1, xp_policy="halfway", stream=RngStreams(master_seed=1).get("advancement")
        )
        assert result.slain
        assert result.new_level == 0
        assert pip.level == 0

    def test_a_normal_human_npc_is_built_at_level_0_with_a_dagger(self):
        npc = generate_npc_adventurer("normal_human", 0, stream=RngStreams(master_seed=3).get("hiring"))
        assert (npc.class_id, npc.level, npc.name) == ("normal_human", 0, "Normal Human")
        assert 1 <= npc.max_hp <= 7
        held = [instance.template.id for instance in npc.inventory.equipped_instances()]
        assert "dagger" in held

    @pytest.mark.parametrize("level", [-1, 1])
    def test_a_normal_human_npc_of_any_other_level_is_refused(self, level):
        with pytest.raises(ValueError):
            generate_npc_adventurer("normal_human", level, stream=RngStreams(master_seed=3).get("hiring"))

    @pytest.mark.parametrize("class_id", OPEN_CLASSES)
    def test_a_classed_npc_of_level_0_is_refused(self, class_id):
        with pytest.raises(ValueError):
            generate_npc_adventurer(class_id, 0, stream=RngStreams(master_seed=3).get("hiring"))


def level_zero_copy(class_id: str, **changes) -> dict:
    """A built-in class's document cut down to one level-0 row, as an author might write a level-0 caster."""
    document = load_classes().get(class_id).model_dump(mode="json")
    row = {**document["progression"][0], "level": 0, "xp": 0}
    document.update(
        id=f"zero_{class_id}",
        max_level=0,
        progression=[row],
        prime_requisites=[],
        xp_tiers=[],
        level_titles=[],
        thief_skills=[],
        overrides_applied=[],
    )
    document.update(changes)
    return document


LEVELLED_CLASSES = {
    "a divine caster that turns undead": level_zero_copy("cleric"),
    "a cleric's turning alone": level_zero_copy(
        "normal_human",
        abilities=[
            ability
            for ability in load_classes().get("cleric").model_dump(mode="json")["abilities"]
            if ability["tag"] == "turn_undead"
        ],
    ),
    "an arcane caster": level_zero_copy("magic_user"),
    "a thief's scroll reading": level_zero_copy(
        "normal_human",
        abilities=[
            ability
            for ability in load_classes().get("thief").model_dump(mode="json")["abilities"]
            if ability["tag"] == "scroll_use"
        ],
    ),
    "spell slots alone": level_zero_copy(
        "normal_human",
        progression=[{**level_zero_copy("normal_human")["progression"][0], "spell_slots": [1]}],
    ),
    "thief skills": level_zero_copy(
        "normal_human",
        thief_skills=[load_classes().get("thief").model_dump(mode="json")["thief_skills"][0]],
    ),
}
"""Level-0 classes whose rules would read the character's level, which `ClassDefinition` refuses."""


def scout_class(abilities=None) -> dict:
    """A level-0 class with every built-in class ability that doesn't read the level: infravision, the detection
    skills, hiding, back-stab, the halfling's bonuses, reading languages, and the rest."""
    if abilities is None:
        abilities = [
            ability
            for class_id in ("dwarf", "halfling", "thief", "elf")
            for ability in load_classes().get(class_id).model_dump(mode="json")["abilities"]
            if ability["tag"] not in ("scroll_use", "arcane_magic")
        ]
    return level_zero_copy("normal_human", id="scout", abilities=abilities)


def custom_member(document: dict) -> dict:
    """A character document of a level-0 member of the custom class `document`, with 10 XP."""
    member = normal_human(xp=10).model_dump(mode="json")
    member.update(class_id=document["id"], custom_class=document)
    return member


class TestCustomLevelZeroClasses:
    @pytest.mark.parametrize("document", LEVELLED_CLASSES.values(), ids=LEVELLED_CLASSES.keys())
    def test_a_level_0_class_whose_rules_read_the_level_is_refused(self, document):
        with pytest.raises(ValidationError, match="level-0 class|thief skill rows"):
            ClassDefinition.model_validate(document)

    @pytest.mark.parametrize("document", LEVELLED_CLASSES.values(), ids=LEVELLED_CLASSES.keys())
    def test_a_party_document_with_one_is_refused(self, document):
        party = party_to_document([normal_human()])
        party["payload"]["characters"][0] = custom_member(document)
        with pytest.raises(ContentValidationError):
            party_from_document(json.loads(json.dumps(party)))

    @pytest.mark.parametrize("document", LEVELLED_CLASSES.values(), ids=LEVELLED_CLASSES.keys())
    def test_a_save_with_one_is_refused(self, document):
        save = json.loads(json.dumps(save_game(nh_session())))
        save["payload"]["party_state"]["party"]["members"][4] = {**custom_member(document), "id": PIP}
        with pytest.raises(ContentValidationError):
            load_game(save)

    def test_the_turning_repro_is_refused_before_play(self):
        """The reported crash: a level-0 cleric turning skeletons. The class never loads, so the command never runs."""
        with pytest.raises(ValidationError):
            Character.model_validate(
                custom_member(
                    level_zero_copy(
                        "cleric", progression=[{**level_zero_copy("cleric")["progression"][0], "spell_slots": [1]}]
                    )
                )
            )

    def test_a_level_0_class_with_level_free_abilities_plays(self):
        abilities = [
            ability
            for class_id in ("dwarf", "halfling", "thief")
            for ability in load_classes().get(class_id).model_dump(mode="json")["abilities"]
            if ability["tag"] != "scroll_use"
        ]
        scout = Character.model_validate(custom_member(scout_class(abilities)))
        assert scout.level == 0
        party = Party(members=[*build_party().members, scout])
        session = GameSession.new(party, guard_adventure(), seed=SEED)
        enter(session, "crypt")
        into_guardroom(session)
        engage(session)
        build_player_view(session)
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        choose_session = GameSession.new(Party(members=[*build_party().members, scout]), quiet_adventure(), seed=SEED)
        choose(choose_session, "thief")
        assert choose_session.member(PIP).custom_class is None

    def test_a_defeated_npc_normal_human_is_worth_less_than_1_hit_die(self):
        assert npc_defeat_xp(0) == 5
        assert npc_defeat_xp(1) == 10
        with pytest.raises(ValueError):
            npc_defeat_xp(-1)


# ---------------------------------------------------------------------- fighting


class TestFighting:
    def test_a_normal_human_counts_as_1_hit_die_against_sleep(self):
        assert effective_hd(normal_human()) == 1
        harness = Harness()
        caster = build_caster("magic_user", 1, spell_book=("sleep",), memorized=("sleep",))
        pip = normal_human()
        pip.id = "pc-pip"
        harness.add(caster, pip)
        result = harness.cast(caster, "sleep", "hd_budget", targets=[pip])
        # 2d8 is at least 2, so the budget always covers one creature of 1 HD.
        assert result.affected_ids == (pip.id,)
        assert any(condition.condition is Condition.ASLEEP for condition in pip.conditions)

    @pytest.mark.parametrize(
        ("category", "target"),
        [
            (SaveCategory.DEATH, 14),
            (SaveCategory.WANDS, 15),
            (SaveCategory.PARALYSIS, 16),
            (SaveCategory.BREATH, 17),
            (SaveCategory.SPELLS, 18),
        ],
    )
    def test_a_normal_human_saves_on_the_nh_band(self, category, target):
        pip = normal_human()
        for seed in range(30):
            result = saving_throw(pip, category, stream=RngStreams(master_seed=seed).get("combat"))
            assert result.required == target
            assert result.roll is not None
            assert result.passed == (result.roll + result.modifier >= target)

    def test_a_normal_human_attacks_with_thac0_20_in_an_abstract_battle(self):
        session = GameSession.new(nh_party(first=True), guard_adventure(), seed=SEED)
        pip = "character-0001"
        assert session.member(pip).class_id == "normal_human"
        assert session.execute(GrantItem(character_id=pip, item_id="dagger")).accepted
        assert session.execute(EquipItem(character_id=pip, item_id="dagger")).accepted
        enter(session, "crypt")
        into_guardroom(session)
        engage(session)
        group = session.encounter.groups[0]
        declarers = session.view(Visibility.PLAYER).encounter.declarers
        declarations = tuple(
            BattleDeclaration(character_id=member_id, action="attack", target_group_id=group.id, weapon_id="dagger")
            if member_id == pip
            else BattleDeclaration(character_id=member_id, action="hold")
            for member_id in declarers
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, result.rejections
        (swing,) = [
            event for event in result.events if isinstance(event, AttackRolledEvent) and event.attacker_id == pip
        ]
        assert swing.required == 20 - swing.defender_ac

    def test_a_normal_human_attacks_with_thac0_20_in_a_tactical_battle(self):
        session = GameSession.new(
            Party(members=[normal_human()]), build_adventure(wandering_chance=0), seed=5, ruleset=PHASES
        )
        pip = "character-0001"
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantItem(character_id=pip, item_id="dagger")).accepted
        assert session.execute(EquipItem(character_id=pip, item_id="dagger")).accepted
        session.execute(GrantItem(character_id=pip, item_id="torch", quantity=6))
        session.execute(GrantItem(character_id=pip, item_id="tinder_box"))
        from osrlib.crawl.commands import LightSource

        for _ in range(20):
            lighting = session.execute(LightSource(character_id=pip, item_id="torch"))
            if any(event.code == "exploration.light.lit" for event in lighting.events):
                break
        instances = session.spawn("goblin", 1)
        encounter_module.start_encounter(
            session,
            groups=[("goblin", instances)],
            kind="spawned",
            distance_feet=40,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        field = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
        assert session.execute(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(9, 1))).accepted
        assert session.execute(EngageBattle()).accepted
        session.battle.monsters_hold_rounds = 1
        goblin = monster_ids(session)[0]
        put(session, **{pip.replace("-", "_"): (5, 1), goblin.replace("-", "_"): (6, 1)})
        assert session.execute(DeclareTacticalRound(declarations=())).accepted
        for _ in range(4):
            if pip in session.view(Visibility.PLAYER).encounter.tactical.acting:
                break
            acting = session.view(Visibility.PLAYER).encounter.tactical.acting
            assert session.execute(EndTacticalTurn(character_id=acting[0])).accepted
        result = session.execute(
            TakeTacticalAction(
                action=TacticalAction(character_id=pip, action="attack", targets=(goblin,), weapon_id="dagger")
            )
        )
        assert result.accepted, result.rejections
        (swing,) = [event for event in result.events if isinstance(event, AttackRolledEvent)]
        assert swing.attacker_id == pip
        assert swing.required == 20 - swing.defender_ac


# ---------------------------------------------------------------------- the kernel's choice


def with_xp(xp: int = 120, **fields) -> Character:
    pip = normal_human(xp=xp, **fields)
    pip.id = PIP
    return pip


class TestTheKernel:
    def test_the_checks_come_in_order(self):
        classes = load_classes()
        fighter = _member("Brakk", "fighter")
        assert [r.code for r in validate_chosen_class(fighter, classes.get("thief"))] == [
            "creation.class.not_level_zero"
        ]
        fresh = with_xp(0)
        assert [r.code for r in validate_chosen_class(fresh, classes.get("thief"))] == ["creation.class.no_experience"]
        pip = with_xp()
        assert [r.code for r in validate_chosen_class(pip, classes.get("normal_human"))] == [
            "creation.class.level_zero_class"
        ]
        (mismatch,) = validate_chosen_class(pip, classes.get("elf"))
        assert mismatch.code == "creation.class.race_mismatch"
        assert mismatch.params == {"character": PIP, "class": "elf", "race": "human", "class_race": "elf"}
        for class_id in OPEN_CLASSES:
            assert validate_chosen_class(pip, classes.get(class_id)) == []

    def test_a_class_minimum_still_applies(self):
        strict = load_classes().get("fighter").model_copy(update={"requirements": {AbilityScore.STR: 13}})
        codes = [rejection.code for rejection in validate_chosen_class(with_xp(), strict)]
        assert codes == ["creation.class.requirements_not_met"]

    @pytest.mark.parametrize("class_id", OPEN_CLASSES)
    def test_choosing_a_class_keeps_the_character_and_rolls_the_new_hit_die(self, class_id):
        definition = load_classes().get(class_id)
        pip = with_xp(250, hp=3)
        before = pip.model_dump(include={"id", "name", "scores", "alignment", "race", "inventory", "languages"})
        stream = RngStreams(master_seed=9).get(ADVANCEMENT_STREAM)
        result = choose_class(
            pip, definition, ruleset=Ruleset(), stream=stream, spell_ids=book_for(class_id), spell_catalog=load_spells()
        )
        assert (pip.class_id, pip.level, pip.xp) == (class_id, 1, 250)
        assert pip.model_dump(include=set(before)) == before
        assert (result.previous_class_id, result.class_id, result.level) == ("normal_human", class_id, 1)
        assert (result.xp_before, result.xp_after) == (250, 250)
        roll = result.hit_point_roll
        assert result.hp_gained == max(0, roll.hit_points - 3)
        assert pip.max_hp == pip.current_hp == 3 + result.hp_gained
        assert pip.spell_book == book_for(class_id)
        assert pip.memorized_spells == ()
        assert level_title(pip.definition, pip.level) == level_title(definition, 1)

    def test_experience_past_2nd_level_stops_one_short_of_it(self):
        thief = load_classes().get("thief")
        pip = with_xp(50_000)
        result = choose_class(pip, thief, ruleset=Ruleset(), stream=RngStreams(master_seed=1).get(ADVANCEMENT_STREAM))
        assert pip.xp == result.xp_after == thief.row(2).xp - 1
        assert pip.level == 1

    def test_a_lower_roll_takes_no_hit_points_away(self):
        for seed in range(30):
            pip = with_xp(hp=7)
            result = choose_class(
                pip,
                load_classes().get("magic_user"),
                ruleset=Ruleset(),
                stream=RngStreams(master_seed=seed).get(ADVANCEMENT_STREAM),
                spell_ids=("sleep",),
                spell_catalog=load_spells(),
            )
            assert result.hp_gained == 0  # a d4 with CON 12 never beats 7
            assert pip.max_hp == pip.current_hp == 7

    def test_gear_the_new_class_cannot_use_goes_to_the_pack(self):
        pip = with_xp()
        inventory = pip.inventory
        equipment = load_equipment()
        for item_id in ("plate_mail", "shield", "sword"):
            inventory.purse.gp = equipment.get(item_id).cost_gp
            equip(inventory, pip.definition, purchase(inventory, equipment.get(item_id)))
        result = choose_class(
            pip,
            load_classes().get("thief"),
            ruleset=Ruleset(),
            stream=RngStreams(master_seed=1).get(ADVANCEMENT_STREAM),
        )
        assert sorted(result.unequipped_item_ids) == ["plate_mail", "shield"]
        worn = sorted(instance.template.id for instance in inventory.equipped_instances())
        assert worn == ["sword"]
        carried = sorted(instance.template.id for instance in inventory.all_instances())
        assert carried == ["plate_mail", "shield", "sword"]
        for instance in inventory.equipped_instances():
            assert validate_equip(pip.definition, instance, None) == []

    def test_a_refused_choice_raises_and_draws_nothing(self):
        stream = RngStreams(master_seed=1).get(ADVANCEMENT_STREAM)
        state = stream.export_state()
        pip = with_xp(0)
        with pytest.raises(ValueError, match="no_experience"):
            choose_class(pip, load_classes().get("fighter"), ruleset=Ruleset(), stream=stream)
        pip = with_xp()
        with pytest.raises(ValueError):
            choose_class(pip, load_classes().get("magic_user"), ruleset=Ruleset(), stream=stream)
        with pytest.raises(ValueError):
            choose_class(pip, load_classes().get("fighter"), ruleset=Ruleset(), stream=stream, spell_ids=("sleep",))
        assert stream.export_state() == state
        assert pip.class_id == "normal_human"


# ---------------------------------------------------------------------- the command


class TestTheCommand:
    def test_it_is_appended_to_the_command_classes_and_round_trips(self):
        from osrlib.crawl.commands import ALL_COMMAND_CLASSES

        names = [command_class.__name__ for command_class in ALL_COMMAND_CLASSES]
        assert names[names.index("PromoteRetainer") + 1] == "ChooseClass", "later commands go after it"
        command = ChooseClass(character_id=PIP, class_id="magic_user", spell_ids=("sleep",))
        assert parse_command(json.loads(json.dumps(command.model_dump(mode="json")))) == command
        assert {mode.value for mode in ChooseClass.allowed_modes} == {"town", "traveling", "exploring"}

    @pytest.mark.parametrize("class_id", OPEN_CLASSES)
    def test_a_normal_human_with_experience_takes_each_open_class(self, class_id):
        session = nh_session()
        assert session.execute(AwardXP(character_id=PIP, amount=150)).accepted
        before = stream_states(session)
        rounds = session.clock.rounds
        event = choose(session, class_id, spell_ids=book_for(class_id))
        assert (event.character_id, event.class_id, event.previous_class_id, event.level) == (
            PIP,
            class_id,
            "normal_human",
            1,
        )
        assert (event.xp_before, event.xp_after) == (150, 150)
        member = session.member(PIP)
        assert (member.class_id, member.level, member.xp) == (class_id, 1, 150)
        assert member.max_hp == 3 + event.hp_gained
        assert session.clock.rounds == rounds, "the choice takes no time"
        after = stream_states(session)
        changed = {key for key in after if after.get(key) != before.get(key)}
        assert changed == {ADVANCEMENT_STREAM}, "the choice draws on the advancement stream alone"
        assert format_message(event).startswith(f"{PIP} takes up the {class_id} class at level 1")

    def test_the_choice_is_open_while_exploring(self):
        session = nh_session(xp=10)
        enter(session)
        choose(session, "fighter")

    def test_a_magic_user_s_starting_spell_goes_in_the_book(self):
        session = nh_session(xp=10)
        choose(session, "magic_user", spell_ids=("sleep",))
        assert session.member(PIP).spell_book == ("sleep",)

    def test_unusable_gear_goes_to_the_pack_and_the_event_names_it(self):
        session = nh_session(xp=10)
        assert session.execute(GrantItem(character_id=PIP, item_id="sword")).accepted
        assert session.execute(EquipItem(character_id=PIP, item_id="sword")).accepted
        event = choose(session, "magic_user", spell_ids=("sleep",))
        assert event.unequipped_item_ids == ("sword",)
        inventory = session.member(PIP).inventory
        assert [instance.template.id for instance in inventory.equipped_instances()] == []
        assert [instance.template.id for instance in inventory.all_instances()] == ["sword"]

    def test_a_magic_item_comes_off_and_releases_its_worn_effects(self):
        session = nh_session(xp=10)
        bare = armour_class(session)
        result = session.execute(GrantItem(character_id=PIP, item_id="shield_plus_1"))
        (item_id,) = [event.item_ids[0] for event in result.events if hasattr(event, "item_ids")]
        assert session.execute(EquipItem(character_id=PIP, item_id=item_id)).accepted
        assert armour_class(session) == bare - 2
        event = choose(session, "thief")
        assert event.unequipped_item_ids == (item_id,)
        instance = session.member(PIP).inventory.magic_item(item_id)
        assert isinstance(instance, MagicItemInstance)
        assert session.member(PIP).inventory.equipped_instances() == []
        assert armour_class(session) == bare

    def test_the_referee_makes_the_choice_for_a_member_the_referee_runs(self):
        session = nh_session(xp=10)
        assert session.execute(SetRetainer(member_id=PIP, employer_id=LEAD)).accepted
        assert session.execute(RevokeControl(member_id=PIP)).accepted
        assert session.party.controller_of(PIP) is None
        # The command orders the member, so a server gives it to the referee, who runs them now.
        assert session.ordered_members(ChooseClass(character_id=PIP, class_id="cleric")) == (PIP,)
        choose(session, "cleric")
        assert session.member(PIP).class_id == "cleric"

    def test_a_choice_after_the_retainer_s_half_share(self):
        session = nh_session()
        assert session.execute(SetRetainer(member_id=PIP, employer_id=LEAD)).accepted
        enter(session)
        events = session.award_immediate_xp(1000)
        awards = {event.character_id: event.award for event in events if isinstance(event, XpAwardedEvent)}
        assert awards[PIP] == awards[LEAD] == 200
        assert session.member(PIP).xp == 100, "a retainer keeps half of the share"
        assert session.member(PIP).level == 0, "a normal human gains no level by experience"
        choose(session, "thief")
        assert session.member(PIP).xp == 100


class TestRefusals:
    def test_an_unknown_member(self):
        session = nh_session(xp=10)
        assert_refused(
            session,
            ChooseClass(character_id="character-0099", class_id="fighter"),
            "session.command.unknown_member",
        )

    def test_a_member_who_already_has_a_class(self):
        session = nh_session(xp=10)
        assert_refused(
            session,
            ChooseClass(character_id=LEAD, class_id="thief"),
            "creation.class.not_level_zero",
            character=LEAD,
            **{"class": "fighter"},
        )

    def test_a_normal_human_with_no_experience(self):
        assert_refused(nh_session(), ChooseClass(character_id=PIP, class_id="fighter"), "creation.class.no_experience")

    def test_the_normal_human_class_itself(self):
        assert_refused(
            nh_session(xp=10), ChooseClass(character_id=PIP, class_id="normal_human"), "creation.class.level_zero_class"
        )

    @pytest.mark.parametrize("class_id", DEMIHUMAN_CLASSES)
    def test_a_demihuman_class(self, class_id):
        assert_refused(
            nh_session(xp=10), ChooseClass(character_id=PIP, class_id=class_id), "creation.class.race_mismatch"
        )

    def test_a_class_id_that_names_no_class(self):
        assert_refused(
            nh_session(xp=10),
            ChooseClass(character_id=PIP, class_id="paladin"),
            "creation.class.unknown",
            **{"class": "paladin"},
        )

    @pytest.mark.parametrize(
        ("class_id", "spell_ids", "codes"),
        [
            ("magic_user", (), ["magic.book.capacity_mismatch"]),
            ("magic_user", ("sleep", "light_mu"), ["magic.book.capacity_mismatch"]),
            ("fighter", ("sleep",), ["magic.book.not_arcane"]),
            ("magic_user", ("cure_light_wounds",), ["magic.book.wrong_list", "magic.book.capacity_mismatch"]),
        ],
    )
    def test_a_spell_book_that_does_not_fit_the_class(self, class_id, spell_ids, codes):
        assert_refused(nh_session(xp=10), ChooseClass(character_id=PIP, class_id=class_id, spell_ids=spell_ids), codes)

    @pytest.mark.parametrize(
        ("condition", "code"),
        [
            ("asleep", "session.command.member_incapacitated"),
            ("paralysed", "session.command.member_incapacitated"),
            ("petrified", "session.command.member_incapacitated"),
            ("confused", "session.command.member_confused"),
        ],
    )
    @pytest.mark.parametrize("mode", ["town", "exploring"])
    def test_a_member_who_cannot_act(self, condition, code, mode):
        session = nh_session(xp=10)
        if mode == "exploring":
            enter(session)
        if condition == "confused":
            confuse(session, PIP)
        else:
            assert session.execute(SetMemberCondition(character_id=PIP, condition=condition)).accepted
        assert_refused(session, ChooseClass(character_id=PIP, class_id="fighter"), code, character=PIP)

    def test_a_dead_member(self):
        session = nh_session(xp=10)
        enter(session)
        die(session, PIP)
        assert_refused(
            session,
            ChooseClass(character_id=PIP, class_id="fighter"),
            "session.command.member_incapacitated",
            character=PIP,
        )

    def test_fear_limits_nothing_where_the_choice_is_made(self):
        """`member_afraid` applies only while an encounter is open, where `ChooseClass` gets `wrong_mode` first.

        In town and while exploring there is nothing to flee from, so an afraid normal human chooses.
        """
        session = GameSession.new(nh_party(xp=10), guard_adventure(), seed=SEED)
        enter(session, "crypt")
        assert session.execute(SetMemberCondition(character_id=PIP, condition="afraid")).accepted
        into_guardroom(session)
        assert_refused(session, ChooseClass(character_id=PIP, class_id="fighter"), "session.command.wrong_mode")
        exploring = nh_session(xp=10)
        enter(exploring)
        assert exploring.execute(SetMemberCondition(character_id=PIP, condition="afraid")).accepted
        choose(exploring, "fighter")

    def test_a_deserting_retainer_is_gone_before_the_choice(self):
        """`member_deserting` applies only while an encounter is open, where `ChooseClass` gets `wrong_mode` first.

        Outside an encounter a deserting retainer leaves the party at the end of the command that set them
        deserting, so a `ChooseClass` for them names nobody.
        """
        session = GameSession.new(nh_party(xp=10), guard_adventure(), seed=SEED)
        assert session.execute(SetRetainer(member_id=PIP, employer_id=LEAD)).accepted
        enter(session, "crypt")
        into_guardroom(session)
        assert session.execute(SetRetainer(member_id=PIP, deserting=True)).accepted
        assert_refused(session, ChooseClass(character_id=PIP, class_id="fighter"), "session.command.wrong_mode")
        exploring = nh_session(xp=10)
        assert exploring.execute(SetRetainer(member_id=PIP, employer_id=LEAD)).accepted
        assert exploring.execute(SetRetainer(member_id=PIP, deserting=True)).accepted
        assert PIP not in [member.id for member in exploring.party.members]
        assert_refused(exploring, ChooseClass(character_id=PIP, class_id="fighter"), "session.command.unknown_member")

    def test_a_revealed_curse_that_the_new_class_cannot_wear(self):
        session = nh_session(xp=10)
        result = session.execute(GrantItem(character_id=PIP, item_id="cursed_shield_minus_2"))
        (item_id,) = [event.item_ids[0] for event in result.events if hasattr(event, "item_ids")]
        assert session.execute(EquipItem(character_id=PIP, item_id=item_id)).accepted
        assert session.execute(IdentifyItem(character_id=PIP, item_id=item_id)).accepted
        assert_refused(session, ChooseClass(character_id=PIP, class_id="thief"), "items.curse.stuck")
        choose(session, "fighter")

    @pytest.mark.parametrize("mode", ["encounter", "battle"])
    def test_outside_town_and_exploring(self, mode):
        session = GameSession.new(nh_party(xp=10), guard_adventure(), seed=SEED)
        enter(session, "crypt")
        into_guardroom(session)
        if mode == "battle":
            engage(session)
        assert_refused(
            session,
            ChooseClass(character_id=PIP, class_id="fighter"),
            "session.command.wrong_mode",
        )
        assert build_player_view(session).class_choice_rejections == {}


# ---------------------------------------------------------------------- the player view


class TestThePlayerView:
    def test_the_view_lists_each_normal_human_s_open_and_refused_classes(self):
        session = nh_session()
        before = build_player_view(session).class_choice_rejections
        assert list(before) == [PIP]
        assert {class_id for class_id, refused in before[PIP].items() if not refused} == set()
        assert session.execute(AwardXP(character_id=PIP, amount=20)).accepted
        view = build_player_view(session)
        choices = view.class_choice_rejections[PIP]
        assert {class_id for class_id, refused in choices.items() if not refused} == set(OPEN_CLASSES)
        for class_id in DEMIHUMAN_CLASSES:
            assert [rejection.code for rejection in choices[class_id]] == ["creation.class.race_mismatch"]
        assert "normal_human" not in choices

    def test_a_party_without_a_normal_human_has_an_empty_map(self):
        session = GameSession.new(build_party(), quiet_adventure(), seed=SEED)
        assert build_player_view(session).class_choice_rejections == {}

    def test_the_member_view_shows_level_0_without_a_title_or_a_next_level(self):
        session = nh_session()
        (member,) = [member for member in build_player_view(session).party if member.id == PIP]
        assert (member.class_id, member.level, member.title, member.xp_next_level) == ("normal_human", 0, None, None)

    def test_the_view_entry_goes_once_the_class_is_chosen(self):
        session = nh_session(xp=10)
        choose(session, "fighter")
        assert build_player_view(session).class_choice_rejections == {}

    def test_the_event_reaches_the_player_whole(self):
        session = nh_session(xp=10)
        event = choose(session, "fighter")
        assert player_copy(event) == event
        assert parse_any_event(json.loads(event.model_dump_json())) == event


# ---------------------------------------------------------------------- hiring


PORTER = RetainerCandidate(id="porter", name="Hodge", class_id="normal_human", level=0)
"""A normal human the town names for hire, on the standard terms and the standard kit."""


def porter_adventure():
    adventure = quiet_adventure()
    town = adventure.town.model_copy(update={"retainers": TownRetainers(candidates=(PORTER,))})
    return adventure.model_copy(update={"town": town})


class TestHiring:
    def test_a_town_may_name_a_normal_human_at_level_0_only(self):
        def town_naming(candidate: RetainerCandidate):
            adventure = quiet_adventure()
            town = adventure.town.model_copy(update={"retainers": TownRetainers(candidates=(candidate,))})
            return adventure.model_copy(update={"town": town})

        validate_adventure(town_naming(PORTER), load_monsters(), load_equipment())
        for refused in (
            PORTER.model_copy(update={"level": 1}),
            RetainerCandidate(id="hand", name="Hand", class_id="fighter", level=0),
        ):
            with pytest.raises(ContentValidationError, match="levels are"):
                validate_adventure(town_naming(refused), load_monsters(), load_equipment())

    def test_a_named_normal_human_asks_50_cp_a_day_and_comes_with_a_dagger(self):
        session = GameSession.new(build_party(), porter_adventure(), seed=SEED)
        assert session.execute(SeekRetainers()).accepted
        (porter,) = [applicant for applicant in session.hiring.applicants if applicant.character.name == "Hodge"]
        assert (porter.character.class_id, porter.character.level) == ("normal_human", 0)
        assert porter.wage_cp_per_day == 50
        held = [instance.template.id for instance in porter.character.inventory.equipped_instances()]
        assert held == ["dagger"]
        (shown,) = [applicant for applicant in build_player_view(session).town_applicants if applicant.name == "Hodge"]
        assert (shown.class_id, shown.level, shown.wage_cp_per_day) == ("normal_human", 0, 50)

    def test_a_hired_normal_human_earns_a_half_share_and_then_chooses(self):
        for seed in range(200):
            session = GameSession.new(build_party(), porter_adventure(), seed=seed)
            assert session.execute(SeekRetainers()).accepted
            (porter,) = [applicant for applicant in session.hiring.applicants if applicant.character.name == "Hodge"]
            result = session.execute(
                OfferRetainer(character_id=LEAD, applicant_id=porter.id, wage_cp_per_day=100, treasure_share_pct=50)
            )
            assert result.accepted, result.rejections
            if any(isinstance(event, RetainerHiredEvent) for event in result.events):
                break
        else:
            pytest.fail("no seed hired the porter")
        hired = session.party.members[-1].id
        assert session.party.retainer_record(hired).xp_share_pct == 50
        enter(session)
        events = session.award_immediate_xp(500)
        awards = {event.character_id: event.award for event in events if isinstance(event, XpAwardedEvent)}
        assert awards[hired] == awards[LEAD] == 100
        assert session.member(hired).xp == 50, "a retainer keeps half of the share"
        choose(session, "fighter", member_id=hired)
        assert session.member(hired).level == 1

    def test_a_hired_normal_human_is_paid_the_wage_they_asked(self):
        """The 50 cp a normal human asks is the wage in their record, which the day's pay and the settlement use."""
        for seed in range(200):
            # The stock party's purses are empty, so the first day's wage is owed and the settlement pays it.
            session = GameSession.new(build_party(), porter_adventure(), seed=seed)
            assert session.execute(SeekRetainers()).accepted
            (porter,) = [applicant for applicant in session.hiring.applicants if applicant.character.name == "Hodge"]
            assert porter.wage_cp_per_day == 50
            result = session.execute(
                OfferRetainer(character_id=LEAD, applicant_id=porter.id, wage_cp_per_day=50, treasure_share_pct=50)
            )
            if any(isinstance(event, RetainerHiredEvent) for event in result.events):
                break
        else:
            pytest.fail("no seed hired the porter at the wage he asked")
        hired = session.party.members[-1].id
        assert session.party.retainer_record(hired).wage_cp_per_day == 50
        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert result.accepted, result.rejections
        (wage,) = [event for event in result.events if isinstance(event, WagePaidEvent)]
        assert (wage.character_id, wage.wage_cp, wage.paid_cp, wage.owed_cp) == (hired, 50, 0, 50)
        assert wage.code == "session.retainer.wage_owed"
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(AwardXP(character_id=hired, amount=40)).accepted
        assert session.execute(TravelToTown()).accepted
        assert session.party.retainer_record(hired).unsettled
        assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": 20})).accepted
        result = session.execute(SettleRetainers())
        assert result.accepted, result.rejections
        (paid,) = [event for event in result.events if isinstance(event, RetainerPaidEvent)]
        assert (paid.character_id, paid.paid_cp, paid.owed_cp) == (hired, 50, 0)
        # Taking a class keeps the retainer's terms: the wage stays what was agreed until the referee changes it.
        choose(session, "fighter", member_id=hired)
        assert session.party.retainer_record(hired).wage_cp_per_day == 50

    def test_a_party_of_normal_humans_searches_without_a_crash(self):
        party = Party(members=[normal_human(f"Hand {number}") for number in range(3)])
        session = GameSession.new(party, quiet_adventure(), seed=SEED)
        assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": 100})).accepted
        result = session.execute(SeekRetainers())
        assert result.accepted, result.rejections
        assert all(applicant.character.level >= 1 for applicant in session.hiring.applicants)


# ---------------------------------------------------------------------- members, saves, and replays


class TestMembersSavesAndReplays:
    def test_add_member_takes_a_normal_human(self):
        session = GameSession.new(build_party(), quiet_adventure(), seed=SEED)
        result = session.execute(AddMember(character=normal_human()))
        assert result.accepted, result.rejections
        assert session.member(PIP).level == 0

    def test_the_party_document_round_trips_a_normal_human(self):
        members = nh_party().members
        restored = party_from_document(json.loads(json.dumps(party_to_document(members))))
        assert [member.model_dump() for member in restored] == [member.model_dump() for member in members]

    @pytest.mark.parametrize("chosen", [False, True])
    def test_a_save_loads_before_and_after_the_choice(self, chosen):
        session = nh_session(xp=40)
        if chosen:
            choose(session, "magic_user", spell_ids=("sleep",))
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        assert build_player_view(restored) == build_player_view(session)
        if not chosen:
            choose(restored, "thief")
            assert restored.member(PIP).level == 1

    def test_a_replay_repeats_the_choice(self):
        session = nh_session()
        assert session.execute(AwardXP(character_id=PIP, amount=75)).accepted
        choose(session, "cleric")
        replayed = replay_game(
            SEED,
            party_to_document(nh_party().members),
            quiet_adventure(),
            Ruleset(),
            [json.loads(json.dumps(command.model_dump(mode="json"))) for command in session.command_log],
        )
        assert session_state(replayed) == session_state(session)
        assert replayed.member(PIP).class_id == "cleric"


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    xp=st.sampled_from([0, 1, 5000]),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
)
def test_fuzzed_sequences_with_a_normal_human_never_raise_and_round_trip(seed, xp, commands):
    """Schema-valid commands, `ChooseClass` among them, reject and never throw, with a normal human in the party."""
    session = GameSession.new(nh_party(xp=xp), build_adventure(), seed=seed)
    for command in commands:
        session.execute(command)  # must never raise
        build_player_view(session)
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
)
def test_fuzzed_sequences_with_a_custom_level_0_member_never_raise_and_round_trip(seed, commands):
    """A level-0 custom class with every class ability that doesn't read the level plays without a crash."""
    scout = Character.model_validate(custom_member(scout_class()))
    session = GameSession.new(Party(members=[*build_party().members, scout]), build_adventure(), seed=seed)
    for command in commands:
        session.execute(command)  # must never raise
        build_player_view(session)
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)


# ---------------------------------------------------------------------- companions


ESCORT = CharacterSpec(id="escort", name="Wenna", class_id="normal_human", level=0, item_ids=("dagger",))
"""A normal human the adventure writes for the party to escort, with her own class shown."""

POSING_ESCORT = CharacterSpec(
    id="escort", name="Wenna", class_id="normal_human", level=0, item_ids=("dagger",), appears_as="fighter"
)
"""The same normal human, whom the author shows the players as a fighter."""


def escort_session(spec: CharacterSpec = ESCORT, ruleset: Ruleset | None = None) -> GameSession:
    """A session in town with the stock party and the escort joined as `character-0005`, with 30 XP."""
    session = people_session(spec, ruleset=ruleset)
    result = session.execute(JoinParty(character_ref=spec.id))
    assert result.accepted, result.rejections
    assert session.execute(AwardXP(character_id=PIP, amount=60)).accepted
    member = session.member(PIP)
    assert (member.class_id, member.level, member.xp) == ("normal_human", 0, 30)
    return session


ARMOURED_ESCORT = POSING_ESCORT.model_copy(update={"item_ids": ("leather", "shield", "dagger")})
"""The escort shown as a fighter, in leather with a shield."""


class TestCompanions:
    def test_an_adventure_writes_a_normal_human_companion_at_level_0(self):
        validate_adventure(people_session(ESCORT).adventure, load_monsters(), load_equipment())
        assert CharacterSpec(id="x", name="X", class_id="normal_human", level=0).level == 0
        with pytest.raises(ValidationError):
            CharacterSpec(id="x", name="X", class_id="normal_human", level=-1)

    @pytest.mark.parametrize("ruleset", [None, PLAYER_RUN], ids=["referee-run", "player-run"])
    def test_the_joining_event_reads_correctly_for_a_level_0_member(self, ruleset):
        session = people_session(ESCORT, ruleset=ruleset)
        (event,) = session.execute(JoinParty(character_ref="escort")).events
        assert isinstance(event, MemberAddedEvent)
        copy = player_copy(event)
        assert (copy.class_id, copy.level) == ("normal_human", 0)
        assert copy.shown_class_id == (None if ruleset is PLAYER_RUN else "normal_human")
        assert format_message(copy) == f"Wenna, a normal_human, joins the party as {PIP}, a companion."

    def test_a_referee_run_companion_is_left_out_of_the_choice_map(self):
        session = escort_session()
        assert session.party.controller_of(PIP) is None
        assert PIP not in build_player_view(session).class_choice_rejections
        # The referee still makes the choice for her.
        choose(session, "fighter")

    def test_a_player_run_companion_is_in_the_choice_map(self):
        session = escort_session(ruleset=PLAYER_RUN)
        choices = build_player_view(session).class_choice_rejections[PIP]
        assert {class_id for class_id, refused in choices.items() if not refused} == set(OPEN_CLASSES)

    @pytest.mark.parametrize("spec", [ESCORT, POSING_ESCORT], ids=["own class", "appears as a fighter"])
    def test_a_referee_run_companion_s_choice_reaches_only_the_referee(self, spec):
        session = escort_session(spec)
        shown_before = [companion.class_id for companion in build_player_view(session).companions]
        assert shown_before == [spec.appears_as or "normal_human"]
        result = session.execute(ChooseClass(character_id=PIP, class_id="fighter"))
        assert result.accepted, result.rejections
        (event,) = [event for event in result.events if isinstance(event, ClassChosenEvent)]
        assert event.visibility is Visibility.REFEREE
        assert [event for event in result.events if event.visibility is Visibility.PLAYER] == []
        assert session.member(PIP).class_id == "fighter"
        # The players see the class the author wrote for them while the referee runs her, else her own new class,
        # and here both are the fighter.
        (shown,) = build_player_view(session).companions
        assert (shown.class_id, shown.class_name) == ("fighter", "Fighter")

    def test_a_disguise_stays_after_the_choice_until_a_player_runs_her(self):
        session = escort_session(POSING_ESCORT)
        assert session.execute(ChooseClass(character_id=PIP, class_id="thief")).accepted
        assert [companion.class_id for companion in build_player_view(session).companions] == ["fighter"]
        assert session.execute(GrantControl(member_id=PIP, character_id=LEAD)).accepted
        (member,) = [member for member in build_player_view(session).party if member.id == PIP]
        assert (member.class_id, member.level) == ("thief", 1)

    def test_a_player_run_companion_s_choice_reaches_the_players(self):
        session = escort_session(ruleset=PLAYER_RUN)
        event = choose(session, "cleric")
        assert event.visibility is Visibility.PLAYER
        assert player_copy(event) == event

    def test_a_referee_run_companion_s_choice_saves_and_replays(self):
        session = escort_session(POSING_ESCORT)
        choose_result = session.execute(ChooseClass(character_id=PIP, class_id="thief"))
        assert choose_result.accepted
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        assert build_player_view(restored) == build_player_view(session)

    def test_a_disguised_companion_visibly_takes_off_gear_the_new_class_cannot_use(self):
        """The view shows what a companion wears and holds, so the gear leaves their hands in front of the party.

        The author's disguise doesn't hide that, and the class the players see stays the fighter.
        """
        session = escort_session(ARMOURED_ESCORT)
        (before,) = build_player_view(session).companions
        assert before.worn_armour is not None and before.shield is not None
        assert session.execute(ChooseClass(character_id=PIP, class_id="magic_user", spell_ids=("sleep",))).accepted
        (after,) = build_player_view(session).companions
        assert (after.class_id, after.worn_armour, after.shield) == ("fighter", None, None)
        assert [
            instance.template.id
            for instance in session.member(PIP).inventory.all_instances()
            if instance.template.id in ("leather", "shield")
        ] == ["leather", "shield"]
