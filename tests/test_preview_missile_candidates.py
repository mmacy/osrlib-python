"""A battle candidate for a one-target-per-missile spell is judged at each target without the count rejection (#420).

`preview_battle_round` judges a `targets` candidate once for each target id. *Magic missile* needs exactly one target
for each of the caster's missiles, and the OSE SRD's page says "Multiple missiles may be directed at a single target".
Before the fix, the preview judged each id as the declaration's only target, so every entry for a caster with two or
more missiles had `magic.cast.target_count`. Now the preview judges each id as before and leaves that rejection out of
the entry, because no other check depends on how many targets the declaration names. So an entry says whether the
target can take a missile, whatever the caster's missile count.

**The agreement property.** For every built-in spell usage a member can cast in a battle, and every target the
preview judges, the entries agree with the declaration the player sends. A declaration made of accepted targets, in a
number the usage takes, is accepted. A declaration that names one refused target beside accepted targets, in a number
the usage takes, is refused with that target's rejections. The targets are monsters within every spell's range and
beyond every spell's range, an invisible monster, a dead monster, an id that names nothing, party members, and a cell.
"""

from functools import cache
from itertools import islice

import pytest

import positions_fixtures as pf
from osrlib.core.character import Character
from osrlib.core.combat import TargetingMode
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import SpellCastEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell, SpellMode, SpellTemplate, memorize_spells
from osrlib.core.validation import Rejection
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import BattleCandidate, BattleCandidateJudgement, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    LightSource,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, cell_ref
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView
from osrlib.data import load_classes, load_spells

TARGET_COUNT = "magic.cast.target_count"
OUT_OF_RANGE = "magic.cast.out_of_range"
INVISIBLE = "battle.declaration.invisible_target"
UNKNOWN_TARGET = "magic.cast.unknown_target"

GROUPS = (("goblin", 4, 30), ("orc", 2, 100), ("orc", 2, 250))
"""The groups of every battle here: goblins within every spell's range but a touch, orcs at 100', which is beyond the
30' and 60' spells, and orcs at 250', which is beyond every built-in spell's range."""


# ---------------------------------------------------------------------- setup


