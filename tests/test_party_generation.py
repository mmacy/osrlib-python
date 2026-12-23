"""`generate_party`: a legal, outfitted party of player characters with their spells memorized.

The rulings are in the register's "Generated parties" entries. The SRD's numbers (class requirements, maximum levels,
experience, hit dice, spells by level, item prices, and the spell lists' sizes) are read from the pages in `srd/`.
"""

import re
from collections import Counter
from functools import cache
from pathlib import Path

import pytest

from crawl_fixtures import build_adventure
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import (
    CHARACTER_CREATION_STREAM,
    Character,
    create_character,
    party_from_document,
    party_to_document,
    roll_ability_scores,
    roll_starting_gold,
)
from osrlib.core.effects import Condition, grant_condition
from osrlib.core.events import Visibility
from osrlib.core.items import MAX_LOAD_COINS, ItemInstance, tracked_weight_coins
from osrlib.core.rng import RngStream
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl._hiring import _NAMES
from osrlib.crawl.adventure import PartySpec
from osrlib.crawl.commands import CastSpell, EnterDungeon, PrepareSpells, Rest
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import _CLASS_ORDER, _PARTY_KITS, GeneratedParty, generate_party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_spells
from osrlib.persistence import load_game, save_game

SRD = Path(__file__).resolve().parents[1] / "srd"

PAGES = {
    "cleric": "Cleric",
    "dwarf": "Dwarf",
    "elf": "Elf",
    "fighter": "Fighter",
    "halfling": "Halfling",
    "magic_user": "Magic-User",
    "thief": "Thief",
}

RULES = Ruleset()


def stream(seed: int) -> RngStream:
    return RngStream.from_seed_material(seed, CHARACTER_CREATION_STREAM)


def roll(seed: int, count: int | None = None, level: int | None = None, **options) -> GeneratedParty:
    return generate_party(count, level, ruleset=options.pop("ruleset", RULES), stream=stream(seed), **options)


def friend(name: str, class_id: str, seed: int = 99) -> Character:
    return create_character(
        name=name, class_id=class_id, alignment=Alignment.LAWFUL, ruleset=RULES, stream=stream(seed)
    ).character


class SrdClass:
    """A class page's numbers: the minimum scores, the highest level, and each level's row."""

    def __init__(self, class_id: str) -> None:
        text = (SRD / f"{PAGES[class_id]}.md").read_text(encoding="utf-8")
        requirements = re.search(r"^\| Requirements \| (.*) \|$", text, re.MULTILINE)
        maximum = re.search(r"^\| Maximum level \| (\d+) \|$", text, re.MULTILINE)
        assert requirements and maximum
        self.minimums = {
            AbilityScore(ability.lower()): int(score)
            for ability, score in re.findall(r"([A-Z]{3}) (\d+)", requirements[1])
        }
        self.max_level = int(maximum[1])
        section = text[text.index(f"## {PAGES[class_id]} Level Progression") :]
        self.xp: dict[int, int] = {}
        self.hit_dice: dict[int, tuple[int, int, int]] = {}
        self.spells: dict[int, tuple[int, ...]] = {}
        for line in section.splitlines():
            cells = [cell.strip() for cell in line.strip("| ").split("|")]
            if not re.fullmatch(r"\d+", cells[0]):
                continue
            level = int(cells[0])
            dice = re.fullmatch(r"(\d+)d(\d+)(?:\+(\d+))?\*?", cells[2])
            assert dice
            self.xp[level] = int(cells[1].replace(",", ""))
            self.hit_dice[level] = (int(dice[1]), int(dice[2]), int(dice[3] or 0))
            self.spells[level] = tuple(0 if cell == "—" else int(cell) for cell in cells[9:])


@cache
def srd_class(class_id: str) -> SrdClass:
    return SrdClass(class_id)


