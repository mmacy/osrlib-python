"""One NPC adventurer of a chosen class and level, and the class-and-level roll.

`generate_npc_adventurer` and `roll_npc_class_and_level` are the two pieces `generate_npc_party`
builds each member from. The contract these tests lock:

- A basic party's members are exactly what the two public functions build from the same stream, draw
  for draw, so the party generator's draws didn't move when the pieces were separated. An expert
  party's members are the same but for their inventory, which has plate armour and magic items the
  single-adventurer function doesn't give. The NPC-party golden files lock the same thing for whole
  sessions.
- An adventurer has the class and level asked for, the experience threshold of the level, the basic
  kit of the class, a caster's spells, no coins, and nothing with an instance id, so `AddMember`
  takes one as it is.
- With no alignment passed, a d6 on the SRD's NPC Adventurer Alignment table comes first. With one
  passed, there's no such draw.
- With scores passed, the adventurer has them and no score is drawn. With `kit=False`, the inventory
  is empty. Neither changes any other draw.
- A call with a bad argument raises `ValueError` and takes no draw.
"""

from pathlib import Path

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import roll_ability_scores
from osrlib.core.items import MagicItemInstance
from osrlib.core.monsters import IdAllocator
from osrlib.core.npc import (
    NPC_PARTY_STREAM,
    NpcClassLevel,
    generate_npc_adventurer,
    generate_npc_party,
    roll_npc_class_and_level,
)
from osrlib.core.retainers import HIRING_STREAM
from osrlib.core.rng import RngStream
from osrlib.core.spells import caster_profile
from osrlib.core.treasure import TREASURE_STREAM
from osrlib.crawl.commands import AddMember
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_encounter_tables

ADVENTURING_PARTIES_PAGE = Path(__file__).resolve().parents[1] / "srd" / "Adventuring_Parties.md"

CLASS_IDS = ("cleric", "dwarf", "elf", "fighter", "halfling", "magic_user", "thief")

SCORES = {"str": 9, "int": 16, "wis": 12, "dex": 13, "con": 10, "cha": 14}

# The SRD's NPC Adventurer Class and Level table: the d8, the class, and the Basic and Expert level dice.
CLASS_LEVEL_ROWS = {
    1: ("cleric", "1d3", "1d6+3"),
    2: ("dwarf", "1d3", "1d6+6"),
    3: ("elf", "1d3", "1d6+2"),
    4: ("fighter", "1d3", "1d6+3"),
    5: ("fighter", "1d3", "1d6+5"),
    6: ("halfling", "1d3", "1d6+2"),
    7: ("magic_user", "1d3", "1d6+3"),
    8: ("thief", "1d3", "1d6+4"),
}


def stream(seed: int, key: str = HIRING_STREAM) -> RngStream:
    return RngStream.from_seed_material(seed, key)


def item_ids(character) -> list[str]:
    return [
        instance.template.id
        for instance in character.inventory.all_instances()
        if not isinstance(instance, MagicItemInstance)
    ]


