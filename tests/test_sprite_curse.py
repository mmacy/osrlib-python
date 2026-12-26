"""The sprites' collective curse (issue #500).

The OSE SRD's Sprite page says "Five sprites can collectively curse a target (no attack roll; save versus spells).
The effect is determined by the referee". A curse takes five living sprites that can act, spends all five's actions
for the round, rolls no attack, and has the target save versus spells. A failed save tells the referee that a ruling
is due, and the session applies nothing.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import AttackRolledEvent, SavingThrowRolledEvent, Visibility
from osrlib.core.monsters import MonsterAbility
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
from osrlib.crawl.events import HitEffectDueEvent, JointSpellEvent, player_copy
from osrlib.data import load_monsters
from osrlib.messages import format_message
from osrlib.persistence import save_game
from positions_fixtures import attach
from test_battle import battle_session, hold_all, prepare_spell, sleep_monsters

SPRITE_PAGE = Path(__file__).resolve().parents[1] / "srd" / "Sprite.md"


class _Fixed:
    def __init__(self, build):
        self.build = build

    def choose(self, session, group, stream):
        return self.build(session, group)


def _sprites(count, *, seed=3, distance=30):
    session = battle_session("sprite", count=count, distance=distance, seed=seed)
    for member in session.party.members:
        member.max_hp = member.current_hp = 900
    session.battle.monsters_hold_rounds = 0
    return session, session.encounter.groups[0]


def _round(session, extra=()):
    result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=extra)))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return result.events


def _curses(events):
    return [event for event in events if isinstance(event, JointSpellEvent)]


class TestTheData:
    def test_the_curse_comes_from_the_page(self):
        text = SPRITE_PAGE.read_text(encoding="utf-8")
        assert "Five sprites can collectively curse a target (no attack roll; **save versus spells**)" in text
        curse = load_monsters().get("sprite").ability("curse")
        assert not curse.manual
        assert dict(curse.params) == {"casters": 5, "save": "spells"}

    def test_the_cyclops_curse_stays_the_referees(self):
        assert load_monsters().get("cyclops").ability("curse").manual

    @pytest.mark.parametrize(
        "params",
        [{}, {"casters": 0, "save": "spells"}, {"casters": 101, "save": "spells"}, {"casters": True, "save": "spells"}],
    )
    def test_a_curse_that_play_cannot_count_is_refused(self, params):
        with pytest.raises(ValidationError):
            MonsterAbility(tag="curse", name="Curse", prose="", params=params)

    def test_a_curse_with_no_save_category_is_refused(self):
        with pytest.raises(ValidationError):
            MonsterAbility(tag="curse", name="Curse", prose="", params={"casters": 3, "save": "luck"})

    def test_a_manual_curse_takes_any_params(self):
        assert MonsterAbility(tag="curse", name="Curse", prose="", manual=True).manual


class TestTheDefaultPolicy:
    def test_five_sprites_curse_once_and_roll_no_attack(self):
        session, sprites = _sprites(5)
        events = _round(session)
        (curse,) = _curses(events)
        assert curse.caster_ids == tuple(sprites.monster_ids)
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]
        saves = [event for event in events if isinstance(event, SavingThrowRolledEvent)]
        assert [(save.target_id, save.category) for save in saves] == [(curse.target_id, "spells")]
        due = [event for event in events if isinstance(event, HitEffectDueEvent)]
        if saves[0].code != "combat.save.failed":
            assert due == []
        else:
            assert due == [
                HitEffectDueEvent(
                    monster_id=curse.caster_ids[0], target_id=curse.target_id, attack_name="curse", effect="curse"
                )
            ]
            assert events.index(due[0]) == events.index(saves[0]) + 1

    def test_the_target_is_in_the_first_row(self):
        session, _ = _sprites(5)
        first_row = {member.id for member in session.party.members[:2]}  # a 10' corridor fits two abreast
        for _ in range(4):
            (curse,) = _curses(_round(session))
            assert curse.target_id in first_row

    def test_an_invisible_member_is_never_the_target(self):
        session, _ = _sprites(5)
        first, second = session.party.members[:2]
        attach(session, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True), first.id)
        for _ in range(4):
            (curse,) = _curses(_round(session))
            assert curse.target_id == second.id

    def test_four_sprites_hold(self):
        session, _ = _sprites(4)
        events = _round(session)
        assert _curses(events) == []
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]

    @pytest.mark.parametrize(("count", "curses"), [(9, 1), (10, 2), (11, 2), (15, 3)])
    def test_each_five_sprites_curse_once(self, count, curses):
        session, _ = _sprites(count)
        assert len(_curses(_round(session))) == curses

    def test_a_sprite_that_cannot_act_doesnt_count(self):
        session, sprites = _sprites(5)
        sleep_monsters(session, [sprites.monster_ids[2]])
        assert _curses(_round(session)) == []

    def test_sprites_curse_from_where_they_stand(self):
        session, sprites = _sprites(5, distance=120)
        assert len(_curses(_round(session))) == 1
        assert sprites.distance_feet == 120


class TestAPolicyOfYourOwn:
    def test_a_curse_takes_the_next_four_sprites_that_can_act(self):
        session, sprites = _sprites(7)
        ids = sprites.monster_ids
        sleep_monsters(session, [ids[1]])
        target = session.party.members[0].id
        session.action_policies[sprites.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=ids[0], kind="curse", target_id=target)]
        )
        (curse,) = _curses(_round(session))
        assert curse.caster_ids == (ids[0], ids[2], ids[3], ids[4], ids[5])

    def test_the_casters_spend_their_actions(self):
        session, sprites = _sprites(5, distance=5)
        ids = sprites.monster_ids
        target = session.party.members[0].id
        session.action_policies[sprites.id] = _Fixed(
            lambda s, g: [
                MonsterAction(monster_id=ids[0], kind="curse", target_id=target),
                MonsterAction(monster_id=ids[0], kind="curse", target_id=target),
                *(MonsterAction(monster_id=monster_id, kind="melee", target_id=target) for monster_id in ids),
            ]
        )
        events = _round(session)
        assert len(_curses(events)) == 1
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]

    def test_a_curse_with_too_few_sprites_is_skipped_and_draws_nothing(self):
        def play(build):
            session, sprites = _sprites(5, distance=5)
            sleep_monsters(session, [sprites.monster_ids[4]])
            session.action_policies[sprites.id] = _Fixed(build)
            events = _round(session)
            return events, save_game(session)

        target = "character-0001"
        cursed, after_curse = play(
            lambda s, g: [MonsterAction(monster_id=g.monster_ids[0], kind="curse", target_id=target)]
        )
        held, after_hold = play(lambda s, g: [])
        assert _curses(cursed) == []
        assert after_curse == after_hold

    def test_a_lone_sprites_spell_attack_is_skipped_and_draws_nothing(self):
        def play(build):
            session, sprites = _sprites(5, distance=5)
            session.action_policies[sprites.id] = _Fixed(build)
            events = _round(session)
            return events, save_game(session)

        target = "character-0001"
        spells, after_spells = play(
            lambda s, g: [MonsterAction(monster_id=m, kind="melee", target_id=target, routine=0) for m in g.monster_ids]
        )
        _, after_nothing = play(lambda s, g: [])
        assert not [event for event in spells if isinstance(event, AttackRolledEvent)]
        assert after_spells == after_nothing

    def test_a_confused_sprite_attacks_no_one(self):
        def play(behaviour):
            session, sprites = _sprites(5, distance=5)
            # Every behaviour roll comes out as `behaviour`, and the sprites never re-save.
            confusion = EffectDefinition(
                kind="confusion",
                condition=Condition.CONFUSED,
                permanent=True,
                params={
                    "behaviour_dice": "1d6",
                    "behaviour_table": (f"1-6:{behaviour}",),
                    "resave_category": "spells",
                    "resave_hd_min_count": 99,
                },
            )
            for monster_id in sprites.monster_ids:
                attach(session, confusion, monster_id)
            rounds = [_round(session) for _ in range(6)]
            return rounds, save_game(session)["payload"]["run"]["rng_streams"]

        attacking, attacking_streams = play("attack_caster_group")
        for events in attacking:
            assert not [event for event in events if isinstance(event, AttackRolledEvent)]
            assert _curses(events) == []
        # A sprite that rolls an attack picks no target, so it draws as one that rolls to do nothing.
        _, idle_streams = play("no_action")
        assert attacking_streams == idle_streams

    def test_a_curse_at_an_invisible_member_is_skipped(self):
        session, sprites = _sprites(5)
        target = session.party.members[0]
        attach(session, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True), target.id)
        session.action_policies[sprites.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=g.monster_ids[0], kind="curse", target_id=target.id)]
        )
        assert _curses(_round(session)) == []

    def test_a_monster_with_no_curse_cannot_curse(self):
        session = battle_session("goblin", count=5, distance=5, seed=3)
        group = session.encounter.groups[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=g.monster_ids[0], kind="curse", target_id=target)]
        )
        assert _curses(_round(session)) == []

    def test_haste_doesnt_double_the_curse(self):
        session, sprites = _sprites(5)
        caster = prepare_spell(session, "haste", level=5)
        cast = BattleDeclaration(
            character_id=caster, action="cast", spell_id="haste", spell_mode="haste", targets=tuple(sprites.monster_ids)
        )
        _round(session, extra=(cast,))
        assert all(
            [effect.definition.kind for effect in session.ledger.active_on(monster_id)] == ["haste"]
            for monster_id in sprites.monster_ids
        )
        assert len(_curses(_round(session))) == 1


class TestWhatThePlayersSee:
    def test_the_players_see_the_curse_and_the_save_and_not_the_ruling(self):
        for seed in range(12):
            session, _ = _sprites(5, seed=seed)
            events = _round(session)
            copies = [player_copy(event) for event in events]
            curse = next(copy for copy in copies if isinstance(copy, JointSpellEvent))
            assert curse is not None
            assert any(isinstance(copy, SavingThrowRolledEvent) for copy in copies)
            assert not any(isinstance(copy, HitEffectDueEvent) for copy in copies)
            assert all(player_copy(event) is None for event in events if isinstance(event, HitEffectDueEvent))
            assert curse.ability == "curse" and "curse" in format_message(curse)

    def test_the_event_names_the_group_as_the_view_shows_it(self):
        session, sprites = _sprites(5)
        (curse,) = _curses(_round(session))
        (shown,) = [group for group in session.view(Visibility.PLAYER).encounter.groups if group.id == sprites.id]
        assert curse.group_id == sprites.id
        assert (curse.label, curse.label_plural, curse.count) == (shown.label, shown.label_plural, shown.count)
        casters = ", ".join(curse.caster_ids)
        assert format_message(curse) == (
            f"The 5 {shown.label_plural} ({sprites.id}) curse {curse.target_id} together: {casters}."
        )

    def test_a_line_counts_the_casters_when_fewer_than_the_group_cast(self):
        event = JointSpellEvent(
            caster_ids=tuple(f"monster-000{n}" for n in range(1, 6)),
            target_id="character-0001",
            group_id="group-0001",
            label="sprite",
            label_plural="sprites",
            count=7,
        )
        assert format_message(event) == (
            "5 of the 7 sprites (group-0001) curse character-0001 together: "
            "monster-0001, monster-0002, monster-0003, monster-0004, monster-0005."
        )

    def test_the_lines_read_plainly(self):
        event = JointSpellEvent(caster_ids=("monster-0001", "monster-0002"), target_id="character-0001")
        assert format_message(event) == "2 monsters curse character-0001 together: monster-0001, monster-0002."
        due = HitEffectDueEvent(
            monster_id="monster-0001", target_id="character-0001", attack_name="curse", effect="curse"
        )
        assert (
            format_message(due)
            == "Referee: character-0001 failed to save against monster-0001's curse, which the session leaves to you."
        )
