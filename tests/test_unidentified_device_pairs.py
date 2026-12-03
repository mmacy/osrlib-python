"""A rod, staff, or wand the party hasn't identified is refused only for what the players know (#635).

The player view names every unidentified staff "a staff", every wand "a wand", and every rod "a rod". The SRD's
Magic Items page says "The most common way of identifying magic items is by trial and error", and a refusal costs
nothing, so a refusal that depended on which device it is would sort the devices for free. A use that the device's
own checks refuse is accepted, costs what a use costs, and does nothing, with `items.device.unusable`.

The pair tests build two worlds that differ only in the kind of one unidentified device, send one command to both,
and compare what the players get. Each staff and each wand is paired with the next one of its category. When neither
world's use works, everything must match, the view and the random streams afterwards included. When a use works, it
shows the players what the device does, so only the acceptance, the rejections, and the events before the device's
outcome must match. The order of play is one of those events, so an unidentified staff aimed at a group is counted
slow whether or not it strikes.
"""

from functools import cache

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemCategory, MagicItemInstance
from osrlib.crawl import battle as battle_module
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, SpawnMonsters, UseItem
from osrlib.data import load_magic_items
from osrlib.persistence import load_game, save_game
from pair_worlds import observed, player_view

DURIN = ("Durin", "dwarf")
PIP = ("Pip", "halfling")
ROSTER = (pf.HILD, pf.WREN, pf.TAM, pf.NIM, pf.AELIN, DURIN, PIP)
CLASSES = {name: class_id for name, class_id in ROSTER}
DEVICE = "magic-item-9001"
OUTCOMES = {"items.device.activated", "items.device.unusable", "items.item.identified", "magic.device.fizzled"}


def _kinds(category: MagicItemCategory) -> list[str]:
    return sorted(template.id for template in load_magic_items().items if template.category is category)


STAVES = _kinds(MagicItemCategory.STAFF)
WANDS = _kinds(MagicItemCategory.WAND)
RODS = _kinds(MagicItemCategory.ROD)


def _pairs(kinds: list[str]) -> list[tuple[str, str]]:
    return list(zip(kinds, kinds[1:], strict=False))


# Each staff pair for a cleric, a magic-user, and a fighter, the classes whose answers differ by staff. Each wand pair
# for a magic-user, whose answers differ by wand, and once for one of the other classes in turn, who can use no wand.
OTHERS = [name for name, _ in ROSTER if name != "Wren"]
CASES = [
    *((a, b, user) for a, b in _pairs(STAVES) for user in ("Tam", "Wren", "Hild")),
    *((a, b, "Wren") for a, b in _pairs(WANDS)),
    *((a, b, OTHERS[index % len(OTHERS)]) for index, (a, b) in enumerate(_pairs(WANDS))),
]


@cache
def _base(setting: str) -> str:
    """A saved world for `setting`: exploring, an open encounter, or a battle with goblins in melee reach."""
    if setting == "exploring":
        game = pf.session(1, ROSTER, light=True)
    else:
        game = pf.battle(ROSTER, count=2, distance=5, light=True, engage=setting == "battle")
    return save_game(game)


def _world(setting: str, user: str, template_id: str):
    game = load_game(_base(setting))
    if game.encounter is not None:
        pf.hold_monsters(game)
    member = game.member(pf.named(game, user))
    member.inventory.items.append(MagicItemInstance(instance_id=DEVICE, template_id=template_id, charges_remaining=5))
    return game


def _commands(game, user: str) -> list:
    """Each shape of use the user can try: no target, a member, and in an encounter, a group and a creature."""
    user_id = pf.named(game, user)
    other = pf.named(game, "Tam" if user != "Tam" else "Hild")
    if game.battle is None:
        targets = [None, user_id, other]
        if game.encounter is not None:
            targets.append(pf.group_id(game))
        return [UseItem(character_id=user_id, item_id=DEVICE, target_id=target) for target in targets]
    group = pf.group_id(game)
    first = game.encounter.groups[0].monster_ids[0]
    shapes = [{}, {"target_group_id": group}, {"target_group_id": group, "targets": (first,)}, {"targets": (other,)}]
    return [
        ResolveBattleRound(
            declarations=pf.plan(game, BattleDeclaration(character_id=user_id, action="use_item", item_id=DEVICE, **s))
        )
        for s in shapes
    ]