class TestThePartyGeneratorIsBuiltFromThesePieces:
    @pytest.mark.parametrize("seed", range(25))
    def test_a_basic_party_is_the_pieces_draw_for_draw(self, seed):
        party_stream = stream(seed, NPC_PARTY_STREAM)
        party = generate_npc_party(
            "basic",
            count=5,
            npc_stream=party_stream,
            treasure_stream=stream(seed, TREASURE_STREAM),
            allocator=IdAllocator(),
        )

        pieces = stream(seed, NPC_PARTY_STREAM)
        alignment_roll = pieces.randbelow(6) + 1
        band = next(
            band for band in load_encounter_tables().npc_alignment if band.roll_min <= alignment_roll <= band.roll_max
        )
        allocator = IdAllocator()
        members = []
        for index in range(5):
            rolled = roll_npc_class_and_level("basic", stream=pieces)
            members.append(
                generate_npc_adventurer(
                    rolled.class_id,
                    rolled.level,
                    stream=pieces,
                    alignment=Alignment(band.alignment),
                    id=allocator.allocate("npc"),
                    name=f"{load_classes().get(rolled.class_id).name} adventurer {index + 1}",
                )
            )

        assert [member.model_dump(mode="json") for member in members] == [
            member.model_dump(mode="json") for member in party.members
        ]
        assert pieces.export_state() == party_stream.export_state()

    @pytest.mark.parametrize("seed", range(25))
    def test_an_expert_party_is_the_pieces_draw_for_draw(self, seed):
        party_stream = stream(seed, NPC_PARTY_STREAM)
        party = generate_npc_party(
            "expert",
            count=5,
            npc_stream=party_stream,
            treasure_stream=stream(seed, TREASURE_STREAM),
            allocator=IdAllocator(),
        )

        pieces = stream(seed, NPC_PARTY_STREAM)
        alignment_roll = pieces.randbelow(6) + 1
        band = next(
            band for band in load_encounter_tables().npc_alignment if band.roll_min <= alignment_roll <= band.roll_max
        )
        allocator = IdAllocator()
        members = []
        for index in range(5):
            rolled = roll_npc_class_and_level("expert", stream=pieces)
            members.append(
                generate_npc_adventurer(
                    rolled.class_id,
                    rolled.level,
                    stream=pieces,
                    alignment=Alignment(band.alignment),
                    id=allocator.allocate("npc"),
                    name=f"{load_classes().get(rolled.class_id).name} adventurer {index + 1}",
                )
            )

        # An expert member's inventory is the one thing the single-adventurer function doesn't build: the plate
        # armour is an expert party's, and the magic items come from the treasure stream. Everything rolled on the
        # NPC stream is the same: class, level, scores, hit points, and spells.
        def rolled_on_the_npc_stream(member):
            dumped = member.model_dump(mode="json")
            del dumped["inventory"]
            return dumped

        assert [rolled_on_the_npc_stream(member) for member in members] == [
            rolled_on_the_npc_stream(member) for member in party.members
        ]
        assert pieces.export_state() == party_stream.export_state()


class TestRollNpcClassAndLevel:
    def test_the_rows_are_the_srd_table(self):
        rows = {
            row.roll: (row.class_id, row.basic_dice, row.expert_dice)
            for row in load_encounter_tables().npc_class_levels
        }
        assert rows == CLASS_LEVEL_ROWS

    def test_the_rows_these_tests_expect_are_printed_in_the_srd(self):
        page = ADVENTURING_PARTIES_PAGE.read_text(encoding="utf-8")
        section = page.split("*NPC Adventurer Class and Level*", 1)[1].split("\n## ", 1)[0]
        assert "| d8 | Class | Basic | Expert |" in section
        printed = [line for line in section.splitlines() if line.startswith("| ") and line[2].isdigit()]
        expected = [
            f"| {roll} | {load_classes().get(class_id).name} | {basic} | {expert} |"
            for roll, (class_id, basic, expert) in CLASS_LEVEL_ROWS.items()
        ]
        assert printed == expected

    def test_it_rolls_the_d8_and_then_the_level_dice(self):
        for seed in range(200):
            probe = stream(seed)
            class_roll = probe.randbelow(8) + 1
            level = probe.randbelow(3) + 1
            rolling = stream(seed)
            rolled = roll_npc_class_and_level("basic", stream=rolling)
            assert rolled == NpcClassLevel(roll=class_roll, class_id=CLASS_LEVEL_ROWS[class_roll][0], level=level)
            assert rolling.export_state() == probe.export_state()

    def test_an_expert_roll_uses_the_rows_expert_dice(self):
        seen = set()
        for seed in range(400):
            rolled = roll_npc_class_and_level("expert", stream=stream(seed))
            class_id, _, expert_dice = CLASS_LEVEL_ROWS[rolled.roll]
            bonus = int(expert_dice.split("+")[1])
            assert rolled.class_id == class_id
            assert bonus + 1 <= rolled.level <= bonus + 6
            assert rolled.level <= load_classes().get(class_id).max_level
            seen.add(rolled.roll)
        assert seen == set(range(1, 9))

    def test_every_basic_class_and_level_comes_up(self):
        seen = {
            (rolled.class_id, rolled.level)
            for rolled in (roll_npc_class_and_level("basic", stream=stream(seed)) for seed in range(600))
        }
        assert seen == {(class_id, level) for class_id in CLASS_IDS for level in (1, 2, 3)}

    @pytest.mark.parametrize("kind", ["Basic", "", "high", None])
    def test_an_unknown_kind_raises_and_takes_no_draw(self, kind):
        rolling = stream(3)
        before = rolling.export_state()
        with pytest.raises(ValueError, match="kind must be"):
            roll_npc_class_and_level(kind, stream=rolling)
        assert rolling.export_state() == before


