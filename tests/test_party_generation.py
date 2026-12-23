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
from osrlib.crawl.adventure import PartySpec, TownSpec
from osrlib.crawl.commands import CastSpell, EnterDungeon, PrepareSpells, Rest
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import (
    _CLASS_ORDER,
    _PARTY_KITS,
    GeneratedCharacter,
    GeneratedParty,
    generate_party,
)
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_equipment, load_spells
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


def dead(character: Character) -> Character:
    character.current_hp = 0
    grant_condition(character, Condition.DEAD, None)
    return character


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
        slots = page.spells[level]
        by_level = Counter(spell.level for spell in memorized)
        assert tuple(by_level[spell_level] for spell_level in range(1, len(slots) + 1)) == slots
        assert len(memorized) == sum(slots)
        spell_list = "cleric" if character.class_id == "cleric" else "magic_user"
        assert all(spell.spell_list == spell_list for spell in memorized)
        assert not any(copy.reversed for copy in character.memorized_spells)
        arcane = character.class_id in ("elf", "magic_user")
        book = [catalog.get(spell_id) for spell_id in character.spell_book]
        assert len(set(character.spell_book)) == len(book) == (sum(slots) if arcane else 0)
        if arcane:
            assert Counter(spell.level for spell in book) == by_level
            assert {spell.id for spell in memorized} <= set(character.spell_book)


def applied(spell_list: str, spell_level: int) -> set[str]:
    """The spells of a level that have a mode the catalog doesn't mark as manual."""
    spells = load_spells().by_list(spell_list, spell_level)
    return {spell.id for spell in spells if not all(mode.manual for mode in spell.modes)}


def in_rolled_order(party: GeneratedParty, count: int) -> list[GeneratedCharacter]:
    """The members in the order they were rolled, for a party that was given the names "0", "1", and so on."""
    by_name = {member.character.name: member for member in party.members}
    return [by_name[str(number)] for number in range(count)]


NUMBERS = [str(number) for number in range(100)]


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

    def test_the_dead_dont_count_toward_the_size(self):
        friends = [friend("Hild", "fighter"), dead(friend("Osric", "cleric"))]
        assert len(roll(3, members=friends).characters) == 5
        assert len(roll(3, members=[dead(friend("Osric", "cleric"))]).characters) == 6

    def test_a_spec_never_makes_the_call_raise(self):
        generated = generate_adventure(name="Pit", town=TownSpec(name="Hollin"), seed=1, top_level=15).adventure
        assert generated.party is not None and generated.party.min_level == 15
        assert [c.level for c in roll(3, party_spec=generated.party).characters] == [14] * 6
        vast = PartySpec(min_level=10**9, max_level=10**9, min_size=10**12)
        assert [c.level for c in roll(3, party_spec=vast).characters] == [14] * 100

    def test_one_call_adds_up_to_a_hundred(self):
        assert len(roll(3, 100).characters) == 100
        with pytest.raises(ValueError, match="count"):
            roll(3, 101)

    def test_a_full_party_gets_nobody(self):
        friends = [friend(f"Friend {number}", "fighter") for number in range(7)]
        assert roll(3, members=friends).characters == ()
        assert roll(3, 0, members=friends).characters == ()