def _streams(game) -> dict:
    return {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()}


def _before_outcome(events: list[dict]) -> int:
    return next((index for index, event in enumerate(events) if event["code"] in OUTCOMES), len(events))


def _differences(a, b, command_a, command_b, label) -> list[str]:
    """What the players could tell apart after `command_a` in world `a` and `command_b` in world `b`."""
    if player_view(a) != player_view(b):
        return [f"{label}: the views differ before the use"]
    seen_a, seen_b = observed(a.execute(command_a)), observed(b.execute(command_b))
    if (seen_a["accepted"], seen_a["rejections"]) != (seen_b["accepted"], seen_b["rejections"]):
        return [f"{label}: {seen_a['rejections']} != {seen_b['rejections']}"]
    codes = {event["code"] for event in seen_a["events"] + seen_b["events"]}
    if "items.device.activated" not in codes:
        if seen_a != seen_b or player_view(a) != player_view(b) or _streams(a) != _streams(b):
            return [f"{label}: a use that did nothing differs"]
        return []
    cut = min(_before_outcome(seen_a["events"]), _before_outcome(seen_b["events"]))
    if seen_a["events"][:cut] != seen_b["events"][:cut]:
        return [f"{label}: the events before the outcome differ"]
    return []


def _compare(setting: str, user: str, kind_a: str, kind_b: str) -> list[str]:
    differences = []
    shapes = len(_commands(_world(setting, user, kind_a), user))
    for shape in range(shapes):
        a, b = _world(setting, user, kind_a), _world(setting, user, kind_b)
        differences.extend(_differences(a, b, _commands(a, user)[shape], _commands(b, user)[shape], str(shape)))
    return differences


@pytest.mark.parametrize("setting", ["exploring", "encounter", "battle"])
@pytest.mark.parametrize(("kind_a", "kind_b", "user"), CASES)
def test_two_unidentified_devices_answer_alike(setting, kind_a, kind_b, user):
    assert _compare(setting, user, kind_a, kind_b) == []


@pytest.mark.parametrize("setting", ["exploring", "battle"])
@pytest.mark.parametrize("user", [name for name, _ in ROSTER])
def test_no_use_of_an_unidentified_rod_is_refused(setting, user):
    for template_id in RODS:
        game = _world(setting, user, template_id)
        for command in _commands(game, user):
            game = _world(setting, user, template_id)
            result = game.execute(command)
            assert result.accepted, (CLASSES[user], [rejection.code for rejection in result.rejections])


@pytest.mark.parametrize("category", [MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND])
def test_the_view_says_the_same_of_every_unidentified_device_of_a_category(category):
    entries = []
    for template_id in _kinds(category):
        game = _world("battle", "Wren", template_id)
        view = game.view(Visibility.PLAYER)
        (entry,) = [
            item
            for item in next(m for m in view.party if m.name == "Wren").inventory["items"]
            if item.get("instance_id") == DEVICE
        ]
        entries.append(entry)
    assert all(entry == entries[0] for entry in entries), entries


# ------------------------------------------------------------------- the battle changes during the round

# An unidentified staff aimed at a group takes a strike's place in the round whatever its kind, so its outcome comes
# at the same point with the same event when the battle changes before or after the magic phase. The monsters act in
# these battles, and a second group keeps the battle going when the first one dies or runs.


def _kill_group(session):
    for monster_id in session.encounter.groups[0].monster_ids:
        kill(session.combatant(monster_id))


def _flee(session):
    session.encounter.groups[0].fled = True