class TestGenerateNpcAdventurer:
    def test_every_class_at_every_level(self):
        for class_id in CLASS_IDS:
            definition = load_classes().get(class_id)
            for level in range(1, definition.max_level + 1):
                adventurer = generate_npc_adventurer(class_id, level, stream=stream(level))
                assert (adventurer.class_id, adventurer.level) == (class_id, level)
                assert adventurer.race == definition.race
                assert adventurer.xp == definition.row(level).xp
                assert adventurer.max_hp >= definition.row(level).hit_dice.count
                assert adventurer.current_hp == adventurer.max_hp
                assert adventurer.name == f"{definition.name} adventurer"
                assert adventurer.id is None
                assert not adventurer.conditions

    def test_the_kit_is_a_basic_partys_whatever_the_level(self):
        for class_id, level in (("fighter", 1), ("fighter", 9), ("cleric", 7), ("dwarf", 12)):
            adventurer = generate_npc_adventurer(class_id, level, stream=stream(1))
            assert "chainmail" in item_ids(adventurer)
            assert "plate_mail" not in item_ids(adventurer)
            assert adventurer.inventory.worn_armour is not None
            assert adventurer.inventory.wielded
            for supply in ("rations_standard", "waterskin", "torch"):
                assert supply in item_ids(adventurer)
        thief = generate_npc_adventurer("thief", 2, stream=stream(1))
        assert sorted(item_ids(thief)) == [
            "leather",
            "rations_standard",
            "sword",
            "thieves_tools",
            "torch",
            "waterskin",
        ]

    def test_it_carries_no_coins_and_nothing_with_an_instance_id(self):
        for class_id in CLASS_IDS:
            for seed in range(10):
                adventurer = generate_npc_adventurer(class_id, 3, stream=stream(seed))
                assert adventurer.inventory.purse.value_cp == 0
                assert not adventurer.inventory.valuables
                assert not any(
                    isinstance(instance, MagicItemInstance) for instance in adventurer.inventory.all_instances()
                )

    def test_a_caster_memorizes_a_spell_for_each_slot(self):
        catalog = load_classes()
        for class_id, level in (("cleric", 2), ("cleric", 6), ("magic_user", 1), ("magic_user", 5), ("elf", 3)):
            definition = catalog.get(class_id)
            adventurer = generate_npc_adventurer(class_id, level, stream=stream(level))
            assert len(adventurer.memorized_spells) == sum(definition.row(level).spell_slots)
            profile = caster_profile(definition)
            assert profile is not None
            if profile.kind == "arcane":
                assert set(adventurer.spell_book) == {spell.spell_id for spell in adventurer.memorized_spells}
        for class_id in ("fighter", "dwarf", "halfling", "thief"):
            assert generate_npc_adventurer(class_id, 3, stream=stream(1)).memorized_spells == ()
        assert generate_npc_adventurer("cleric", 1, stream=stream(1)).memorized_spells == ()

    def test_the_alignment_is_rolled_first_when_none_is_passed(self):
        bands = load_encounter_tables().npc_alignment
        for seed in range(60):
            rolled = generate_npc_adventurer("fighter", 2, stream=stream(seed))
            probe = stream(seed)
            alignment_roll = probe.randbelow(6) + 1
            band = next(band for band in bands if band.roll_min <= alignment_roll <= band.roll_max)
            given = generate_npc_adventurer("fighter", 2, stream=probe, alignment=Alignment(band.alignment))
            assert rolled.alignment.value == band.alignment
            assert rolled.model_dump(mode="json") == given.model_dump(mode="json")

    def test_a_passed_alignment_takes_no_alignment_draw(self):
        seen = set()
        for seed in range(60):
            adventurer = generate_npc_adventurer("thief", 1, stream=stream(seed), alignment=Alignment.CHAOTIC)
            assert adventurer.alignment is Alignment.CHAOTIC
            seen.add(generate_npc_adventurer("thief", 1, stream=stream(seed)).alignment)
        assert seen == set(Alignment)
        as_text = generate_npc_adventurer("thief", 1, stream=stream(1), alignment="lawful")
        assert as_text.alignment is Alignment.LAWFUL

    def test_the_id_and_the_name_are_the_callers(self):
        allocator = IdAllocator()
        adventurer = generate_npc_adventurer(
            "elf", 2, stream=stream(8), id=allocator.allocate("npc"), name="Aelfwyn the Grey"
        )
        assert (adventurer.id, adventurer.name) == ("npc-0001", "Aelfwyn the Grey")

    def test_the_same_seed_gives_the_same_adventurer(self):
        first = generate_npc_adventurer("magic_user", 3, stream=stream(21))
        second = generate_npc_adventurer("magic_user", 3, stream=stream(21))
        assert first.model_dump(mode="json") == second.model_dump(mode="json")
        other = generate_npc_adventurer("magic_user", 3, stream=stream(22))
        assert first.model_dump(mode="json") != other.model_dump(mode="json")

    def test_the_first_adventurer_of_a_stream_is_locked(self):
        adventurer = generate_npc_adventurer("fighter", 2, stream=stream(5, NPC_PARTY_STREAM), name="Wulf")
        assert (adventurer.alignment.value, adventurer.max_hp, adventurer.armour_class) == ("neutral", 10, 3)
        assert {ability.value: score for ability, score in adventurer.scores.items()} == {
            "str": 16,
            "int": 10,
            "wis": 11,
            "dex": 13,
            "con": 8,
            "cha": 6,
        }

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"class_id": "paladin", "level": 1}, "unknown class id"),
            ({"class_id": "", "level": 1}, "unknown class id"),
            ({"class_id": "fighter", "level": 0}, "fighter levels are 1-14"),
            ({"class_id": "fighter", "level": -1}, "fighter levels are 1-14"),
            ({"class_id": "fighter", "level": 15}, "fighter levels are 1-14"),
            ({"class_id": "halfling", "level": 9}, "halfling levels are 1-8"),
            ({"class_id": "fighter", "level": 1, "name": ""}, "name must be"),
            ({"class_id": "fighter", "level": 1, "name": "   "}, "name must be"),
            ({"class_id": "fighter", "level": 1, "name": 7}, "name must be"),
            ({"class_id": "fighter", "level": 1, "name": ["Wulf"]}, "name must be"),
            ({"class_id": "fighter", "level": 1, "alignment": "evil"}, "evil"),
            ({"class_id": "fighter", "level": 1, "alignment": 3}, "3"),
            ({"class_id": None, "level": 1}, "class_id must be a string"),
            ({"class_id": 4, "level": 1}, "class_id must be a string"),
            ({"class_id": ["fighter"], "level": 1}, "class_id must be a string"),
            ({"class_id": "fighter", "level": 2.0}, "level must be an integer"),
            ({"class_id": "fighter", "level": "2"}, "level must be an integer"),
            ({"class_id": "fighter", "level": None}, "level must be an integer"),
            ({"class_id": "fighter", "level": True}, "level must be an integer"),
            ({"class_id": "fighter", "level": 1, "id": ""}, "id must be"),
            ({"class_id": "fighter", "level": 1, "id": 12}, "id must be"),
            ({"class_id": "fighter", "level": 1, "id": ["npc-1"]}, "id must be"),
            ({"class_id": "fighter", "level": 1, "kit": None}, "kit must be"),
            ({"class_id": "fighter", "level": 1, "kit": 0}, "kit must be"),
            ({"class_id": "fighter", "level": 1, "kit": "basic"}, "kit must be"),
            ({"class_id": "fighter", "level": 1, "scores": [9, 16, 12, 13, 10, 14]}, "scores must map"),
            ({"class_id": "fighter", "level": 1, "scores": "high"}, "scores must map"),
            ({"class_id": "fighter", "level": 1, "scores": {}}, "missing"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "luck": 9}}, "isn't an ability"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, 3: 9}}, "isn't an ability"),
            (
                {"class_id": "fighter", "level": 1, "scores": {k: v for k, v in SCORES.items() if k != "cha"}},
                "missing \\['cha'\\]",
            ),
            (
                {"class_id": "fighter", "level": 1, "scores": {**SCORES, "str": 2}},
                "str must be an integer from 3 to 18",
            ),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "con": 19}}, "con must be an integer"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "dex": 13.0}}, "dex must be an integer"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "wis": "12"}}, "wis must be an integer"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "int": True}}, "int must be an integer"),
            ({"class_id": "fighter", "level": 1, "scores": {**SCORES, "cha": None}}, "cha must be an integer"),
        ],
    )
    def test_a_bad_argument_raises_and_takes_no_draw(self, arguments, message):
        rolling = stream(6)
        before = rolling.export_state()
        with pytest.raises(ValueError, match=message):
            generate_npc_adventurer(stream=rolling, **arguments)
        assert rolling.export_state() == before