class TestClasses:
    def test_the_order(self):
        assert _CLASS_ORDER == ("fighter", "cleric", "magic_user", "thief", "dwarf", "elf", "halfling")

    def test_the_prime_requisites_are_the_srds(self):
        for class_id, page in PAGES.items():
            text = (SRD / f"{page}.md").read_text(encoding="utf-8")
            printed = re.search(r"^\| Prime requisite \| (.*) \|$", text, re.MULTILINE)
            assert printed
            assert tuple(AbilityScore(name.lower()) for name in printed[1].split(" and ")) == PRIMES[class_id]
            assert set(load_classes().get(class_id).prime_requisites) == set(PRIMES[class_id])

    @pytest.mark.parametrize("level", [1, 9, 11])
    @pytest.mark.parametrize("count", [1, 3, 4, 7, 12])
    def test_the_scarcest_class_goes_to_whoever_suits_it_best(self, count, level):
        friends = [friend("Hild", "fighter"), friend("Wat", "dwarf"), dead(friend("Osric", "cleric"))]
        for seed in range(25):
            for members in ([], friends):
                party = in_rolled_order(roll(seed, count, level, names=NUMBERS, members=members), count)
                scores = [member.character.scores for member in party]
                counts = Counter(member.class_id for member in members if member.current_hp > 0)
                waiting = list(range(count))
                expected: dict[int, str] = {}
                while waiting:
                    choices = [
                        (counts[class_id], _CLASS_ORDER.index(class_id), -suits(scores[index], class_id), index)
                        for class_id in _CLASS_ORDER
                        for index in waiting
                        if srd_class(class_id).max_level >= level
                        and all(scores[index][ability] >= low for ability, low in srd_class(class_id).minimums.items())
                    ]
                    _, order, _, index = min(choices)
                    expected[index] = _CLASS_ORDER[order]
                    counts[_CLASS_ORDER[order]] += 1
                    waiting.remove(index)
                assert [member.character.class_id for member in party] == [expected[n] for n in range(count)]

    def test_a_party_of_four_always_has_the_four_open_classes_and_the_strongest_fights(self):
        for seed in range(100):
            for count in (4, 6):
                characters = roll(seed, count).characters
                assert set(_CLASS_ORDER[:4]) <= {character.class_id for character in characters}
                strongest = max(character.scores[AbilityScore.STR] for character in characters)
                fighters = [character for character in characters if character.class_id == "fighter"]
                assert max(fighter.scores[AbilityScore.STR] for fighter in fighters) == strongest

    def test_a_custom_class_counts_as_none_of_the_seven(self):
        warden = load_classes().get("fighter").model_copy(update={"id": "warden", "name": "Warden"})
        custom = friend("Hild", "fighter").model_copy(update={"class_id": "warden", "custom_class": warden})
        assert custom.definition.id == "warden"
        for seed in range(10):
            party = roll(seed, members=[custom])
            assert len(party.characters) == 5
            assert Counter(c.class_id for c in party.characters) == Counter(
                c.class_id for c in roll(seed, 5).characters
            )


PRIMES = {
    "cleric": (AbilityScore.WIS,),
    "dwarf": (AbilityScore.STR,),
    "elf": (AbilityScore.INT, AbilityScore.STR),
    "fighter": (AbilityScore.STR,),
    "halfling": (AbilityScore.DEX, AbilityScore.STR),
    "magic_user": (AbilityScore.INT,),
    "thief": (AbilityScore.DEX,),
}


def suits(scores, class_id: str) -> int:
    return min(scores[ability] for ability in PRIMES[class_id])


class TestMarchingOrder:
    @pytest.mark.parametrize("level", [1, 5])
    def test_best_armour_then_most_hit_points_then_first_rolled(self, level):
        ties = 0
        for seed in range(100):
            party = roll(seed, 10, level, names=NUMBERS)
            keys = [(c.armour_class, -c.max_hp, int(c.name)) for c in party.characters]
            assert keys == sorted(keys)
            ties += len({key[:2] for key in keys}) < len(keys)
        assert ties

    def test_each_entry_has_its_own_characters_dice(self):
        for member in roll(2, 8, 4).members:
            assert member.character.scores == member.ability_rolls.scores
            assert spent(member.character) + member.character.inventory.purse.gp == member.gold_roll.total
            assert member.character.max_hp == member.hit_point_roll.hit_points + sum(
                gain.hp_gained for gain in member.level_ups
            )

    def test_the_session_marches_in_that_order(self):
        party = roll(2)
        session = GameSession.new(Party(members=list(party.characters)), build_adventure(0), seed=1)
        assert [member.name for member in session.party.members] == [c.name for c in party.characters]


def rolled_first(party: GeneratedParty) -> dict[str, tuple]:
    """Each character's scores and gold by the name drawn with them."""
    return {member.character.name: (member.ability_rolls, member.gold_roll) for member in party.members}