@cache
def srd_prices() -> dict[str, int]:
    """The price of each item in the SRD's weapon, armour, ammunition, and gear tables, by its printed name."""
    prices: dict[str, int] = {}
    for page in ("Weapons_and_Armour.md", "Adventuring_Gear.md"):
        for line in (SRD / page).read_text(encoding="utf-8").splitlines():
            row = [cell.strip() for cell in line.strip("| ").split("|")]
            if len(row) < 2:
                continue
            for cell in row[1:3]:
                if cell == "Free" or re.fullmatch(r"\d+", cell):
                    prices.setdefault(row[0], 0 if cell == "Free" else int(cell))
                    break
    return prices


# The printed name of each item a kit has.
PRINTED = {
    "arrows": "Arrows (quiver of 20)",
    "backpack": "Backpack",
    "chainmail": "Chainmail",
    "dagger": "Dagger",
    "holy_symbol": "Holy symbol",
    "iron_spikes": "Iron spikes (12)",
    "lantern": "Lantern",
    "leather": "Leather",
    "long_bow": "Long bow",
    "mace": "Mace",
    "oil_flask": "Oil (1 flask)",
    "plate_mail": "Plate mail",
    "rations_standard": "Rations (standard, 7 days)",
    "rope": "Rope (50’)",
    "shield": "Shield",
    "short_sword": "Short sword",
    "sling": "Sling",
    "sling_stones": "Sling stones",
    "sword": "Sword",
    "thieves_tools": "Thieves’ tools",
    "tinder_box": "Tinder box (flint & steel)",
    "torch": "Torches (6)",
    "waterskin": "Waterskin",
}


def carried(character: Character) -> dict[str, int]:
    items: Counter[str] = Counter()
    for instance in character.inventory.all_instances():
        assert isinstance(instance, ItemInstance), "a generated character has no magic items"
        items[instance.template.id] += instance.quantity
    return dict(items)


def spent(character: Character) -> int:
    """What the character's gear cost, at the SRD's prices."""
    lots = {"torch": 6, "rations_standard": 7, "iron_spikes": 12, "arrows": 20}
    return sum(
        srd_prices()[PRINTED[item_id]] * quantity // lots.get(item_id, 1)
        for item_id, quantity in carried(character).items()
    )


def check_legal(party: GeneratedParty, level: int) -> None:
    """Assert that every character is one the SRD's numbers allow."""
    for member in party.members:
        character = member.character
        page = srd_class(character.class_id)
        assert character.level == level <= page.max_level
        assert character.xp == page.xp[level]
        assert all(character.scores[ability] >= minimum for ability, minimum in page.minimums.items())
        assert character.current_hp == character.max_hp
        gold = member.gold_roll.total
        assert 30 <= gold <= 180
        assert spent(character) + character.inventory.purse.gp == gold
        for mode in (EncumbranceMode.BASIC, EncumbranceMode.DETAILED):
            assert tracked_weight_coins(character.inventory, mode) <= MAX_LOAD_COINS
            assert character.movement_rate(Ruleset(encumbrance=mode)) > 0
        catalog = load_spells()
        memorized = [catalog.get(copy.spell_id) for copy in character.memorized_spells]
        by_level = Counter(spell.level for spell in memorized)
        slots = page.spells[level]
        assert tuple(by_level[spell_level] for spell_level in range(1, len(slots) + 1)) == slots
        assert len(memorized) == sum(slots)
        spell_list = "cleric" if character.class_id == "cleric" else "magic_user"
        assert all(spell.spell_list == spell_list for spell in memorized)
        assert not any(copy.reversed for copy in character.memorized_spells)
        arcane = character.class_id in ("elf", "magic_user")
        assert character.spell_book == (tuple(spell.id for spell in memorized) if arcane else ())


@pytest.mark.parametrize("level", range(1, 15))
def test_every_party_is_legal_and_a_session_takes_it(level: int):
    adventure = build_adventure(0)
    seen: set[str] = set()
    for seed in range(40):
        party = roll(seed * 100 + level, 7, level)
        check_legal(party, level)
        seen.update(character.class_id for character in party.characters)
        assert party_from_document(party_to_document(party.characters)) == list(party.characters)
        session = GameSession.new(Party(members=list(party.characters)), adventure, seed=seed)
        session.view(Visibility.PLAYER)
        session.view(Visibility.REFEREE)
    assert seen == {class_id for class_id in PAGES if srd_class(class_id).max_level >= level}


