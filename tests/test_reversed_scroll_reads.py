"""A scroll's spell can be read in its reversed form, in a battle and outside one (#381).

The OSE SRD's Scrolls page says only "Reading the script aloud conjures the effect of a specific spell", and doesn't
say whether a scroll's spell can be reversed. osrlib reads it as the divine casting rule has it, "by speaking the words
and performing the gestures backwards when it is cast": the reader chooses the form when reading, from either list.
A battle's `use_item` declaration and `UseItem` carry `reversed` to the targeting, the scroll's check, and the cast,
so all three agree. A spell with no reverse is refused with the code a memorized cast gets.

A scroll the party hasn't identified gets the same answer whatever spell it holds: a reversed read is accepted and
takes the round, and the cast's check judges the spell only once the read is under way.
"""

import random

import positions_fixtures as pf
from osrlib.core.events import SpellCastEvent
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import CastSpell, Command, GrantItem, ResolveBattleRound, UseItem
from osrlib.crawl.events import ItemUsedEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import save_game
from pair_worlds import observed, player_view, run_pair

SCROLL = "magic-item-9001"
ROSTER = (pf.HILD, pf.TAM, pf.WREN)


def holding(game: GameSession, spell_id: str, *, identified: bool = True, spell_list: str = "cleric") -> GameSession:
    reader = pf.named(game, "Tam" if spell_list == "cleric" else "Wren")
    game.member(reader).inventory.items.append(
        MagicItemInstance(
            instance_id=SCROLL,
            template_id="spell_scroll_1",
            identified=identified,
            state={"spell_list": spell_list, "spells": (spell_id,)},
        )
    )
    return game


def outside(spell_id: str, **holding_args) -> GameSession:
    return holding(pf.session(1, ROSTER, light=True), spell_id, **holding_args)


def in_battle(spell_id: str, **holding_args) -> GameSession:
    game = pf.battle(ROSTER, light=True, distance=20)
    pf.hold_monsters(game)
    return holding(game, spell_id, **holding_args)


def read_in_battle(game: GameSession, reader: str = "Tam", **fields):
    declared = pf.declare(pf.named(game, reader), "use_item", item_id=SCROLL, **fields)
    return pf.round_(game, declared)


def first_goblin(game: GameSession) -> str:
    assert game.encounter is not None
    return game.encounter.groups[0].monster_ids[0]


def magic_item_id(game: GameSession, member_id: str) -> str:
    item = game.member(member_id).inventory.items[-1]
    assert isinstance(item, MagicItemInstance)
    return item.instance_id


def casts(events) -> list[tuple[str, bool]]:
    return [(event.spell_id, event.reversed) for event in events if isinstance(event, SpellCastEvent)]


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