def _hall() -> Adventure:
    """One level: a room two cells deep and 260' long, so the formation is four wide.

    The party enters at the room's west end, where it sees 250' down the room, so every group of `GROUPS` opens at
    its distance.
    """
    edges = {f"{x},{y}:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 26) for y in (0, 1)}
    edges.update({f"{x},1:north": Edge(kind=EdgeKind.OPEN) for x in range(26)})
    room = AreaSpec(id="hall", name="Hall", cells=tuple((x, y) for y in (0, 1) for x in range(26)))
    level = LevelSpec(number=1, width=26, height=2, entrance=(0, 0), edges=edges, areas=(room,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _battle(members: list[Character], adventure: Adventure | None = None, *, light: bool = False) -> GameSession:
    """The members against `GROUPS` in a hall four wide, at round 0, with the party unsurprised and the monsters held.

    The third goblin is made invisible and the fourth is killed, so a spell can be aimed at an invisible monster and
    at a dead one. With `light`, the first member carries a lit torch, so a member can read a scroll.
    """
    document = Party(members=members).model_dump()
    for seed in pf.SEEDS:
        game = GameSession.new(Party.model_validate(document), adventure or _hall(), seed=seed)
        first = game.party.members[0].id
        if light:
            assert game.execute(GrantItem(character_id=first, item_id="torch")).accepted
            assert game.execute(GrantItem(character_id=first, item_id="tinder_box")).accepted
        assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
        if light:
            lit = game.execute(LightSource(character_id=first, item_id="torch"))
            if not any(event.code == "exploration.light.lit" for event in lit.events):
                continue
        opened = True
        for template_id, count, distance in GROUPS:
            result = game.execute(SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=distance))
            if not result.accepted or game.mode is not SessionMode.ENCOUNTER:
                opened = False
                break
        if not opened or not game.execute(EngageBattle()).accepted or game.mode is not SessionMode.BATTLE:
            continue
        if game.battle.round != 0 or game.battle.monsters_hold_rounds:
            continue
        if [group.distance_feet for group in game.encounter.groups] != [distance for *_, distance in GROUPS]:
            continue
        pf.hold_monsters(game)
        goblins = game.encounter.groups[0].monster_ids
        grant_condition(game.monsters[goblins[2]], Condition.INVISIBLE, "effect-9999")
        kill(game.monsters[goblins[3]])
        return game
    raise AssertionError("precondition: no seed opened the battle")


def _caster(name: str, class_id: str, level: int, selections, catalog) -> Character:
    """A caster with `selections` memorized, and an arcane caster with the spells in their book."""
    member = pf.character(name, class_id, level=level)
    definition = load_classes().get(class_id)
    if definition.id in ("magic_user", "elf"):
        member.spell_book = tuple(dict.fromkeys(selection.spell_id for selection in selections))
    memorize_spells(member, definition, catalog, list(selections))
    return member


def _forms(spell: SpellTemplate) -> list[tuple[bool, tuple[SpellMode, ...]]]:
    forms = [(False, spell.modes)]
    if spell.reversed_form is not None:
        forms.append((True, spell.reversed_form.modes))
    return forms


def _takes_targets(spell: SpellTemplate) -> bool:
    """Whether a form of the spell has a usage a battle declaration aims at a target or a group."""
    return any(
        mode.targeting is not None and mode.targeting.mode is not TargetingMode.SELF
        for _, modes in _forms(spell)
        for mode in modes
    )


def _packed(class_id: str, level: int) -> list[list[MemorizedSpell]]:
    """Every built-in spell of the class's list that takes a target, packed into as few casters' slots as fit.

    An arcane caster casts only the form a copy was prepared in, so each reversed form gets a copy of its own. A
    divine caster casts either form from one copy.
    """
    slots = load_classes().get(class_id).row(level).spell_slots
    spell_list = "magic_user" if class_id == "magic_user" else "cleric"
    casters: list[list[MemorizedSpell]] = []
    for spell in load_spells().spells:
        if spell.spell_list != spell_list or not _takes_targets(spell):
            continue
        forms = [False, True] if class_id == "magic_user" and spell.reversed_form is not None else [False]
        for reversed_ in forms:
            selection = MemorizedSpell(spell_id=spell.id, reversed=reversed_)
            spell_level = spell.level
            home = next(
                (
                    caster
                    for caster in casters
                    if sum(load_spells().get(s.spell_id).level == spell_level for s in caster) < slots[spell_level - 1]
                ),
                None,
            )
            if home is None:
                home = []
                casters.append(home)
            home.append(selection)
    return casters


MAGIC_MISSILE = (MemorizedSpell(spell_id="magic_missile"),)


@cache
def _catalog_battle() -> GameSession:
    """Casters of 14th level with every built-in spell that takes a target, and missile casters of every count.

    Aelin, a 3rd-level elf, shoots one missile, Wren, a 6th-level magic-user, three, and each 14th-level magic-user
    five.
    """
    catalog = load_spells()
    members = [
        pf.character("Hild", "fighter"),
        _caster("Aelin", "elf", 3, MAGIC_MISSILE, catalog),
        _caster("Wren", "magic_user", 6, MAGIC_MISSILE, catalog),
    ]
    for index, selections in enumerate(_packed("magic_user", 14)):
        members.append(_caster(f"Mage {index}", "magic_user", 14, selections, catalog))
    for index, selections in enumerate(_packed("cleric", 14)):
        members.append(_caster(f"Priest {index}", "cleric", 14, selections, catalog))
    return _battle(members)


def _view(game: GameSession) -> PlayerView:
    view = game.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return view


def _missiles(game: GameSession, member_id: str, spell_id: str, *, reversed_: bool = False) -> int:
    """The member's missiles for the spell, as the player view gives them."""
    sheet = next(member for member in _view(game).party if member.id == member_id)
    counts = sheet.reversed_missile_counts if reversed_ else sheet.missile_counts
    return counts[spell_id]


def _here(game: GameSession) -> str:
    location = game.dungeon_state.location
    assert location.dungeon_id is not None and location.level_number is not None and location.position is not None
    return cell_ref(location.dungeon_id, location.level_number, location.position)


def _monster_targets(game: GameSession) -> tuple[str, ...]:
    """The first monster of each group, the invisible goblin, the dead goblin, and an id that names nothing."""
    goblins = game.encounter.groups[0].monster_ids
    return (*(group.monster_ids[0] for group in game.encounter.groups), goblins[2], goblins[3], "monster-9999")


def _judge(game: GameSession, candidate: BattleCandidate) -> BattleCandidateJudgement:
    (judgement,) = preview_battle_round(game, [], [candidate]).candidates
    return judgement


def _plan_rejections(game: GameSession, declaration: BattleDeclaration) -> tuple[Rejection, ...]:
    """The rejections of the member's declaration in a complete plan, in which every other member holds.

    `preview_battle_round` runs the checks `ResolveBattleRound` runs, and with every declarer in the plan the two agree.
    """
    return preview_battle_round(game, pf.plan(game, declaration)).rejections[declaration.character_id]


def _distinct(found) -> list[Rejection]:
    """The rejections in order, each once. A declaration that names a cell twice gets a rejection for each."""
    distinct: list[Rejection] = []
    for rejection in found:
        if rejection not in distinct:
            distinct.append(rejection)
    return distinct


def _codes(found) -> list[str]:
    return [rejection.code for rejection in found]


# ---------------------------------------------------------------------- the agreement property


def _sizes(mode: SpellMode, missiles: int | None) -> tuple[int, ...] | None:
    """The target counts a declaration of the usage can take, or None for a usage aimed at a group or the caster."""
    targeting = mode.targeting
    if missiles is not None:
        return (missiles,)
    if targeting is None:
        return (1,)
    if targeting.mode is TargetingMode.SINGLE:
        return (1,)
    if targeting.mode in (TargetingMode.UP_TO_N, TargetingMode.HD_BUDGET):
        return (1, 2)
    return None


def _usages(game: GameSession):
    """Each caster and each usage they have memorized, with the caster's missiles for a missile usage."""
    view = _view(game)
    for member in game.party.members:
        copies = getattr(member, "memorized_spells", ())
        sheet = next(entry for entry in view.party if entry.id == member.id)
        seen = set()
        for copy in copies:
            spell = load_spells().get(copy.spell_id)
            for reversed_, modes in _forms(spell):
                if member.class_id != "cleric" and reversed_ != copy.reversed:
                    continue
                for mode in modes:
                    key = (spell.id, reversed_, mode.key)
                    if key in seen or mode.targeting is None or mode.targeting.mode is TargetingMode.SELF:
                        continue
                    seen.add(key)
                    per_missile = mode.effect is not None and "missiles_base" in mode.effect.params
                    counts = sheet.reversed_missile_counts if reversed_ else sheet.missile_counts
                    yield member.id, spell.id, reversed_, mode, counts[spell.id] if per_missile else None


def _check_usage(game: GameSession, member_id: str, spell_id: str, reversed_: bool, mode: SpellMode, missiles):
    """Check the agreement property for one usage, at every target the preview judges."""
    cast = pf.declare(member_id, "cast", spell_id=spell_id, spell_mode=mode.key, reversed=reversed_)
    sizes = _sizes(mode, missiles)
    if sizes is None:
        field, target_ids = "target_group_id", (*(group.id for group in game.encounter.groups), "group-9999")
    else:
        others = tuple(member.id for member in game.party.members if member.id != member_id)[:2]
        field, target_ids = "targets", (*_monster_targets(game), member_id, *others, _here(game))
    judgement = _judge(game, BattleCandidate(declaration=cast, target_field=field, target_ids=target_ids))
    label = (spell_id, reversed_, mode.key)
    accepted = [target_id for target_id in target_ids if not judgement.rejections[target_id]]
    refused = [target_id for target_id in target_ids if judgement.rejections[target_id]]
    for target_id, found in judgement.rejections.items():
        assert TARGET_COUNT not in _codes(found), label
        # The entry is the plan's judgement of the lone target, less the count for a missile usage.
        alone = _plan_rejections(
            game, cast.model_copy(update={field: (target_id,) if field == "targets" else target_id})
        )
        if missiles is not None:
            alone = tuple(rejection for rejection in alone if rejection.code != TARGET_COUNT)
        assert found == alone, (label, target_id)
    if sizes is None:
        for target_id in target_ids:
            declaration = cast.model_copy(update={"target_group_id": target_id})
            assert _plan_rejections(game, declaration) == judgement.rejections[target_id], (label, target_id)
        return
    for size in sizes:
        # Accepted targets in a number the usage takes: each one alone, and the accepted targets in turn.
        choices = [(target_id,) * size for target_id in accepted]
        if len(accepted) > 1:
            cycled = tuple(islice((accepted * size)[1:], size))
            choices.append(cycled)
        for targets in choices:
            declaration = cast.model_copy(update={"targets": targets})
            assert _plan_rejections(game, declaration) == (), (label, targets)
        # A refused target beside accepted ones, or alone when no target is accepted.
        for target_id in refused:
            filler = accepted[0] if accepted else target_id
            targets = (*(filler,) * (size - 1), target_id)
            declaration = cast.model_copy(update={"targets": targets})
            found = _plan_rejections(game, declaration)
            assert _distinct(found) == _distinct(judgement.rejections[target_id]), (label, targets, found)


def test_every_built_in_usage_agrees_with_the_declaration_the_player_sends():
    game = _catalog_battle()
    before = pf.state_without_logs(game)
    usages = list(_usages(game))
    spells = {spell_id for _, spell_id, *_ in usages}
    expected = {spell.id for spell in load_spells().spells if _takes_targets(spell)}
    assert spells == expected, "precondition: a caster has every built-in spell that takes a target"
    assert sorted({missiles for *_, missiles in usages if missiles is not None}) == [1, 3, 5]

    for usage in usages:
        _check_usage(game, *usage)

    assert pf.state_without_logs(game) == before


# ---------------------------------------------------------------------- through play


@cache
def _missile_battle() -> GameSession:
    """Wren, a 6th-level magic-user with three missiles, and Aelin, a 3rd-level elf with one, against `GROUPS`."""
    catalog = load_spells()
    members = [
        pf.character("Hild", "fighter"),
        _caster("Aelin", "elf", 3, MAGIC_MISSILE, catalog),
        _caster("Wren", "magic_user", 6, MAGIC_MISSILE, catalog),
    ]
    return _battle(members)


def _missile_candidate(game: GameSession, name: str, **fields) -> BattleCandidate:
    declaration = pf.declare(pf.named(game, name), "cast", spell_id="magic_missile", spell_mode="missiles", **fields)
    return BattleCandidate(declaration=declaration, target_field="targets", target_ids=_monster_targets(game))


def test_each_target_says_whether_it_can_take_a_missile():
    """The issue's repro: three missiles, and a target in range is accepted where it was refused for the count."""
    game = _missile_battle()
    wren = pf.named(game, "Wren")
    near, middle, far, invisible, dead, nothing = _monster_targets(game)
    assert _missiles(game, wren, "magic_missile") == 3
    # The saved state includes the clock and every random number stream.
    before = pf.state_without_logs(game)

    judgement = _judge(game, _missile_candidate(game, "Wren"))

    assert pf.state_without_logs(game) == before
    codes = {target_id: _codes(found) for target_id, found in judgement.rejections.items()}
    assert codes == {
        near: [],
        middle: [],
        far: [OUT_OF_RANGE],
        invisible: [INVISIBLE],
        # A missile can strike a body since #508, as `test_fallen_targets.py` tests.
        dead: [],
        nothing: [UNKNOWN_TARGET],
    }
    assert judgement.rejections[far][0].params == {
        "spell": "magic_missile",
        "distance_feet": 250,
        "range_feet": 150,
        "character": wren,
    }


def test_a_declaration_of_accepted_targets_plays_and_a_refused_target_is_refused_with_its_rejection():
    game = _missile_battle()
    wren = pf.named(game, "Wren")
    near, middle, far, invisible, *_ = _monster_targets(game)
    judgement = _judge(game, _missile_candidate(game, "Wren"))
    cast = pf.declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles")

    refused_far = pf.refused(game, cast.model_copy(update={"targets": (near, middle, far)}))
    assert [rejection for rejection in refused_far] == [
        (rejection.code, dict(rejection.params)) for rejection in judgement.rejections[far]
    ]
    refused_invisible = pf.refused(game, cast.model_copy(update={"targets": (invisible, near, near)}))
    assert refused_invisible == [(r.code, dict(r.params)) for r in judgement.rejections[invisible]]
    # The count is the declaration's, not a candidate's: two targets for three missiles are refused.
    too_few = pf.refused(game, cast.model_copy(update={"targets": (near, middle)}))
    assert [code for code, _ in too_few] == [TARGET_COUNT]
    assert too_few[0][1] == {"mode": "missiles", "expected": 3, "supplied": 2, "character": wren}


def test_three_missiles_at_accepted_targets_resolve():
    catalog = load_spells()
    game = _battle(
        [
            pf.character("Hild", "fighter"),
            _caster("Aelin", "elf", 3, MAGIC_MISSILE, catalog),
            _caster("Wren", "magic_user", 6, MAGIC_MISSILE, catalog),
        ]
    )
    wren = pf.named(game, "Wren")
    near, middle, *_ = _monster_targets(game)
    assert not _judge(game, _missile_candidate(game, "Wren")).rejections[near]
    targets = (near, middle, near)

    events = pf.play(game, pf.declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles", targets=targets))

    (cast,) = [event for event in events if isinstance(event, SpellCastEvent)]
    assert cast.caster_id == wren
    assert tuple(cast.target_ids) == targets


def test_one_missile_judges_each_target_as_before():
    """Aelin shoots one missile, so each entry is the preview of `declaration_for`, as it was before the fix."""
    game = _missile_battle()
    aelin = pf.named(game, "Aelin")
    assert _missiles(game, aelin, "magic_missile") == 1
    candidate = _missile_candidate(game, "Aelin")
    near, _, far, *_ = _monster_targets(game)

    judgement = _judge(game, candidate)

    for target_id in candidate.target_ids:
        declaration = candidate.declaration_for(target_id)
        assert judgement.rejections[target_id] == _plan_rejections(game, declaration)
    assert judgement.rejections[near] == ()
    assert _codes(judgement.rejections[far]) == [OUT_OF_RANGE]


def test_a_cell_is_refused_once_for_a_spell_that_needs_a_creature():
    """A cell gets `magic.cast.target_must_be_creature`, once in the entry and once for each copy in the declaration."""
    game = _missile_battle()
    wren = pf.named(game, "Wren")
    here = _here(game)
    cast = pf.declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles")

    judgement = _judge(game, BattleCandidate(declaration=cast, target_field="targets", target_ids=(here,)))

    assert _codes(judgement.rejections[here]) == ["magic.cast.target_must_be_creature"]
    sent = _plan_rejections(game, cast.model_copy(update={"targets": (here, here, here)}))
    assert _distinct(sent) == _distinct(judgement.rejections[here])


# ---------------------------------------------------------------------- a reverse that shoots missiles, and scrolls


def _sparks() -> SpellTemplate:
    """A spell of the adventure's own with three usages, *light*'s, whose reverse shoots *magic missile*'s missiles."""
    document = {**load_spells().get("light_mu").model_dump(), "id": "sparks", "name": "Sparks"}
    missiles = load_spells().get("magic_missile").model_dump()["modes"]
    document["reversed_form"] = {**document["reversed_form"], "name": "Sparks reversed", "modes": missiles}
    return SpellTemplate.model_validate(document)


def _twin_dart() -> SpellTemplate:
    """*Magic missile* under a new id, with two missiles at 1st level, so a scroll of it shoots two."""
    document = {**load_spells().get("magic_missile").model_dump(), "id": "twin_dart", "name": "Twin dart"}
    (mode,) = document["modes"]
    mode["effect"]["params"] = {**mode["effect"]["params"], "missiles_base": 2}
    return SpellTemplate.model_validate(document)


def _bundling(*spells: SpellTemplate) -> Adventure:
    return Adventure.model_validate({**_hall().model_dump(), "spells": [spell.model_dump() for spell in spells]})


@cache
def _bundled_battle() -> GameSession:
    """Wren, a 6th-level magic-user with *sparks* prepared reversed, and an identified scroll of *twin dart*."""
    adventure = _bundling(_sparks(), _twin_dart())
    catalog = GameSession.new(Party(members=[pf.character("Hild", "fighter")]), adventure, seed=0).effective_spells
    wren = _caster("Wren", "magic_user", 6, (MemorizedSpell(spell_id="sparks", reversed=True),), catalog)
    wren.inventory.items.append(
        MagicItemInstance(
            instance_id="magic-item-9100",
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": ("twin_dart", "magic_missile")},
        )
    )
    return _battle([pf.character("Hild", "fighter"), wren], adventure, light=True)


def test_a_reversed_usage_that_shoots_missiles_is_judged_at_the_reverses_count():
    game = _bundled_battle()
    wren = pf.named(game, "Wren")
    assert _missiles(game, wren, "sparks", reversed_=True) == 3
    near, middle, far, invisible, *_ = _monster_targets(game)
    cast = pf.declare(wren, "cast", spell_id="sparks", spell_mode="missiles", reversed=True)
    candidate = BattleCandidate(declaration=cast, target_field="targets", target_ids=(near, middle, far, invisible))

    judgement = _judge(game, candidate)

    codes = {target_id: _codes(found) for target_id, found in judgement.rejections.items()}
    assert codes == {near: [], middle: [], far: [OUT_OF_RANGE], invisible: [INVISIBLE]}
    assert _plan_rejections(game, cast.model_copy(update={"targets": (middle, near, middle)})) == ()
    # The normal form's usages take one target, so they're judged as before.
    blind = pf.declare(wren, "cast", spell_id="sparks", spell_mode="blind")
    normal = _judge(game, BattleCandidate(declaration=blind, target_field="targets", target_ids=(near,)))
    assert normal.rejections[near] == _plan_rejections(game, blind.model_copy(update={"targets": (near,)}))
    assert _codes(normal.rejections[near]) == ["magic.cast.not_memorized"]


@pytest.mark.parametrize(("spell_id", "missiles"), [("twin_dart", 2), ("magic_missile", 1)])
def test_a_scroll_read_is_judged_at_the_scrolls_count(spell_id, missiles):
    """A scroll's spell shoots the missiles of the lowest level that casts it, whatever the reader's level."""
    game = _bundled_battle()
    wren = pf.named(game, "Wren")
    modes = _view(game).spell_modes
    if spell_id in modes:
        assert modes[spell_id][0].scroll_missile_count == missiles
    near, middle, far, *_ = _monster_targets(game)
    read = pf.declare(wren, "use_item", item_id="magic-item-9100", spell_id=spell_id, spell_mode="missiles")
    candidate = BattleCandidate(declaration=read, target_field="targets", target_ids=(near, middle, far))

    judgement = _judge(game, candidate)

    assert {target_id: _codes(found) for target_id, found in judgement.rejections.items()} == {
        near: [],
        middle: [],
        far: [OUT_OF_RANGE],
    }
    assert _plan_rejections(game, read.model_copy(update={"targets": (near, middle)[:missiles]})) == ()
    refused = _plan_rejections(game, read.model_copy(update={"targets": (*(near,) * (missiles - 1), far)}))
    assert _distinct(refused) == _distinct(judgement.rejections[far])
    if missiles > 1:
        assert _codes(_plan_rejections(game, read.model_copy(update={"targets": (near,)}))) == [TARGET_COUNT]


# ---------------------------------------------------------------------- missile counts an adventure can give


def _missile_variant(spell_id: str, **params) -> SpellTemplate:
    """*Magic missile* under a new id, with its missile params changed."""
    document = {**load_spells().get("magic_missile").model_dump(), "id": spell_id, "name": spell_id.title()}
    (mode,) = document["modes"]
    mode["effect"]["params"] = {**mode["effect"]["params"], **params}
    return SpellTemplate.model_validate(document)


@pytest.mark.parametrize(
    ("params", "missiles"),
    [
        ({"missiles_base": 10**20}, 10**20 + 2),
    ],
    ids=["10^20 missiles"],
)
def test_any_missile_count_judges_each_target_without_the_count(params, missiles):
    """The judgement never builds anything the size of the count, so a count of 10^20 answers at once.

    In 2.13.0 every entry had `magic.cast.target_count` for this count, and an earlier draft of this fix named the
    target once per missile, which ran out of memory. A spell whose count can fall below 1 is refused when it loads
    (#449), so this count is the one left to judge.
    """
    spell = _missile_variant("storm", **params)
    adventure = _bundling(spell)
    catalog = GameSession.new(Party(members=[pf.character("Hild", "fighter")]), adventure, seed=0).effective_spells
    wren = _caster("Wren", "magic_user", 6, (MemorizedSpell(spell_id="storm"),), catalog)
    game = _battle([pf.character("Hild", "fighter"), wren], adventure)
    wren_id = pf.named(game, "Wren")
    assert _missiles(game, wren_id, "storm") == missiles
    near, _, far, *_ = _monster_targets(game)
    cast = pf.declare(wren_id, "cast", spell_id="storm", spell_mode="missiles")
    before = pf.state_without_logs(game)

    judgement = _judge(game, BattleCandidate(declaration=cast, target_field="targets", target_ids=(near, far)))

    assert pf.state_without_logs(game) == before
    assert {target_id: _codes(found) for target_id, found in judgement.rejections.items()} == {
        near: [],
        far: [OUT_OF_RANGE],
    }
    # The declaration's count is still the plan's to judge.
    sent = _plan_rejections(game, cast.model_copy(update={"targets": (near,)}))
    assert _codes(sent) == [TARGET_COUNT]
    assert sent[0].params["expected"] == missiles