def test_a_saved_session_with_a_generated_party_loads_and_saves_the_same():
    session = GameSession.new(Party(members=list(roll(1, level=5).characters)), build_adventure(0), seed=1)
    document = save_game(session)
    assert save_game(load_game(document)) == document


class TestSizeAndLevel:
    def test_the_srd_names_the_ideal_size(self):
        page = (SRD / "Party_Organisation.md").read_text(encoding="utf-8")
        assert "The ideal size of a group is between 6 and 8 characters" in page

    @pytest.mark.parametrize(
        ("spec", "size", "level"),
        [
            (None, 6, 1),
            (PartySpec(min_level=1, max_level=3), 6, 1),
            (PartySpec(min_level=2, max_level=3, min_size=4), 4, 2),
            (PartySpec(min_level=4, max_level=4, min_size=8, max_size=10), 8, 4),
            (PartySpec(min_level=1, max_level=1, max_size=5), 5, 1),
            (PartySpec(min_level=1, max_level=1, max_size=6), 6, 1),
            (PartySpec(min_level=1, max_level=1, max_size=9), 6, 1),
        ],
    )
    def test_the_defaults(self, spec, size, level):
        party = roll(3, party_spec=spec)
        assert [character.level for character in party.characters] == [level] * size

    def test_the_arguments_win_over_the_spec(self):
        spec = PartySpec(min_level=4, max_level=6, min_size=8)
        assert [character.level for character in roll(3, 2, 5, party_spec=spec).characters] == [5, 5]

    def test_members_count_toward_the_default_size(self):
        friends = [friend("Hild", "fighter"), friend("Osric", "cleric")]
        assert len(roll(3, members=friends).characters) == 4
        assert len(roll(3, 5, members=friends).characters) == 5

    def test_a_full_party_gets_nobody(self):
        friends = [friend(f"Friend {number}", "fighter") for number in range(7)]
        assert roll(3, members=friends).characters == ()
        assert roll(3, 0, members=friends).characters == ()


class TestClasses:
    def test_the_order(self):
        assert _CLASS_ORDER == ("fighter", "cleric", "magic_user", "thief", "dwarf", "elf", "halfling")

    @pytest.mark.parametrize("seed", range(60))
    def test_each_takes_the_scarcest_class_open_to_them(self, seed):
        counts = dict.fromkeys(_CLASS_ORDER, 0)
        for character in roll(seed, 12, 9).characters:
            allowed = [
                class_id
                for class_id in _CLASS_ORDER
                if srd_class(class_id).max_level >= 9
                and all(character.scores[ability] >= low for ability, low in srd_class(class_id).minimums.items())
            ]
            fewest = min(counts[class_id] for class_id in allowed)
            assert character.class_id == next(class_id for class_id in allowed if counts[class_id] == fewest)
            counts[character.class_id] += 1

    def test_a_party_of_four_always_has_the_four_open_classes(self):
        for seed in range(100):
            assert [c.class_id for c in roll(seed, 4).characters] == ["fighter", "cleric", "magic_user", "thief"]