class TestInABattle:
    def test_a_reversed_remove_fear_is_read_as_cause_fear(self):
        game = in_battle("remove_fear")
        goblin = first_goblin(game)
        result = read_in_battle(game, spell_mode="frighten", reversed=True, targets=(goblin,))
        assert result.accepted, codes(result)
        assert casts(result.events) == [("remove_fear", True)]

    def test_a_reversed_read_with_no_mode_takes_the_reverses_first_mode(self):
        game = in_battle("remove_fear")
        goblin = first_goblin(game)
        result = read_in_battle(game, reversed=True, targets=(goblin,))
        assert result.accepted, codes(result)
        assert casts(result.events) == [("remove_fear", True)]

    def test_a_reversed_bless_is_cast_reversed(self):
        # The probe in the issue reported a reversed bless read cast as normal bless.
        game = in_battle("bless")
        result = read_in_battle(game, reversed=True, target_group_id=pf.group_id(game))
        assert result.accepted, codes(result)
        assert casts(result.events) == [("bless", True)]

    def test_a_reversed_read_of_a_spell_with_no_reverse_gets_the_memorized_casts_code(self):
        game = in_battle("resist_cold")
        tam = pf.named(game, "Tam")
        before = save_game(game)
        read = read_in_battle(game, spell_mode="resist", reversed=True, targets=(tam,))
        assert save_game(game) == before

        memorized = pf.battle(ROSTER, light=True, distance=20, spells={"Tam": ("resist_cold",)})
        tam = pf.named(memorized, "Tam")
        declared = pf.declare(tam, "cast", spell_id="resist_cold", spell_mode="resist", reversed=True, targets=(tam,))
        cast_before = save_game(memorized)
        cast = pf.round_(memorized, declared)
        assert save_game(memorized) == cast_before
        assert not read.accepted
        assert [(rejection.code, dict(rejection.params)) for rejection in cast.rejections] == [
            ("magic.cast.not_reversible", {"spell": "resist_cold", "character": tam})
        ]
        assert [(rejection.code, dict(rejection.params)) for rejection in read.rejections] == [
            (rejection.code, dict(rejection.params)) for rejection in cast.rejections
        ]

    def test_reversed_on_a_potion_is_ignored(self):
        game = pf.battle(ROSTER, light=True, distance=20)
        pf.hold_monsters(game)
        hild = pf.named(game, "Hild")
        assert game.execute(GrantItem(character_id=hild, item_id="potion_of_healing")).accepted
        potion = magic_item_id(game, hild)
        result = pf.round_(game, pf.declare(hild, "use_item", item_id=potion, reversed=True))
        assert result.accepted, codes(result)
        assert "items.potion.drunk" in [event.code for event in result.events if isinstance(event, ItemUsedEvent)]


class TestOutsideABattle:
    def test_a_reversed_light_scroll_casts_darkness(self):
        game = outside("light_c")
        tam = pf.named(game, "Tam")
        assert game.party_light()[0]
        result = game.execute(UseItem(character_id=tam, item_id=SCROLL, reversed=True, targets=(tam,)))
        assert result.accepted, codes(result)
        assert casts(result.events) == [("light_c", True)]
        assert game.ledger.active_on(tam, "darkness")
        assert not game.party_light()[0]

    def test_an_arcane_scroll_is_read_reversed_too(self):
        game = outside("light_mu", spell_list="magic_user")
        wren = pf.named(game, "Wren")
        result = game.execute(UseItem(character_id=wren, item_id=SCROLL, reversed=True, targets=(wren,)))
        assert result.accepted, codes(result)
        assert casts(result.events) == [("light_mu", True)]

    def test_a_read_without_reversed_is_unchanged(self):
        game = outside("light_c")
        tam = pf.named(game, "Tam")
        result = game.execute(UseItem(character_id=tam, item_id=SCROLL, targets=(tam,)))
        assert casts(result.events) == [("light_c", False)]

    def test_a_reversed_read_of_a_spell_with_no_reverse_gets_the_memorized_casts_code(self):
        game = outside("resist_cold")
        tam = pf.named(game, "Tam")
        before = save_game(game)
        refused = game.execute(UseItem(character_id=tam, item_id=SCROLL, reversed=True, targets=(tam,)))
        assert codes(refused) == ["magic.cast.not_reversible"]
        assert save_game(game) == before

        memorized = pf.session(1, ROSTER, light=True, spells={"Tam": ("resist_cold",)})
        tam = pf.named(memorized, "Tam")
        cast = CastSpell(character_id=tam, spell_id="resist_cold", mode="resist", reversed=True, targets=(tam,))
        assert codes(memorized.execute(cast)) == ["magic.cast.not_reversible"]

    def test_reversed_on_a_potion_is_ignored(self):
        game = pf.session(1, ROSTER, light=True)
        hild = pf.named(game, "Hild")
        assert game.execute(GrantItem(character_id=hild, item_id="potion_of_healing")).accepted
        potion = magic_item_id(game, hild)
        result = game.execute(UseItem(character_id=hild, item_id=potion, reversed=True))
        assert result.accepted, codes(result)

    def test_reversed_on_a_scroll_without_spells_is_ignored(self):
        game = pf.session(1, ROSTER, light=True)
        tam = pf.named(game, "Tam")
        game.member(tam).inventory.items.append(
            MagicItemInstance(instance_id=SCROLL, template_id="scroll_of_protection_from_undead", identified=True)
        )
        result = game.execute(UseItem(character_id=tam, item_id=SCROLL, reversed=True))
        assert result.accepted, codes(result)