class TestIndependence:
    """A character's scores, gold, and name depend on the seed, the score method, and the place in the rolling order."""

    @pytest.mark.parametrize("seed", range(20))
    @pytest.mark.parametrize("method", ["3d6", "4d6_drop_lowest"])
    def test_the_count(self, seed, method):
        rules = Ruleset(ability_score_method=method)
        dice = stream(seed)
        expected = {}
        for _ in range(9):
            scores, gold = roll_ability_scores(dice, method=method), roll_starting_gold(dice)
            free = [name for name in _NAMES if name not in expected]
            expected[free[dice.randbelow(len(free))]] = (scores, gold)
        for count in range(1, 10):
            assert rolled_first(roll(seed, count, ruleset=rules)) == dict(list(expected.items())[:count])

    @pytest.mark.parametrize("seed", range(20))
    def test_the_level(self, seed):
        assert rolled_first(roll(seed, 6)) == rolled_first(roll(seed, 6, 5)) == rolled_first(roll(seed, 6, 14))

    @pytest.mark.parametrize("seed", range(20))
    def test_the_hit_point_options(self, seed):
        plain = rolled_first(roll(seed, 6))
        for options in ({"max_hp_at_first_level": True}, {"hp_reroll_at_first_level": True}):
            assert rolled_first(roll(seed, 6, ruleset=Ruleset(**options))) == plain

    @pytest.mark.parametrize("seed", range(30))
    @pytest.mark.parametrize("count", [None, 4])
    def test_the_members(self, seed, count):
        alone = list(rolled_first(roll(seed, count, names=NUMBERS)).items())
        friends = [friend("Hild", "fighter"), friend("Wat", "thief"), dead(friend("Osric", "cleric"))]
        joined = rolled_first(roll(seed, count, names=NUMBERS, members=friends))
        assert len(joined) == 4
        assert joined == {name: rolls for name, rolls in alone if int(name) < 4}
        # The friends' names aren't on osrlib's list of 40 here, so the drawn names stay too.
        strangers = [friend("Zed", "fighter"), friend("Yan", "thief")]
        drawn = rolled_first(roll(seed, count, members=strangers))
        assert drawn.items() <= rolled_first(roll(seed, 6)).items()

    def test_gold_with_one_member_and_no_count(self):
        alone = in_rolled_order(roll(4, names=NUMBERS), 6)
        joined = in_rolled_order(roll(4, names=NUMBERS, members=[friend("Zed", "fighter")]), 5)
        assert [m.gold_roll.total for m in joined] == [m.gold_roll.total for m in alone][:5]


class TestMembersAlreadyInTheParty:
    def test_the_spread_starts_from_their_classes(self):
        friends = [friend("Hild", "fighter"), friend("Wat", "thief")]
        for seed in range(20):
            assert {c.class_id for c in roll(seed, 2, members=friends).characters} == {"cleric", "magic_user"}

    def test_they_are_unchanged_and_left_out_of_the_result(self):
        friends = [friend("Hild", "fighter"), friend("Wat", "thief")]
        before = party_to_document(friends)
        party = roll(4, members=friends)
        assert party_to_document(friends) == before
        assert len(party.characters) == 4
        assert not any(character is member for character in party.characters for member in friends)

    def test_a_dead_member_leaves_their_class_open_and_keeps_their_name(self):
        assert roll(4, 1, members=[friend("Hild", "fighter")]).characters[0].class_id == "cleric"
        for seed in range(40):
            drawn = roll(seed, 1).characters[0].name
            (new,) = roll(seed, 1, members=[dead(friend(drawn, "fighter"))]).characters
            assert new.class_id == "fighter"
            assert new.name != drawn