class TestMembersAlreadyInTheParty:
    def test_the_spread_starts_from_their_classes(self):
        friends = [friend("Hild", "fighter"), friend("Wat", "thief")]
        assert [c.class_id for c in roll(4, 2, members=friends).characters] == ["cleric", "magic_user"]

    def test_they_are_unchanged_and_left_out_of_the_result(self):
        friends = [friend("Hild", "fighter"), friend("Wat", "thief")]
        before = party_to_document(friends)
        party = roll(4, members=friends)
        assert party_to_document(friends) == before
        assert not any(character is member for character in party.characters for member in friends)

    @pytest.mark.parametrize("seed", range(30))
    def test_they_change_no_score_gold_or_alignment(self, seed):
        alone = roll(seed, 4, 3)
        joined = roll(seed, 4, 3, members=[friend("Hild", "fighter"), friend("Wat", "thief")])
        assert [m.ability_rolls for m in alone.members] == [m.ability_rolls for m in joined.members]
        assert [m.gold_roll for m in alone.members] == [m.gold_roll for m in joined.members]
        assert alone.alignment == joined.alignment

    def test_a_dead_member_counts(self):
        fallen = friend("Hild", "fighter")
        fallen.current_hp = 0
        grant_condition(fallen, Condition.DEAD, None)
        assert roll(4, 1, members=[fallen]).characters[0].class_id == "cleric"


class TestScores:
    @pytest.mark.parametrize("method", ["3d6", "4d6_drop_lowest"])
    def test_they_stay_as_rolled_by_the_rulesets_method(self, method):
        rules = Ruleset(ability_score_method=method)
        party = roll(5, 3, ruleset=rules)
        dice = stream(5)
        dice.randbelow(6)  # the alignment
        expected = [roll_ability_scores(dice, method=method) for _ in range(3)]
        assert [member.ability_rolls for member in party.members] == expected
        assert [roll_starting_gold(dice) for _ in range(3)] == [member.gold_roll for member in party.members]
        assert all(member.character.scores == member.ability_rolls.scores for member in party.members)

    def test_sub_par_scores_stand_and_a_high_int_brings_no_languages(self):
        members = [member for seed in range(100) for member in roll(seed).members]
        assert any(member.ability_rolls.sub_par for member in members)
        assert any(member.character.scores[AbilityScore.INT] >= 13 for member in members)
        assert all(member.character.extra_languages == () for member in members)

    def test_the_hit_point_options(self):
        for seed in range(30):
            rerolled = roll(seed, ruleset=Ruleset(hp_reroll_at_first_level=True))
            assert all(member.hit_point_roll.rolls[-1] >= 3 for member in rerolled.members)
        most = roll(1, 4, ruleset=Ruleset(max_hp_at_first_level=True))
        for member in most.members:
            _, die, _ = srd_class(member.character.class_id).hit_dice[1]
            assert member.hit_point_roll.maximized
            assert member.character.max_hp == max(1, die + member.character.hit_point_modifier)


class TestAlignment:
    def test_the_d6_is_the_npc_table(self):
        page = (SRD / "Adventuring_Parties.md").read_text(encoding="utf-8")
        table = page[page.index("## NPC Adventurer Alignment") :]
        rows: dict[int, str] = {}
        for low, high, name in re.findall(r"^\| (\d)[–-](\d) \| (\w+) \|", table, re.MULTILINE):
            rows |= dict.fromkeys(range(int(low), int(high) + 1), name.lower())
        assert sorted(rows) == [1, 2, 3, 4, 5, 6]
        seen = set()
        for seed in range(30):
            die = stream(seed).randbelow(6) + 1
            party = roll(seed)
            assert party.alignment.value == rows[die]
            assert {character.alignment for character in party.characters} == {party.alignment}
            seen.add(die)
        assert seen == set(rows)

    def test_a_given_alignment_changes_nothing_else(self):
        drawn, given = roll(8), roll(8, alignment=Alignment.LAWFUL)
        assert drawn.alignment is not Alignment.LAWFUL
        assert given.alignment is Alignment.LAWFUL
        for one, other in zip(drawn.characters, given.characters, strict=True):
            assert one.model_dump(exclude={"alignment"}) == other.model_dump(exclude={"alignment"})
            assert other.alignment is Alignment.LAWFUL


