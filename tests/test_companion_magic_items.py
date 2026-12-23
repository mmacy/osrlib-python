"""A companion can join with magic items, and a consequence can name them (#854)."""

import pytest

from crawl_fixtures import build_party
from osrlib.core.items import MagicItemInstance
from osrlib.core.treasure import TREASURE_STREAM
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    DamageMember,
    EnterDungeon,
    GrantCoins,
    GrantItem,
    HealMember,
    JoinParty,
    LeaveParty,
    RemoveItem,
    SetFlag,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, FlagSetPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game


def knight(*item_ids: str, class_id: str = "fighter") -> CharacterSpec:
    return CharacterSpec(id="knight", name="Aldous", class_id=class_id, level=3, item_ids=item_ids)


def adventure(spec: CharacterSpec, *triggers: TriggerSpec) -> Adventure:
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    return Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        characters=(spec,),
        triggers=triggers,
    )


def joined(*item_ids: str, class_id: str = "fighter"):
    document = adventure(knight(*item_ids, class_id=class_id))
    validate_adventure(document, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), document, seed=5)
    assert session.execute(JoinParty(character_ref="knight")).accepted
    return session, session.party.members[-1]


def held(member) -> list[str]:
    return [
        instance.template_id if isinstance(instance, MagicItemInstance) else instance.template.id
        for instance in member.inventory.equipped_instances()
    ]


def test_a_magic_weapon_and_armour_are_worn_in_place_of_later_mundane_ones():
    session, member = joined("sword_plus_1", "armour_plus_1", "shield_plus_1", "plate_mail", "shield", "sword")
    assert sorted(held(member)) == sorted(["armour_plus_1", "shield_plus_1", "sword_plus_1"])
    assert all(instance.identified for instance in member.inventory.all_instances() if hasattr(instance, "identified"))
    assert [instance.template.id for instance in member.inventory.items] == ["plate_mail", "shield", "sword"]
    restored = load_game(save_game(session))
    assert held(restored.party.members[-1]) == held(member)


def test_magic_arms_keep_to_the_class_and_the_hands():
    _, cleric = joined("sword_plus_1", "staff_of_healing", "shield_plus_1", class_id="cleric")
    assert held(cleric) == ["staff_of_healing"]
    assert [instance.template_id for instance in cleric.inventory.items] == ["sword_plus_1", "shield_plus_1"]


def test_an_item_that_rolls_draws_on_the_treasure_stream_and_stays_in_the_pack():
    session, member = joined("wand_of_fear", "ring_of_protection")
    assert held(member) == []
    wand = member.inventory.items[0]
    assert wand.charges_remaining is not None and wand.charges_remaining > 0
    assert TREASURE_STREAM in session.streams.export_states()


def test_a_cursed_item_arrives_with_its_curse_revealed():
    _, member = joined("sword_minus_1_cursed")
    assert [(item.identified, item.cursed_revealed) for item in member.inventory.wielded] == [(True, True)]


def test_a_companion_with_no_magic_item_draws_nothing_on_the_treasure_stream():
    session, _ = joined("sword", "plate_mail")
    assert TREASURE_STREAM not in session.streams.export_states()


def test_an_unknown_id_is_still_refused():
    with pytest.raises(ContentValidationError, match="carries unknown item 'sword_plus_9'"):
        validate_adventure(adventure(knight("sword_plus_9")), load_monsters(), load_equipment())


def entered(*consequences) -> TriggerSpec:
    return TriggerSpec(id="t", when=DungeonEnteredPattern(dungeon_id="d"), consequences=consequences)


def play(*consequences, join: bool = True, leave: bool = False) -> GameSession:
    document = adventure(knight("sword"), entered(*consequences))
    validate_adventure(document, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), document, seed=5)
    session.register_listener(Interpreter(session))
    if join:
        assert session.execute(JoinParty(character_ref="knight")).accepted
    if leave:
        assert session.execute(LeaveParty(character_ref="knight")).accepted
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    return session


def notes(session: GameSession) -> list[str]:
    return [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]


def test_consequences_reach_a_companion_the_referee_controls():
    session = play(
        GrantItem(character_id="knight", item_id="torch"),
        GrantCoins(character_id="knight", coins={"gp": 7}),
        DamageMember(character_id="knight", amount=3),
        HealMember(character_id="knight", amount=1),
        RemoveItem(character_id="knight", item_id="sword"),
    )
    member = session.party.members[-1]
    assert notes(session) == []
    assert member.max_hp - member.current_hp == 2
    assert member.inventory.purse.gp == 7
    assert [instance.template.id for instance in member.inventory.all_instances()] == ["torch"] * 1


@pytest.mark.parametrize(("join", "leave"), [(False, False), (True, True)])
def test_a_consequence_for_a_companion_who_isnt_in_the_party_is_dropped(join, leave):
    session = play(
        GrantItem(character_id="knight", item_id="torch"), SetFlag(key="k", value=True), join=join, leave=leave
    )
    assert notes(session) == ["trigger t: consequence 0 (grant_item) dropped (knight is not in the party)"]
    assert session.flags.get("k") is True


def test_a_reward_after_the_join_in_the_same_consequences_reaches_them():
    session = play(JoinParty(character_ref="knight"), GrantItem(character_id="knight", item_id="torch"), join=False)
    assert notes(session) == []
    assert any(instance.template.id == "torch" for instance in session.party.members[-1].inventory.items)


def test_validation_refuses_a_character_the_adventure_doesnt_define():
    document = adventure(knight(), entered(GrantItem(character_id="squire", item_id="torch")))
    with pytest.raises(ContentValidationError, match="names character 'squire'"):
        validate_adventure(document, load_monsters(), load_equipment())


def test_a_trigger_on_a_flag_can_name_a_companion():
    trigger = TriggerSpec(
        id="f", when=FlagSetPattern(key="go"), consequences=(GrantItem(character_id="knight", item_id="torch"),)
    )
    validate_adventure(adventure(knight(), trigger), load_monsters(), load_equipment())