class TestScoresAndKitOfTheCallers:
    def test_passed_scores_are_the_adventurers_in_the_srds_order(self):
        shuffled = {key: SCORES[key] for key in ("cha", "con", "dex", "wis", "int", "str")}
        adventurer = generate_npc_adventurer("magic_user", 2, stream=stream(4), scores=shuffled)
        assert list(adventurer.scores) == list(AbilityScore)
        assert {ability.value: score for ability, score in adventurer.scores.items()} == SCORES
        by_enum = generate_npc_adventurer(
            "magic_user", 2, stream=stream(4), scores={AbilityScore(key): score for key, score in SCORES.items()}
        )
        assert by_enum.model_dump(mode="json") == adventurer.model_dump(mode="json")

    def test_the_adventurer_has_a_copy_of_the_passed_scores(self):
        passed = dict(SCORES)
        adventurer = generate_npc_adventurer("thief", 1, stream=stream(4), scores=passed)
        passed["str"] = 18
        assert adventurer.scores[AbilityScore.STR] == 9

    def test_passed_scores_are_not_checked_against_the_class_minimums(self):
        weak = {**SCORES, "con": 3, "dex": 3, "int": 3}
        for class_id in ("dwarf", "elf", "halfling"):
            assert generate_npc_adventurer(class_id, 1, stream=stream(2), scores=weak).class_id == class_id

    @pytest.mark.parametrize("seed", range(20))
    @pytest.mark.parametrize(("class_id", "level"), [("fighter", 3), ("cleric", 4), ("magic_user", 2), ("thief", 1)])
    def test_the_draw_order_for_each_combination(self, seed, class_id, level):
        # Nothing passed: the alignment d6, the six scores, the hit dice, and then the spells.
        rolling = stream(seed)
        rolled = generate_npc_adventurer(class_id, level, stream=rolling)
        everything = rolled.model_dump(mode="json")
        end = rolling.export_state()

        # The alignment passed: the function starts at the scores.
        skipped = stream(seed)
        skipped.randbelow(6)
        with_alignment = generate_npc_adventurer(class_id, level, stream=skipped, alignment=rolled.alignment)
        assert with_alignment.model_dump(mode="json") == everything
        assert skipped.export_state() == end

        # The alignment and the scores passed: the function starts at the first hit die.
        skipped = stream(seed)
        skipped.randbelow(6)
        assert roll_ability_scores(skipped).scores == rolled.scores
        with_both = generate_npc_adventurer(
            class_id, level, stream=skipped, alignment=rolled.alignment, scores=rolled.scores
        )
        assert with_both.model_dump(mode="json") == everything
        assert skipped.export_state() == end

        # The scores passed alone: the alignment d6, and then the first hit die.
        alone = stream(seed)
        with_scores = generate_npc_adventurer(class_id, level, stream=alone, scores=SCORES)
        probe = stream(seed)
        alignment_roll = probe.randbelow(6) + 1
        band = next(
            band for band in load_encounter_tables().npc_alignment if band.roll_min <= alignment_roll <= band.roll_max
        )
        same = generate_npc_adventurer(
            class_id, level, stream=probe, alignment=Alignment(band.alignment), scores=SCORES
        )
        assert with_scores.model_dump(mode="json") == same.model_dump(mode="json")
        assert alone.export_state() == probe.export_state()

    def test_with_the_alignment_and_the_scores_passed_the_first_draw_is_the_first_hit_die(self):
        for seed in range(40):
            probe = stream(seed)
            first_die = probe.randbelow(8) + 1
            rolling = stream(seed)
            fighter = generate_npc_adventurer(
                "fighter", 1, stream=rolling, alignment=Alignment.NEUTRAL, scores={**SCORES, "con": 16}
            )
            assert fighter.max_hp == first_die + 2
            assert rolling.export_state() == probe.export_state()

    @pytest.mark.parametrize("class_id", CLASS_IDS)
    def test_without_the_kit_the_inventory_is_empty_and_no_draw_changes(self, class_id):
        kitted_stream, bare_stream = stream(9), stream(9)
        kitted = generate_npc_adventurer(class_id, 3, stream=kitted_stream)
        bare = generate_npc_adventurer(class_id, 3, stream=bare_stream, kit=False)
        assert list(bare.inventory.all_instances()) == []
        assert bare.inventory.worn_armour is None and not bare.inventory.wielded
        assert bare.inventory.purse.value_cp == 0
        kitted_dump, bare_dump = kitted.model_dump(mode="json"), bare.model_dump(mode="json")
        del kitted_dump["inventory"], bare_dump["inventory"]
        assert bare_dump == kitted_dump
        assert bare_stream.export_state() == kitted_stream.export_state()

    @pytest.mark.parametrize("stated", [1, 2, 9, 10, 11, 30])
    def test_stated_hit_points_go_on_in_the_documented_order(self, stated):
        # The fighter rolls 10 hit points, so the stated values are below, at, and above the rolled ones.
        adventurer = generate_npc_adventurer("fighter", 2, stream=stream(5, NPC_PARTY_STREAM))
        assert adventurer.max_hp == adventurer.current_hp == 10
        adventurer.current_hp = min(adventurer.current_hp, stated)
        adventurer.max_hp = stated
        adventurer.current_hp = stated
        assert (adventurer.max_hp, adventurer.current_hp) == (stated, stated)

    def test_a_session_takes_an_adventurer_with_scores_and_no_kit(self):
        session = GameSession.new(build_party(), build_adventure(), seed=4)
        adventurer = generate_npc_adventurer(
            "cleric", 2, stream=stream(3), alignment=Alignment.LAWFUL, name="Orla", scores=SCORES, kit=False
        )
        result = session.execute(AddMember(character=adventurer))
        assert result.accepted, result.rejections
        member = session.party.members[-1]
        assert (member.name, member.scores[AbilityScore.INT]) == ("Orla", 16)


class TestASessionTakesTheAdventurer:
    def test_add_member_accepts_one_as_it_is(self):
        session = GameSession.new(build_party(), build_adventure(), seed=4)
        states = session.streams.export_states()
        for class_id in CLASS_IDS:
            adventurer = generate_npc_adventurer(class_id, 2, stream=stream(3))
            result = session.execute(AddMember(character=adventurer))
            assert result.accepted, result.rejections
            member = session.party.members[-1]
            assert member.id is not None and member.id.startswith("character-")
            assert (member.class_id, member.level, member.max_hp) == (class_id, 2, adventurer.max_hp)
        # The adventurers were rolled on a stream of the caller's, so the session's streams stand where they did.
        assert session.streams.export_states() == states