class TestNames:
    def test_they_come_from_the_applicants_list_without_repeats(self):
        for seed in range(50):
            names = [character.name for character in roll(seed, 10, members=[friend("Aldith", "fighter")]).characters]
            assert set(names) <= set(_NAMES) - {"Aldith"}
            assert len(set(names)) == 10

    @pytest.mark.parametrize("names", [["Ann"], ["Ann", "Bo", "Cy"], ["Ann", "Bo", "Cy", "Di", "Ed"], list(_NAMES[:3])])
    def test_a_list_changes_no_roll(self, names):
        for seed in range(30):
            plain_stream, named_stream = stream(seed), stream(seed)
            plain = generate_party(3, 4, ruleset=RULES, stream=plain_stream)
            named = generate_party(3, 4, ruleset=RULES, stream=named_stream, names=names)
            for one, other in zip(plain.members, named.members, strict=True):
                assert one.model_dump(exclude={"character": {"name"}}) == other.model_dump(
                    exclude={"character": {"name"}}
                )
            assert plain_stream.export_state() == named_stream.export_state()
            assert [character.name for character in named.characters][: len(names)] == names[:3]

    def test_a_short_list_names_the_first_and_never_doubles_a_drawn_name(self):
        for seed in range(100):
            drawn = [character.name for character in roll(seed, 4).characters]
            names = [character.name for character in roll(seed, 4, names=[drawn[3]]).characters]
            assert names[0] == drawn[3]
            assert names[1:3] == drawn[1:3]
            assert len(set(names)) == 4

    def test_a_party_larger_than_the_list(self):
        names = [character.name for character in roll(1, 45, members=[friend("Adventurer 41", "thief")]).characters]
        assert set(names[:40]) == set(_NAMES)
        assert names[40:] == [f"Adventurer {number}" for number in range(42, 47)]


class TestKits:
    def test_every_item_costs_what_the_srd_prints(self):
        equipment = load_equipment()
        ids = {item_id for kit in _PARTY_KITS.values() for line in kit for choice in line for item_id, _ in choice}
        assert ids == set(PRINTED)
        assert {item_id: equipment.get(item_id).cost_gp for item_id in ids} == {
            item_id: srd_prices()[PRINTED[item_id]] for item_id in ids
        }

    @pytest.mark.parametrize(
        ("class_id", "gold", "ids"),
        [
            ("fighter", 30, "sword torch tinder_box rations_standard waterskin shield"),
            ("fighter", 40, "sword torch tinder_box rations_standard waterskin leather"),
            ("fighter", 60, "sword torch tinder_box rations_standard waterskin chainmail"),
            ("dwarf", 80, "sword torch tinder_box rations_standard waterskin plate_mail"),
            (
                "dwarf",
                180,
                "sword torch tinder_box rations_standard waterskin plate_mail shield sling sling_stones backpack "
                "iron_spikes rope",
            ),
            ("cleric", 30, "mace holy_symbol"),
            ("cleric", 40, "mace holy_symbol torch tinder_box rations_standard waterskin"),
            ("cleric", 110, "mace holy_symbol torch tinder_box rations_standard waterskin plate_mail shield"),
            ("magic_user", 30, "dagger torch tinder_box rations_standard waterskin lantern oil_flask iron_spikes"),
            (
                "magic_user",
                40,
                "dagger torch tinder_box rations_standard waterskin lantern oil_flask backpack iron_spikes rope",
            ),
            ("thief", 30, "dagger thieves_tools torch waterskin"),
            (
                "thief",
                100,
                "dagger thieves_tools torch tinder_box rations_standard waterskin leather sword sling sling_stones "
                "backpack iron_spikes rope",
            ),
            ("elf", 80, "sword torch tinder_box rations_standard waterskin plate_mail"),
            (
                "elf",
                130,
                "sword torch tinder_box rations_standard waterskin plate_mail long_bow arrows backpack",
            ),
            ("elf", 30, "sword torch tinder_box rations_standard waterskin shield"),
            (
                "halfling",
                30,
                "short_sword sling sling_stones torch tinder_box rations_standard waterskin shield iron_spikes",
            ),
            (
                "halfling",
                90,
                "short_sword sling sling_stones torch tinder_box rations_standard waterskin plate_mail shield "
                "iron_spikes",
            ),
        ],
    )
    def test_what_each_class_buys_with_its_gold(self, class_id, gold, ids):
        for seed in range(3000):
            for member in roll(seed, 7).members:
                if member.character.class_id == class_id and member.gold_roll.total == gold:
                    assert set(carried(member.character)) == set(ids.split())
                    return
        pytest.fail(f"no {class_id} rolled {gold} gp")

    def test_what_everyone_can_afford_is_there_and_in_use(self):
        for seed in range(150):
            for character in roll(seed, 7).characters:
                have = carried(character)
                assert character.inventory.wielded[0].template.id in ("sword", "short_sword", "mace", "dagger")
                if character.class_id == "cleric":
                    assert "holy_symbol" in have
                if character.class_id == "thief":
                    assert "thieves_tools" in have
                if "sling" in have:
                    assert have["sling_stones"] == 20
                loose = {item.template.id for item in character.inventory.items}
                assert not loose & {"sword", "short_sword", "mace", "dagger", "sling", "long_bow", "shield"}
                assert not loose & {"plate_mail", "chainmail", "leather"}
                assert not {"long_bow", "shield"} <= set(have)