class TestScores:
    def test_they_are_the_scores_of_the_character(self):
        assert all(member.character.scores == member.ability_rolls.scores for member in roll(5, 9).members)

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
    def test_the_srd_leaves_it_to_the_player(self):
        page = (SRD / "Creating_a_Character.md").read_text(encoding="utf-8")
        assert "Decide whether your character is Lawful, Neutral, or Chaotic" in page

    def test_the_default_is_lawful(self):
        for seed in range(30):
            party = roll(seed)
            assert party.alignment is Alignment.LAWFUL
            assert {character.alignment for character in party.characters} == {Alignment.LAWFUL}

    @pytest.mark.parametrize("alignment", Alignment)
    def test_a_given_alignment_changes_nothing_else(self, alignment):
        plain, given = roll(8, level=3), roll(8, level=3, alignment=alignment)
        assert given.alignment is alignment
        for one, other in zip(plain.characters, given.characters, strict=True):
            assert one.model_dump(exclude={"alignment"}) == other.model_dump(exclude={"alignment"})
            assert other.alignment is alignment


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
            assert set(names[:3]) <= {character.name for character in named.characters}

    def test_they_go_out_in_the_order_of_rolling(self):
        party = roll(6, 5, names=NUMBERS)
        dice = stream(6)
        for place, member in enumerate(in_rolled_order(party, 5)):
            assert member.ability_rolls == roll_ability_scores(dice)
            roll_starting_gold(dice)
            dice.randbelow(40 - place)  # the name, which is drawn and not used

    def test_a_short_list_never_doubles_a_drawn_name(self):
        for seed in range(100):
            drawn = [name for name in rolled_first(roll(seed, 4))]
            for given in drawn:
                names = [character.name for character in roll(seed, 4, names=[given]).characters]
                assert given in names
                assert len(set(names)) == 4

    def test_a_taken_name_is_replaced_by_the_first_free_one_on_the_list(self):
        def names(count, *members):
            rolled = roll(2, count, members=members)
            dice = stream(2)
            by_scores = {repr(member.ability_rolls): member.character.name for member in rolled.members}
            order = []
            for place in range(count):
                order.append(by_scores[repr(roll_ability_scores(dice))])
                roll_starting_gold(dice)
                dice.randbelow(40 - place)  # the name
            return order

        assert names(4) == ["Nessa", "Sunniva", "Varek", "Aldith"]
        # Nessa and Varek don't clash with the member, so they keep the names they drew. Aldith is the first name on
        # the list, so the character who drew Sunniva takes it, and the one who drew Aldith gets the next free name.
        sunniva = friend("Sunniva", "fighter")
        assert _NAMES[:2] == ("Aldith", "Berold")
        assert names(4, sunniva) == ["Nessa", "Aldith", "Varek", "Berold"]
        for count in (1, 2, 3):
            assert names(count, sunniva) == ["Nessa", "Aldith", "Varek"][:count]

    def test_a_repeat_in_the_given_names_is_used_as_given(self):
        assert [c.name for c in roll(2, 2, names=["Ann", "Ann"]).characters] == ["Ann", "Ann"]

    def test_a_party_larger_than_the_list(self):
        names = [character.name for character in roll(1, 45, members=[friend("Adventurer 41", "thief")]).characters]
        assert set(names) == set(_NAMES) | {f"Adventurer {number}" for number in range(42, 47)}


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


SHORT_FROM = 10
"""The lowest level with more magic-user slots of one spell level than osrlib applies spells of it."""


