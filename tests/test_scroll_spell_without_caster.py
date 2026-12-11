"""A scroll of a spell that no built-in class casts is refused, not raised (found in the review of #420).

A scroll's spell resolves at `minimum_caster_level`, the lowest level at which a built-in class of the spell's list
has a slot of its level. An adventure can bundle a spell that has no such level: one on a list only a class you write
uses, such as `"druid"`, or a 6th-level spell on the cleric list, which no built-in cleric can cast. In 2.13.0 a read
of such a scroll raised `ValueError` from `GameSession.execute` with `UseItem`, from a battle round, and from
`preview_battle_round`. Now each read is refused with `items.scroll.unknown_spell`, and the views pass over the
spell's scroll count.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import SpellTemplate
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import EnterDungeon, GrantItem, LightSource, UseItem
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView
from osrlib.data import load_spells
from test_custom_class import custom, member
from test_preview_missile_candidates import _battle

UNKNOWN_SPELL = "items.scroll.unknown_spell"


def _druid_dart() -> SpellTemplate:
    """*Magic missile* on the `druid` list, which no built-in class casts."""
    document = {**load_spells().get("magic_missile").model_dump(), "id": "druid_dart", "name": "Druid dart"}
    return SpellTemplate.model_validate({**document, "spell_list": "druid"})


def _deep_prayer() -> SpellTemplate:
    """*Cure light wounds* as a 6th-level cleric spell, a level no built-in cleric has a slot of."""
    document = {**load_spells().get("cure_light_wounds").model_dump(), "id": "deep_prayer", "name": "Deep prayer"}
    return SpellTemplate.model_validate({**document, "level": 6})


def _druid_class():
    """A class of your own that casts from the `druid` list, arcane, so it may read a scroll that isn't divine."""
    base = custom("magic_user", "druid")
    abilities = [
        {**ability.model_dump(), "params": {**ability.params, "spell_list": "druid"}}
        if ability.tag == "arcane_magic"
        else ability.model_dump()
        for ability in base.abilities
    ]
    return custom("magic_user", "druid", abilities=abilities)


def _scroll(instance_id: str, spell_list: str, spell_id: str) -> MagicItemInstance:
    return MagicItemInstance(
        instance_id=instance_id,
        template_id="spell_scroll_1",
        identified=True,
        state={"spell_list": spell_list, "spells": (spell_id,)},
    )


def _adventure() -> Adventure:
    """A hall two cells deep and 260' long, bundling *druid dart* and *deep prayer*.

    The party enters at the hall's west end, where it sees 250' down the hall, so each of `_battle`'s groups, the
    farthest at 250', opens at its distance.
    """
    edges = {f"{x},{y}:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 26) for y in (0, 1)}
    edges.update({f"{x},1:north": Edge(kind=EdgeKind.OPEN) for x in range(26)})
    room = AreaSpec(id="hall", name="Hall", cells=tuple((x, y) for y in (0, 1) for x in range(26)))
    level = LevelSpec(number=1, width=26, height=2, entrance=(0, 0), edges=edges, areas=(room,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(
        name="A",
        town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}),
        dungeons=(crypt,),
        spells=(_druid_dart(), _deep_prayer()),
    )


def _party():
    """Hild, Wren the magic-user with a druid scroll, Tam the cleric with a 6th-level scroll, and Rowan the druid."""
    wren = pf.character("Wren", "magic_user", level=6)
    wren.inventory.items.append(_scroll("magic-item-9101", "magic_user", "druid_dart"))
    tam = pf.character("Tam", "cleric", level=14)
    tam.inventory.items.append(_scroll("magic-item-9102", "cleric", "deep_prayer"))
    rowan = member(_druid_class(), "Rowan", level=1, xp=0)
    rowan.inventory.items.append(_scroll("magic-item-9103", "druid", "druid_dart"))
    return [pf.character("Hild", "fighter"), wren, tam, rowan]


READS = {
    "a druid scroll read by a magic-user": ("Wren", "magic-item-9101", "druid_dart", "missiles"),
    "a 6th-level cleric scroll": ("Tam", "magic-item-9102", "deep_prayer", "heal"),
    "a druid scroll read by a druid": ("Rowan", "magic-item-9103", "druid_dart", "missiles"),
}


def _exploring() -> GameSession:
    """The party in the dungeon with a lit torch, so a member can read a scroll."""
    game = GameSession.new(Party(members=_party()), _adventure(), seed=1)
    hild = pf.named(game, "Hild")
    assert game.execute(GrantItem(character_id=hild, item_id="torch", quantity=6)).accepted
    assert game.execute(GrantItem(character_id=hild, item_id="tinder_box")).accepted
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    for _ in range(20):
        lit = game.execute(LightSource(character_id=hild, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    assert game.party_light()[0], "precondition: the party carries a lit torch"
    return game


@pytest.mark.parametrize("read", list(READS))
def test_use_item_refuses_the_read(read):
    game = _exploring()
    name, item_id, spell_id, mode = READS[read]
    target = pf.named(game, "Hild")
    before = pf.state_without_logs(game)

    result = game.execute(
        UseItem(character_id=pf.named(game, name), item_id=item_id, spell_id=spell_id, mode=mode, targets=(target,))
    )

    assert [rejection.code for rejection in result.rejections] == [UNKNOWN_SPELL]
    assert result.rejections[0].params == {"item": item_id}
    assert pf.state_without_logs(game) == before


@pytest.mark.parametrize("read", list(READS))
def test_a_battle_declaration_the_plan_preview_and_a_candidate_refuse_the_read(read):
    game = _battle(_party(), _adventure(), light=True)
    name, item_id, spell_id, mode = READS[read]
    reader = pf.named(game, name)
    goblin = game.encounter.groups[0].monster_ids[0]
    declaration = pf.declare(reader, "use_item", item_id=item_id, spell_id=spell_id, spell_mode=mode)
    aimed = declaration.model_copy(update={"targets": (goblin,)})

    candidate = BattleCandidate(declaration=declaration, target_field="targets", target_ids=(goblin,))
    preview = preview_battle_round(game, [aimed], [candidate])
    refused = pf.refused(game, aimed)

    expected = [(UNKNOWN_SPELL, {"item": item_id, "character": reader})]
    assert [(r.code, dict(r.params)) for r in preview.rejections[reader]] == expected
    assert [(r.code, dict(r.params)) for r in preview.candidates[0].rejections[goblin]] == expected
    assert refused == expected


def test_both_views_build_and_have_no_scroll_count_for_such_a_spell():
    game = _exploring()

    player = game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)

    assert isinstance(player, PlayerView)
    rowan = next(sheet for sheet in player.party if sheet.name == "Rowan")
    assert "druid_dart" in player.spell_modes
    assert player.spell_modes["druid_dart"][0].scroll_missile_count is None
    assert rowan.missile_counts == {"druid_dart": 1}