class TestAboveFirstLevel:
    @pytest.mark.parametrize("level", [1, 5, 9, 12, 14])
    def test_hit_points_are_the_dice_of_each_level(self, level):
        for seed in range(30):
            for member in roll(seed, 7, level).members:
                character = member.character
                page = srd_class(character.class_id)
                assert len(member.level_ups) == level - 1
                modifier = character.hit_point_modifier
                total = max(1, member.hit_point_roll.rolls[0] + modifier)
                for gain in member.level_ups:
                    count, die, bonus = page.hit_dice[gain.new_level]
                    before, _, bonus_before = page.hit_dice[gain.new_level - 1]
                    if count > before:
                        assert gain.hp_roll is not None and 1 <= gain.hp_roll <= die
                        total += max(1, gain.hp_roll + modifier)
                    else:
                        assert gain.hp_roll is None
                        total += bonus - bonus_before
                assert character.max_hp == total

    def test_a_class_that_stops_short_is_closed(self):
        assert srd_class("halfling").max_level == 8
        assert not any(c.class_id == "halfling" for seed in range(60) for c in roll(seed, 8, 9).characters)
        assert any(c.class_id == "halfling" for seed in range(60) for c in roll(seed, 8, 8).characters)


class TestSpells:
    def test_the_srd_says_nothing_of_a_new_character(self):
        page = (SRD / "Spells.md").read_text(encoding="utf-8")
        assert "A spell caster can memorize new spells once a day, after an uninterrupted night’s sleep." in page

    def test_different_spells_fill_every_slot(self):
        for level in (1, 2, 6, 14):
            for seed in range(30):
                for character in roll(seed, 6, level).characters:
                    ids = [copy.spell_id for copy in character.memorized_spells]
                    assert len(ids) == len(set(ids))
                    slots = srd_class(character.class_id).spells[level]
                    assert len(ids) == sum(slots)

    def test_the_draw_reaches_every_first_level_spell(self):
        for class_id, spell_list, level in (("magic_user", "magic_user", 1), ("cleric", "cleric", 2)):
            seen = {
                copy.spell_id
                for seed in range(200)
                for character in roll(seed, 3, level).characters
                if character.class_id == class_id
                for copy in character.memorized_spells
            }
            assert seen == {spell.id for spell in load_spells().by_list(spell_list, 1)}

    @pytest.mark.parametrize(
        ("class_id", "level", "spell_id", "mode"),
        [("magic_user", 1, "light_mu", "illuminate"), ("cleric", 2, "light_c", "illuminate")],
    )
    def test_a_caster_casts_with_no_rest_first(self, class_id, level, spell_id, mode):
        for seed in range(200):
            party = roll(seed, 3, level)
            caster = next(character for character in party.characters if character.class_id == class_id)
            if MemorizedSpell(spell_id=spell_id) in caster.memorized_spells:
                break
        else:
            pytest.fail("no caster drew the spell")
        session = GameSession.new(Party(members=list(party.characters)), build_adventure(0), seed=1)
        assert session.execute(EnterDungeon(dungeon_id=session.adventure.dungeons[0].id)).accepted
        cast = CastSpell(character_id=caster.id, spell_id=spell_id, mode=mode, targets=(caster.id,))
        result = session.execute(cast)
        assert result.accepted, result.rejections
        assert result.events[0].code == "magic.cast.cast"
        assert caster.memorized_spells == ()
        assert [r.code for r in session.execute(cast).rejections] == ["magic.cast.not_memorized"]

    def test_preparing_again_still_takes_a_nights_sleep(self):
        party = roll(1, 3)
        mage = party.characters[2]
        session = GameSession.new(Party(members=list(party.characters)), build_adventure(0), seed=1)
        prepare = PrepareSpells(character_id=mage.id, selections=(MemorizedSpell(spell_id=mage.spell_book[0]),))
        assert [r.code for r in session.execute(prepare).rejections] == ["magic.memorize.needs_sleep"]
        assert session.execute(Rest(kind="night")).accepted
        assert session.execute(prepare).accepted

    def test_a_character_made_by_hand_has_nothing_memorized(self):
        made = create_character(
            name="Miri",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=RULES,
            stream=stream(3),
            starting_spell_ids=["sleep"],
        ).character
        assert made.memorized_spells == ()