class TestSpells:
    def test_the_srd_says_nothing_of_a_new_character(self):
        page = (SRD / "Spells.md").read_text(encoding="utf-8")
        assert "A spell caster can memorize new spells once a day, after an uninterrupted night’s sleep." in page

    @pytest.mark.parametrize("level", range(1, 15))
    def test_every_spell_is_one_osrlib_applies_and_repeats_only_when_they_run_out(self, level):
        catalog = load_spells()
        for seed in range(30):
            for character in roll(seed, 7, level).characters:
                copies = Counter(copy.spell_id for copy in character.memorized_spells)
                for spell_level, slots in enumerate(srd_class(character.class_id).spells[level], start=1):
                    spell_list = "cleric" if character.class_id == "cleric" else "magic_user"
                    choices = applied(spell_list, spell_level)
                    assert choices, "osrlib applies no spell of this level, so the draw is among all of them"
                    chosen = {
                        spell_id: n for spell_id, n in copies.items() if catalog.get(spell_id).level == spell_level
                    }
                    assert set(chosen) <= choices
                    assert sum(chosen.values()) == slots
                    if chosen:
                        fewest = min(chosen.values()) if len(chosen) == len(choices) else 0
                        assert max(chosen.values()) <= fewest + 1

    def test_the_srd_sets_the_size_of_a_book(self):
        page = (SRD / "Spell_Books.md").read_text(encoding="utf-8")
        assert "contains exactly the number of spells that the character is capable of memorizing" in page
        page = (SRD / "Spells.md").read_text(encoding="utf-8")
        assert "may opt to memorize the same spell twice" in page

    @pytest.mark.parametrize("level", range(1, 15))
    def test_a_book_is_full_with_the_spells_osrlib_applies_first(self, level):
        filled = 0
        for seed in range(30):
            for character in roll(seed, 7, level).characters:
                if character.class_id not in ("magic_user", "elf"):
                    assert character.spell_book == ()
                    continue
                for spell_level, slots in enumerate(srd_class(character.class_id).spells[level], start=1):
                    known = [i for i in character.spell_book if load_spells().get(i).level == spell_level]
                    choices = applied("magic_user", spell_level)
                    assert len(known) == len(set(known)) == slots
                    assert len(choices & set(known)) == min(slots, len(choices))
                    filled += slots > len(choices)
        rows = [srd_class(class_id).spells.get(level, ()) for class_id in ("magic_user", "elf")]
        short = any(n > len(applied("magic_user", spell_level)) for row in rows for spell_level, n in enumerate(row, 1))
        assert bool(filled) == short
        assert short == (level >= SHORT_FROM)

    @pytest.mark.parametrize(
        ("class_id", "level"),
        [("cleric", 14), ("magic_user", 14), ("elf", 10), ("elf", 9)],
    )
    def test_a_player_could_prepare_what_generation_memorized(self, class_id, level):
        for seed in range(12):
            party = roll(seed, 8, level)
            caster = next((c for c in party.characters if c.class_id == class_id), None)
            if caster is None:
                continue
            memorized = caster.memorized_spells
            if level == 14:
                assert max(Counter(memorized).values()) >= 2
            session = GameSession.new(Party(members=list(party.characters)), build_adventure(0), seed=1)
            assert session.execute(Rest(kind="night")).accepted
            caster.memorized_spells = ()
            result = session.execute(PrepareSpells(character_id=caster.id, selections=memorized))
            assert result.accepted, result.rejections
            assert caster.memorized_spells == memorized
            return
        pytest.fail(f"no {class_id} at level {level}")

    def test_a_first_level_caster_never_starts_with_only_a_narrated_spell(self):
        seen: set[str] = set()
        for seed in range(300):
            for character in roll(seed).characters:
                if character.class_id in ("magic_user", "elf"):
                    (copy,) = character.memorized_spells
                    assert any(not mode.manual for mode in load_spells().get(copy.spell_id).modes)
                    assert character.spell_book == (copy.spell_id,)
                    seen.add(copy.spell_id)
        assert seen == applied("magic_user", 1)
        assert "read_magic" not in seen

    def test_the_cleric_draw_reaches_every_first_level_spell_osrlib_applies(self):
        seen = {
            copy.spell_id
            for seed in range(200)
            for character in roll(seed, 4, 2).characters
            if character.class_id == "cleric"
            for copy in character.memorized_spells
        }
        assert seen == applied("cleric", 1)

    def test_a_level_osrlib_applies_nothing_of_draws_from_them_all(self, monkeypatch):
        monkeypatch.setattr("osrlib.crawl.party_generation._is_applied", lambda spell: False)
        seen = {
            copy.spell_id
            for seed in range(200)
            for character in roll(seed, 4).characters
            for copy in character.memorized_spells
        }
        assert seen == {spell.id for spell in load_spells().by_list("magic_user", 1)}

    @pytest.mark.parametrize(
        ("class_id", "level", "spell_id", "mode"),
        [("magic_user", 1, "light_mu", "illuminate"), ("cleric", 2, "light_c", "illuminate")],
    )
    def test_a_caster_casts_with_no_rest_first(self, class_id, level, spell_id, mode):
        for seed in range(200):
            party = roll(seed, 4, level)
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
        party = roll(1, 4)
        mage = next(character for character in party.characters if character.class_id == "magic_user")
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


class TestRuleset:
    def test_a_missing_referee_changes_nothing(self):
        for seed in range(10):
            assert roll(seed, 7, 9, ruleset=Ruleset(referee="absent")) == roll(
                seed, 7, 9, ruleset=Ruleset(referee="present")
            )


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
    ("Fenn", "cleric", 2, 0, ["resist_cold"]),
    ("Kell", "halfling", 10, 24, []),
    ("Maren", "dwarf", 8, 11, []),
    ("Ivo", "fighter", 7, 1, []),
    ("Aldith", "thief", 5, 13, []),
    ("Kestrel", "magic_user", 9, 124, ["charm_person", "protection_from_evil_mu"]),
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
            {"party_spec": {"min_level": 1, "max_level": 1}},
            {"members": "Hild"},
            {"members": ["Hild"]},
            {"members": None},
            {"alignment": "good"},
            {"alignment": None},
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