def _paralyse(user):
    def paralyse(session):
        member = session.member(pf.named(session, user))
        grant_condition(member, Condition.PARALYSED, None)

    return paralyse


CHANGES = {
    "nothing": (None, None),
    "the group dies before the magic phase": (_kill_group, None),
    "the group dies after the magic phase": (None, _kill_group),
    "the group runs before the magic phase": (_flee, None),
    "the group runs after the magic phase": (None, _flee),
    "the holder is paralysed before the magic phase": ("paralyse", None),
    "the holder is paralysed after the magic phase": (None, "paralyse"),
}
STAFF_PAIRS = [*_pairs(STAVES), ("staff_of_striking", "staff_of_healing"), ("staff_of_power", "staff_of_snakes")]


@cache
def _fight() -> str:
    """Goblins in melee reach that act, and a second group that keeps the battle going."""
    game = pf.battle(ROSTER, count=2, distance=5, light=True)
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
    return save_game(game)


def _fighting(user: str, template_id: str):
    game = load_game(_fight())
    member = game.member(pf.named(game, user))
    member.inventory.items.append(MagicItemInstance(instance_id=DEVICE, template_id=template_id, charges_remaining=5))
    return game


def _staff_round(game, user: str):
    use = BattleDeclaration(
        character_id=pf.named(game, user), action="use_item", item_id=DEVICE, target_group_id=pf.group_id(game)
    )
    return ResolveBattleRound(declarations=pf.plan(game, use, pf.strike(game, pf.named(game, "Hild"))))


@pytest.mark.parametrize("change", list(CHANGES))
@pytest.mark.parametrize("user", ["Wren", "Tam"])
@pytest.mark.parametrize(("kind_a", "kind_b"), STAFF_PAIRS)
def test_two_unidentified_staves_answer_alike_when_the_battle_changes(monkeypatch, change, user, kind_a, kind_b):
    before, after = (_paralyse(user) if step == "paralyse" else step for step in CHANGES[change])
    original = battle_module._party_magic

    def changing(session, *args, **kwargs):
        if before is not None:
            before(session)
        events = original(session, *args, **kwargs)
        if after is not None:
            after(session)
        return events

    monkeypatch.setattr(battle_module, "_party_magic", changing)
    a, b = _fighting(user, kind_a), _fighting(user, kind_b)

    assert _differences(a, b, _staff_round(a, user), _staff_round(b, user), change) == []


def test_an_unidentified_staff_whose_group_runs_fizzles_and_keeps_its_charge(monkeypatch):
    original = battle_module._party_magic

    def running(session, *args, **kwargs):
        _flee(session)
        return original(session, *args, **kwargs)

    monkeypatch.setattr(battle_module, "_party_magic", running)
    for template_id in ("staff_of_striking", "staff_of_healing"):
        game = _fighting("Wren", template_id)
        staff = game.member(pf.named(game, "Wren")).inventory.magic_item(DEVICE)

        result = game.execute(_staff_round(game, "Wren"))

        fizzled = [event for event in result.events if event.code == "magic.device.fizzled"]
        assert [(event.item_id, event.reason) for event in fizzled] == [(DEVICE, "battle.declaration.unknown_group")]
        assert (staff.charges_remaining, staff.identified) == (5, False), template_id


def test_an_unidentified_staff_that_does_nothing_keeps_its_charge():
    """A fighter's class can use no staff's powers, so every use of one by a fighter does nothing."""
    for template_id in ("staff_of_striking", "staff_of_healing"):
        game = _fighting("Hild", template_id)
        staff = game.member(pf.named(game, "Hild")).inventory.magic_item(DEVICE)
        use = BattleDeclaration(
            character_id=pf.named(game, "Hild"), action="use_item", item_id=DEVICE, target_group_id=pf.group_id(game)
        )

        result = game.execute(ResolveBattleRound(declarations=pf.plan(game, use)))

        assert "items.device.unusable" in [event.code for event in result.events], template_id
        assert (staff.charges_remaining, staff.identified) == (5, False), template_id
