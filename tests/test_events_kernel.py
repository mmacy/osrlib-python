"""Tests for the event registry: discriminators, round-trips, codes, and messages.

Covers the kernel classes and, through `ALL_EVENT_CLASSES`, the crawl classes:
the exhaustive template and round-trip tests extend automatically as the registry
grows.
"""

import json

import pytest

from osrlib.core.effects import ModifierSpec
from osrlib.core.events import (
    KERNEL_EVENT_CLASSES,
    AttackRolledEvent,
    DamageDealtEvent,
    HitPointsReportedEvent,
    InitiativeRoll,
    InitiativeRolledEvent,
    LevelDrainedEvent,
    MoraleCheckedEvent,
    PreparedSpell,
    TurningTypeOutcome,
    Visibility,
    parse_event,
)
from osrlib.core.items import Coins
from osrlib.crawl.events import ALL_EVENT_CLASSES, DawnDuskEvent, parse_any_event
from osrlib.errors import ContentValidationError
from osrlib.messages import _TEMPLATES, format_message


def sample_event(event_class, code):
    """Build a minimal valid instance of an event class with the given code."""
    samples = {
        "InitiativeRolledEvent": dict(
            mode="side",
            entries=(InitiativeRoll(key="party", rolls=(4,), total=4),),
            order=("pc-1",),
        ),
        "AttackRolledEvent": dict(
            attacker_id="pc-1",
            defender_id="monster-0001",
            attack_name="sword",
            roll=14,
            modifier=1,
            total=15,
            required=13,
            defender_ac=4,
        ),
        "DamageDealtEvent": dict(target_id="monster-0001", attacker_id="pc-1", amount=5, rolls=(5,)),
        "DamageAbsorbedEvent": dict(target_id="monster-0001", attacker_id="pc-1", keys=("silver",)),
        "SavingThrowRolledEvent": dict(target_id="pc-1", category="death", roll=13, required=12),
        "MoraleCheckedEvent": dict(subject="trolls", score=10, roll=8),
        "ReactionRolledEvent": dict(roll=7, modifier=1, total=8, result="uncertain"),
        "HiringReactionRolledEvent": dict(
            character_id="pc-1",
            applicant_id="applicant-0001",
            rolls=(7, 11),
            charisma_modifier=1,
            modifier=1,
            total=12,
            result="accepted",
            loyalty_modifier=1,
        ),
        "LoyaltyCheckedEvent": dict(retainer_id="character-0005", loyalty=7, roll=6, passed=True),
        "ConditionGainedEvent": dict(target_id="pc-1", condition="paralysed", effect_id="effect-0001"),
        "ConditionRemovedEvent": dict(target_id="pc-1", condition="paralysed", effect_id="effect-0001"),
        "EffectAttachedEvent": dict(effect_id="effect-0001", kind="paralysis", target_ref="pc-1", expires_round=8),
        "EffectTickedEvent": dict(effect_id="effect-0001", kind="regeneration", target_ref="monster-0001", round=3),
        "EffectExpiredEvent": dict(effect_id="effect-0001", kind="paralysis", target_ref="pc-1", round=8),
        "EffectReleasedEvent": dict(effect_id="effect-0001", kind="petrification", target_ref="pc-1"),
        "HealingAppliedEvent": dict(target_id="pc-1", amount=3, source="natural"),
        "DeathEvent": dict(target_id="monster-0001"),
        "EquipmentDestroyedEvent": dict(target_id="pc-1", item_names=("Sword", "Rope")),
        "LevelDrainedEvent": dict(target_id="pc-1", levels_lost=1, new_level=3, hp_lost=6, xp_after=6000),
        "MonsterRevivedEvent": dict(target_id="monster-0001"),
        "MirrorImageDestroyedEvent": dict(target_id="monster-0001", attacker_id="pc-1"),
        "HitPointsReportedEvent": dict(target_id="monster-0001", current_hp=12, max_hp=30),
        "TargetsSelectedEvent": dict(mode="hd_budget", target_ids=("monster-0001",)),
        "SpellsMemorizedEvent": dict(
            caster_id="pc-1",
            prepared=(PreparedSpell(spell_id="cure_light_wounds"), PreparedSpell(spell_id="bless", reversed=True)),
        ),
        "SpellCastEvent": dict(caster_id="pc-1", spell_id="fire_ball", mode="damage", target_ids=("monster-0001",)),
        "SpellDisruptedEvent": dict(caster_id="pc-1", spell_id="fire_ball"),
        "DeclarationFizzledEvent": dict(
            actor_id="pc-1", item_id="magic-item-0001", reason="combat.attack.out_of_reach"
        ),
        "SpellForgottenEvent": dict(caster_id="pc-1", spell_id="sleep"),
        "SpellBookUpdatedEvent": dict(caster_id="pc-1", spell_id="web"),
        "UndeadTurnedEvent": dict(
            caster_id="pc-1",
            roll=9,
            hd_pool=7,
            types=(TurningTypeOutcome(template_id="skeleton", column="1", outcome="turn"),),
            affected_ids=("monster-0001",),
        ),
        "MagicDispelledEvent": dict(
            caster_id="pc-1", released_effect_ids=("effect-0001",), surviving_effect_ids=("effect-0002",)
        ),
        "PartyMovedEvent": dict(x=3, y=4, facing="north"),
        "PartyReorderedEvent": dict(order=("pc-2", "pc-1")),
        "LocationEnteredEvent": dict(location_kind="area", location_id="room-3", level_number=1),
        "DoorEvent": dict(x=3, y=4, direction="north", character_id="pc-1"),
        "ListenedEvent": dict(character_id="pc-1", direction="north"),
        "DetectionRolledEvent": dict(character_id="pc-1", kind="secret_doors", chance=2, roll=3, passed=False),
        "SearchCompletedEvent": dict(character_id="pc-1", kind="secret_doors", found=("secret door north",)),
        "TrapEvent": dict(trap_ref="dungeon:1:room-3", character_id="pc-1"),
        "FeatureUsedEvent": dict(
            feature_id="rusted_lever",
            feature_handle="feature:00",
            dungeon_id="delve",
            level_number=1,
            area_id="room_a",
            label="Pull the lever",
            narrative="The lever groans down.",
        ),
        "HazardAppliedEvent": dict(character_ids=("pc-1", "pc-2"), narrative="The idol's eyes flare."),
        "LastingModifierEvent": dict(
            character_id="pc-1",
            modifier_id="idol_curse",
            modifier_handle="modifier:00",
            label="The idol's curse",
            modifiers=(ModifierSpec(kind="attack_bonus", value=-2),),
        ),
        "ItemAcquiredEvent": dict(character_id="pc-1", item_ids=("torch",), coins_gp_value=100),
        "ItemConsumedEvent": dict(character_id="pc-1", item_id="iron_spikes"),
        "ItemsDroppedEvent": dict(character_id="pc-1", item_ids=("rations_standard",), coins_gp_value=200),
        "ItemsGivenEvent": dict(
            character_id="pc-1", recipient_id="pc-2", item_ids=("rations_standard",), coins_gp_value=200
        ),
        "ItemsLeftBehindEvent": dict(item_ids=("valuable-0001",), coins_gp_value=40),
        "ItemsTakenEvent": dict(character_id="pc-2", from_id="pc-1", item_ids=("tinder_box",), coins_gp_value=3),
        "ItemsRemovedEvent": dict(character_id="pc-1", item_ids=("torch", "magic-item-0001"), coins_gp_value=10),
        "MemberAddedEvent": dict(character_id="character-0005", name="Ylva", class_id="fighter", level=1),
        "MemberRemovedEvent": dict(character_id="character-0002", name="Sable", given_to="character-0001"),
        "ControlChangedEvent": dict(
            character_id="character-0004", controller_id=None, previous_controller_id="character-0001"
        ),
        "MemberKindChangedEvent": dict(
            character_id="character-0004",
            kind="retainer",
            previous_kind="player_character",
            employer_id="character-0001",
        ),
        "RetainerSetEvent": dict(
            character_id="character-0004",
            employer_id="character-0001",
            wage_cp_per_day=100,
            treasure_share_pct=50,
            xp_share_pct=50,
            owed_cp=0,
            deserting=False,
        ),
        "LoyaltyChangedEvent": dict(character_id="character-0004", loyalty=7, previous_loyalty=None),
        "RecruitRolledEvent": dict(
            ability_rolls=dict(
                scores=dict(str=9, int=9, wis=9, dex=9, con=9, cha=9),
                rolls={ability: (3, 3, 3) for ability in ("str", "int", "wis", "dex", "con", "cha")},
            )
        ),
        "ApplicantsFoundEvent": dict(
            applicants=(
                dict(
                    applicant_id="applicant-0001",
                    name="Brisa",
                    class_id="cleric",
                    level=1,
                    wage_cp_per_day=100,
                    treasure_share_pct=50,
                ),
            ),
            new_applicant_ids=("applicant-0001",),
            fee_gp=5,
            payers=("character-0001", "character-0002"),
            payments_gp=(3, 2),
        ),
        "OfferAnsweredEvent": dict(
            character_id="character-0001",
            applicant_id="applicant-0001",
            name="Brisa",
            wage_cp_per_day=200,
            treasure_share_pct=50,
            member_id="character-0005",
        ),
        "RetainerHiredEvent": dict(
            character_id="character-0005",
            employer_id="character-0001",
            wage_cp_per_day=200,
            treasure_share_pct=50,
            xp_share_pct=50,
        ),
        "ReputationChangedEvent": dict(character_id="character-0001", reputation=-1, previous_reputation=0),
        "IllWillChangedEvent": dict(ill_will=True),
        "CommandHeldEvent": dict(command_type="leave_party", character_ref="guide"),
        "WagePaidEvent": dict(
            character_id="character-0005",
            employer_id="character-0001",
            wage_cp=100,
            paid_cp=60,
            owed_cp=40,
            payers=("character-0001",),
            payments_cp=(60,),
        ),
        "TreasureShareDueEvent": dict(
            character_id="character-0005",
            employer_id="character-0001",
            gain_cp=275_000,
            total_shares=550,
            treasure_share_pct=50,
            share_cp=25_000,
            owed_cp=25_000,
        ),
        "RetainerPaidEvent": dict(
            character_id="character-0005",
            employer_id="character-0001",
            paid_cp=25_000,
            bonus_cp=1_000,
            owed_cp=0,
            payers=("character-0001", "character-0002"),
            payments_cp=(20_000, 6_000),
        ),
        "RetainersSettledEvent": dict(character_ids=("character-0005",)),
        "ClassChosenEvent": dict(
            character_id="character-0005",
            class_id="fighter",
            previous_class_id="normal_human",
            level=1,
            xp_before=2500,
            xp_after=1999,
            hp_rolled=6,
            hp_gained=3,
            unequipped_item_ids=("magic-item-0002",),
        ),
        "TrapStateSetEvent": dict(trap_ref="delve:1:pit_room", kind="room", state="disarmed", previous_state="armed"),
        "PartyColumnsSetEvent": dict(columns=2),
        "HiddenStateSetEvent": dict(ref="delve:1:flagstone", kind="treasure_cache", found=True),
        "AreaResolvedEvent": dict(area_ref="delve:1:room_a", forgotten_monster_ids=("monster-0001",)),
        "ParleyUnansweredEvent": dict(character_id="character-0001"),
        "EncounterRoundPassedEvent": dict(round=1, stance="hostile"),
        "ParleyAnsweredEvent": dict(
            character_id="character-0001",
            stance="friendly",
            changed=True,
            monster_ids=("monster-0001",),
            area_ref="delve:1:room_a",
        ),
        "MonsterDisintegratedEvent": dict(monster_id="monster-0001", group_id="group-0001"),
        "SleeperWokenEvent": dict(waker_id="character-0001", sleeper_id="character-0003"),
        "ItemReadiedEvent": dict(
            character_id="character-0001",
            item_id="two_handed_sword",
            put_away_ids=("shield",),
            item_names={"two_handed_sword": "two-handed sword", "shield": "shield"},
            item_names_plural={"two_handed_sword": "two-handed swords", "shield": "shields"},
        ),
        "MonsterRevealedEvent": dict(
            monster_id="monster-0001",
            group_id="group-0001",
            family_id="doppelganger",
            display_name="doppelgänger",
            display_name_plural="doppelgängers",
            apparent_family_id="goblin",
        ),
        "LightEvent": dict(character_id="pc-1", source="torch"),
        "RestedEvent": dict(kind="night"),
        "RestEndedEvent": dict(reason="completed", days=3, days_asked=3, rounds_total=25920),
        "FatigueEvent": dict(),
        "ProvisionsEvent": dict(character_id="pc-1", kind="food"),
        "WanderingCheckEvent": dict(chance=2, roll=5, encounter=False),
        "EncounterStartedEvent": dict(monster_name="Goblin", count=4, distance_feet=60),
        "SurpriseRolledEvent": dict(side="party", threshold=2, roll=1, surprised=True),
        "StanceChangedEvent": dict(stance="hostile"),
        "EvasionEvent": dict(),
        "PursuitEvent": dict(round=3, gap_feet=40),
        "ExhaustionEvent": dict(),
        "LootDroppedEvent": dict(item_ids=("torch", "torch", "magic-item-0001"), coins_gp_value=12),
        "EncounterEndedEvent": dict(outcome="evaded"),
        "BattleStartedEvent": dict(),
        "BattleRoundEvent": dict(round=2),
        "SpellDeclaredEvent": dict(caster_id="pc-1", spell_id="sleep"),
        "DeclarationDroppedEvent": dict(character_id="pc-1", cause="afraid", spell_id="sleep"),
        "GroupMovedEvent": dict(group_id="group-1", distance_feet=30),
        "MemberMovedEvent": dict(
            character_id="pc-1", move="close", advance_feet=25, group_id="group-1", distance_feet=5
        ),
        "MemberWithdrewEvent": dict(character_id="pc-1", replacement_id="pc-3"),
        "PartyLineMovedEvent": dict(feet=10, advance_feet={"pc-1": 0}, group_distance_feet={"group-1": 40}),
        "PartyRanksChangedEvent": dict(ranks=(("pc-1",),), front_rank=("pc-1",), group_front_ranks={"group-1": ()}),
        "FallenStruckEvent": dict(
            character_id="pc-1",
            target_id="monster-0001",
            group_id="group-1",
            item_id="sword",
            item_names={"sword": "sword"},
            item_names_plural={"sword": "swords"},
        ),
        "HideAttemptedEvent": dict(character_id="pc-1"),
        "MonsterFledEvent": dict(group_id="group-1"),
        "MonsterEscapedEvent": dict(group_id="group-1"),
        "MonstersLeftBehindEvent": dict(group_id="group-2", source_group_id="group-1", count=2),
        "MonsterDefeatedEvent": dict(monster_id="monster-0001", template_id="goblin", outcome="slain", xp=5),
        "BattleEndedEvent": dict(),
        "FlagSetEvent": dict(key="portcullis_open", value=True),
        "MonstersSpawnedEvent": dict(template_id="goblin", monster_ids=("monster-0001",)),
        "EncounterGroupJoinedEvent": dict(group_id="group-0002", label="goblin", count=2, distance_feet=30),
        "XpAwardedEvent": dict(character_id="pc-1", award=100, modified_award=110, level_after=2),
        "CharacterLeveledUpEvent": dict(
            character_id="pc-1",
            level_before=1,
            level_after=2,
            hp_gained=5,
            hp_roll=4,
            con_applied=True,
            title="Warrior",
        ),
        "TimeAdvancedEvent": dict(n=2, unit="turn", rounds_total=120),
        "DawnDuskEvent": dict(moment="dusk", rounds_total=3600),
        "TimeElapsedEvent": dict(turns=6, since_flag="mine.workers", rounds_total=360),
        "GameOverEvent": dict(cause="party_fallen"),
        "DiceRolledEvent": dict(expression="2d6", total=7, rolls=(3, 4)),
        "HoardGeneratedEvent": dict(
            cache_ref="cache-0001",
            treasure_types=("A",),
            coins_gp_value=120,
            valuable_ids=("valuable-0001",),
            magic_item_ids=("magic-item-0001",),
        ),
        "ItemUsedEvent": dict(character_id="character-0001", instance_id="magic-item-0001"),
        "ItemIdentifiedEvent": dict(instance_id="magic-item-0001", template_id="potion_of_healing"),
        "CurseRevealedEvent": dict(
            character_id="character-0001", instance_id="magic-item-0001", template_id="cursed_armour_minus_1"
        ),
        "NpcPartySpawnedEvent": dict(
            party_kind="basic", npc_ids=("npc-0001",), class_ids=("fighter",), levels=(2,), alignment="lawful"
        ),
        "AdventureXpAwardEvent": dict(monster_xp=100, treasure_xp=250, share=87, survivors=("character-0001",)),
        "TreasureSoldEvent": dict(character_id="character-0001", instance_ids=("valuable-0001",), gp_value=500),
        "CoinsExchangedEvent": dict(character_id="character-0001", given=Coins(gp=5), received=Coins(pp=1)),
        "CarryingTreasureSetEvent": dict(character_id="character-0002", carrying=True),
        "HealingPurchasedEvent": dict(character_id="character-0001", service="cure_light_wounds", cost_gp=25),
        "TriggerFiredEvent": dict(trigger_id="lever-east"),
        "JournalEntryAddedEvent": dict(text="The lever grinds; somewhere below, a portcullis rises.", rounds=12),
        "NoteRecordedEvent": dict(text="The east lever is the only one that answers."),
        "QuestActivatedEvent": dict(quest_id="the-idol", name="The Jade Idol", narrative="Sister Halda wants it back."),
        "ObjectiveRevealedEvent": dict(quest_id="the-idol", objective_id="return-home"),
        "ObjectiveCompletedEvent": dict(
            quest_id="the-idol", objective_id="recover-idol", narrative="The idol is lighter than it looks."
        ),
        "QuestCompletedEvent": dict(quest_id="the-idol", name="The Jade Idol", narrative="The bells answer."),
        "QuestFailedEvent": dict(quest_id="the-idol", name="The Jade Idol", narrative="The idol is dust."),
        "AdventureCompletedEvent": dict(quest_id="the-idol"),
        "AdventureLeftEvent": dict(),
        "AdventureResumedEvent": dict(rounds_away=25_920),
        "HitEffectDueEvent": dict(
            monster_id="monster-0001", target_id="character-0001", attack_name="spell", effect="curse"
        ),
        "GroupMoraleSetEvent": dict(group_id="group-0001", score=8),
        "JointSpellEvent": dict(caster_ids=("monster-0001", "monster-0002"), target_id="character-0001"),
        "TacticalRoundEvent": dict(round=2, moves={"character-0001": "retreat"}),
        "TacticalInitiativeRolledEvent": dict(
            mode="individual",
            entries=(
                InitiativeRoll(key="character-0001", rolls=(4,), total=4),
                InitiativeRoll(key="monster-0001", rolls=(2,), total=2),
            ),
            order=("character-0001", "monster-0001"),
            unseen=("monster-0001",),
        ),
        "CombatantBlockedEvent": dict(combatant_id="character-0001", square=(3, 1)),
        "CombatantFacedEvent": dict(combatant_id="character-0001", facing="north", toward_id="monster-0001"),
        "TacticalTurnEvent": dict(combatant_id="monster-0001", group_id="group-0001", label="goblin"),
        "CombatantMovedEvent": dict(
            combatant_id="character-0001", path=((1, 0), (2, 1)), facing="southeast", cost=3, movement_left=13
        ),
        "CombatantPlacedEvent": dict(combatant_id="character-0001", square=(1, 0), facing="east"),
        "CombatantLeftEvent": dict(combatant_id="character-0001", exit="0,0:west"),
        "BattlefieldSetEvent": dict(width=12, height=4),
        "GroupApproachedEvent": dict(group_id="group-1", distance_feet=240),
        "HexEnteredEvent": dict(at="0202", terrain="forest", name="Crow Tor"),
        "HexReachedEvent": dict(at="0202", reckoned="0302", direction="southeast"),
        "CourseRolledEvent": dict(roll=1, chance=2, veer=1),
        "EvasionRolledEvent": dict(chance=35, roll=36, escaped=False),
        "FlightEvent": dict(day=1, direction="north"),
        "FlightRolledEvent": dict(heading=1, catch_up=2),
        "EncounterCheckEvent": dict(at="0202", terrain="forest", chance=2, roll=1, encounter=True),
        "BearingsFoundEvent": dict(at="0202", reckoned="0302", reason="landmark"),
        "ForagingEvent": dict(roll=1, people=4),
        "MarchEndedEvent": dict(direction="northeast", rounds=720),
        "RestOwedEvent": dict(),
    }
    fields = samples[event_class.__name__]
    if event_class is DawnDuskEvent:
        # The event refuses a code that contradicts its moment, so the moment follows the code.
        fields = {**fields, "moment": code.rsplit(".", 1)[1]}
    return event_class(code=code, **fields)