class TestAnUnidentifiedScroll:
    """Two worlds differ only in the spell on an unidentified scroll: *light*, which has a reverse, or *resist cold*,
    which has none. Every reversed read gets the same answer in both, and an accepted one takes the same time."""

    REVERSIBLE, IRREVERSIBLE = "light_c", "resist_cold"

    @staticmethod
    def _refused_reads(tam: str) -> list[UseItem]:
        return [UseItem(character_id=tam, item_id=SCROLL, reversed=True, targets=("nobody",))]

    def test_no_refused_read_outside_a_battle_depends_on_the_spell(self):
        def make(spell_id: str):
            return lambda: outside(spell_id, identified=False)

        tam = pf.named(outside(self.REVERSIBLE), "Tam")
        queue = self._refused_reads(tam)

        def choose(game: GameSession, chooser: random.Random) -> Command | None:
            return queue.pop(0) if queue else None

        run = run_pair(make(self.REVERSIBLE), make(self.IRREVERSIBLE), choose, steps=5, seed=1, reload_every=1)
        assert run.commands, "precondition: a read was sent"
        assert run.accepted == 0
        assert run.differences == []

    def test_a_reversed_read_outside_a_battle_is_accepted_whatever_the_spell(self):
        answers = []
        for spell_id in (self.REVERSIBLE, self.IRREVERSIBLE):
            game = outside(spell_id, identified=False)
            tam = pf.named(game, "Tam")
            before = game.clock.rounds
            result = game.execute(UseItem(character_id=tam, item_id=SCROLL, reversed=True, targets=(tam,)))
            used = [event.code for event in result.events if isinstance(event, ItemUsedEvent)]
            answers.append((observed(result)["accepted"], observed(result)["rejections"], game.clock.rounds - before))
            assert used == ["items.scroll.read" if spell_id == self.REVERSIBLE else "items.scroll.misread"]
        assert answers[0] == answers[1]
        assert answers[0][0]

    def test_no_refused_read_in_a_battle_depends_on_the_spell(self):
        def make(spell_id: str):
            return lambda: in_battle(spell_id, identified=False)

        reference = in_battle(self.REVERSIBLE)
        tam = pf.named(reference, "Tam")
        bad_group = pf.declare(tam, "use_item", item_id=SCROLL, reversed=True, target_group_id="group-9999")
        bad_target = pf.declare(tam, "use_item", item_id=SCROLL, reversed=True, targets=("nobody",))
        queue = [ResolveBattleRound(declarations=pf.plan(reference, declared)) for declared in (bad_group, bad_target)]

        def choose(game: GameSession, chooser: random.Random) -> Command | None:
            return queue.pop(0) if queue else None

        run = run_pair(make(self.REVERSIBLE), make(self.IRREVERSIBLE), choose, steps=5, seed=1, reload_every=1)
        assert len(run.commands) == 2
        assert run.accepted == 0
        assert run.differences == []

    def test_a_reversed_read_in_a_battle_is_accepted_whatever_the_spell(self):
        answers = []
        for spell_id in (self.REVERSIBLE, self.IRREVERSIBLE):
            game = in_battle(spell_id, identified=False)
            view = player_view(game)
            tam = pf.named(game, "Tam")
            result = read_in_battle(game, reversed=True, targets=(tam,))
            used = [event.code for event in result.events if isinstance(event, ItemUsedEvent)]
            answers.append((view, observed(result)["accepted"], observed(result)["rejections"]))
            assert used == ["items.scroll.read" if spell_id == self.REVERSIBLE else "items.scroll.misread"]
        assert answers[0] == answers[1]
        assert answers[0][1]