class TestDeterminism:
    def test_the_same_seed_gives_the_same_party(self):
        assert roll(7, 6, 4) == roll(7, 6, 4)
        assert roll(7, 6, 4) != roll(8, 6, 4)

    def test_a_pinned_party(self):
        assert [
            (c.name, c.class_id, c.max_hp, c.inventory.purse.gp, [copy.spell_id for copy in c.memorized_spells])
            for c in roll(7, level=2).characters
        ] == PINNED


# A party that changes here is a party that every client's seeds change with.
PINNED = [
    ("Kell", "fighter", 15, 0, []),
    ("Runa", "cleric", 7, 0, ["purify_food_and_water"]),
    ("Berold", "magic_user", 5, 94, ["floating_disc", "read_magic"]),
    ("Alaric", "thief", 7, 43, []),
    ("Ivo", "dwarf", 7, 11, []),
    ("Lysa", "elf", 5, 3, ["floating_disc", "charm_person"]),
]


class TestRefusals:
    @pytest.mark.parametrize(
        "options",
        [
            {"count": 0},
            {"count": -1},
            {"count": 101},
            {"count": True},
            {"count": 2.0},
            {"count": "2"},
            {"level": 0},
            {"level": 15},
            {"level": True},
            {"level": "1"},
            {"party_spec": PartySpec(min_level=15, max_level=20)},
            {"party_spec": PartySpec(min_level=1, max_level=1, min_size=10**12)},
            {"party_spec": {"min_level": 1, "max_level": 1}},
            {"members": "Hild"},
            {"members": ["Hild"]},
            {"members": None},
            {"alignment": "good"},
            {"names": "Hild"},
            {"names": [""]},
            {"names": ["Hild", "  "]},
            {"names": [3]},
            {"names": None},
            {"ruleset": None},
        ],
    )
    def test_a_bad_argument_draws_nothing(self, options):
        dice = stream(1)
        before = dice.export_state()
        with pytest.raises(ValueError):
            generate_party(**({"ruleset": RULES, "stream": dice} | options))
        assert dice.export_state() == before

    def test_a_stream_is_required(self):
        with pytest.raises(ValueError, match="stream"):
            generate_party(ruleset=RULES, stream=None)

    def test_the_arguments_rescue_a_spec_out_of_range(self):
        spec = PartySpec(min_level=15, max_level=20, min_size=10**12)
        assert len(roll(1, 2, 14, party_spec=spec).characters) == 2