def all_shipped_events():
    return [(event_class, code) for event_class in ALL_EVENT_CLASSES for code in sorted(event_class.allowed_codes)]


def kernel_shipped_events():
    return [(event_class, code) for event_class in KERNEL_EVENT_CLASSES for code in sorted(event_class.allowed_codes)]


class TestDiscriminator:
    def test_every_event_declares_a_unique_event_type(self):
        types = [event_class.model_fields["event_type"].default for event_class in ALL_EVENT_CLASSES]
        assert len(set(types)) == len(types)
        assert all(isinstance(value, str) and value for value in types)

    def test_every_event_declares_a_closed_code_set(self):
        for event_class in ALL_EVENT_CLASSES:
            assert event_class.allowed_codes, event_class.__name__

    @pytest.mark.parametrize(("event_class", "code"), kernel_shipped_events())
    def test_round_trip_through_json(self, event_class, code):
        event = sample_event(event_class, code)
        payload = json.loads(json.dumps(event.model_dump(mode="json")))
        parsed = parse_event(payload)
        assert parsed == event
        assert type(parsed) is event_class

    @pytest.mark.parametrize(("event_class", "code"), all_shipped_events())
    def test_round_trip_through_the_combined_parser(self, event_class, code):
        event = sample_event(event_class, code)
        payload = json.loads(json.dumps(event.model_dump(mode="json")))
        parsed = parse_any_event(payload)
        assert parsed == event
        assert type(parsed) is event_class

    def test_combined_parser_skips_unknown_types(self):
        assert parse_any_event({"event_type": "quantum_flux", "code": "a.b", "visibility": "player"}) is None

    def test_unknown_fields_tolerated(self):
        event = sample_event(DamageDealtEvent, "combat.damage.dealt")
        payload = event.model_dump(mode="json")
        payload["field_from_the_future"] = {"nested": True}
        assert parse_event(payload) == event

    def test_unknown_event_type_is_skippable(self):
        assert parse_event({"event_type": "quantum_flux", "code": "a.b", "visibility": "player"}) is None

    def test_known_type_with_malformed_payload_raises(self):
        with pytest.raises(ContentValidationError):
            parse_event({"event_type": "damage_dealt", "code": "combat.damage.dealt", "visibility": "player"})

    def test_code_outside_the_declared_set_rejected(self):
        with pytest.raises(ValueError):
            sample_event(AttackRolledEvent, "combat.attack.fumbled")


class TestVisibility:
    def test_morale_is_referee_only(self):
        event = sample_event(MoraleCheckedEvent, "combat.morale.held")
        assert event.visibility is Visibility.REFEREE

    def test_hit_point_state_is_referee_only(self):
        event = sample_event(HitPointsReportedEvent, "combat.state.hit_points")
        assert event.visibility is Visibility.REFEREE

    def test_no_player_event_carries_remaining_hit_points(self):
        # Monster HP is hidden by design: the damage event carries the amount only.
        assert "current_hp" not in DamageDealtEvent.model_fields
        assert DamageDealtEvent.model_fields["visibility"].default is Visibility.PLAYER

    def test_effect_bookkeeping_is_referee_visibility(self):
        for name in ("EffectAttachedEvent", "EffectTickedEvent", "EffectExpiredEvent", "EffectReleasedEvent"):
            event_class = next(cls for cls in KERNEL_EVENT_CLASSES if cls.__name__ == name)
            assert event_class.model_fields["visibility"].default is Visibility.REFEREE


class TestMessages:
    def test_every_shipped_code_has_a_real_template(self):
        shipped = {code for event_class in ALL_EVENT_CLASSES for code in event_class.allowed_codes}
        assert shipped == set(_TEMPLATES)

    @pytest.mark.parametrize(("event_class", "code"), all_shipped_events())
    def test_formatting_never_returns_the_bare_code(self, event_class, code):
        message = format_message(sample_event(event_class, code))
        assert message and message != code

    def test_formatter_is_total_on_unknown_codes(self):
        drained = LevelDrainedEvent(
            code="combat.drain.drained", target_id="pc-1", levels_lost=1, new_level=2, hp_lost=4
        )
        unknown = drained.model_copy(update={"code": "combat.drain.drained"})
        assert format_message(unknown)
        # Simulate a future code by formatting an event the map doesn't know.
        from osrlib.core.events import Event

        class FutureEvent(Event):
            pass

        event = FutureEvent(code="combat.future.thing", visibility=Visibility.PLAYER)
        assert format_message(event) == "combat.future.thing"

    def test_formatting_goldens(self):
        attack = sample_event(AttackRolledEvent, "combat.attack.hit")
        assert format_message(attack) == "pc-1 hits monster-0001 with sword: rolled 14+1 = 15, needing 13."
        damage = sample_event(DamageDealtEvent, "combat.damage.dealt")
        assert format_message(damage) == "monster-0001 takes 5 damage from pc-1."
        morale = sample_event(MoraleCheckedEvent, "combat.morale.broke")
        assert format_message(morale) == "Morale check for trolls (ML 10): rolled 8, so they flee."
        initiative = sample_event(InitiativeRolledEvent, "combat.initiative.rolled")
        assert format_message(initiative) == "Initiative (side): party 4. Order: pc-1."

    def test_a_morale_line_puts_the_modifier_on_the_score(self):
        """#847: a morale modifier is a bonus or penalty to morale, so the line shows it beside the score."""
        held = sample_event(MoraleCheckedEvent, "combat.morale.held").model_copy(
            update={"score": 7, "roll": 8, "modifier": 1, "held": True}
        )
        broke = held.model_copy(update={"code": "combat.morale.broke", "roll": 7, "modifier": -1, "held": False})

        assert format_message(held) == "Morale check for trolls (ML 7+1): rolled 8, so they fight on."
        assert format_message(broke) == "Morale check for trolls (ML 7-1): rolled 7, so they flee."

    def test_an_attack_on_a_retreating_defender_says_so(self):
        """#437: a hit or a miss on a defender who turned to run names it as retreating, a back-stab too."""
        hit = sample_event(AttackRolledEvent, "combat.attack.hit").model_copy(update={"defender_retreating": True})
        missed = hit.model_copy(update={"code": "combat.attack.missed", "total": 9, "roll": 8})
        stab = missed.model_copy(update={"back_stab": True})

        assert format_message(hit) == "pc-1 hits the retreating monster-0001 with sword: rolled 14+1 = 15, needing 13."
        assert format_message(missed) == (
            "pc-1 misses the retreating monster-0001 with sword: rolled 8+1 = 9, needing 13."
        )
        assert format_message(stab) == (
            "pc-1 misses a back-stab on the retreating monster-0001 with sword: rolled 8+1 = 9, needing 13."
        )
