"""Generate the phase 20 goldens: a characterization of the range-track battle, rule by rule.

The goldens record what a battle does today across the rules that `osrlib.crawl.battle` applies, so that a
refactor of that module can show it changed no draw and no event. Each golden file holds the scenarios of one
theme, and each scenario is a whole battle played through `GameSession.execute` from a fixed master seed: the
party is outfitted by command, enters the dungeon, meets the monsters a `SpawnMonsters` brings, and
`ResolveBattleRound` runs round after round until the battle ends. A script reads the session as it goes, the way
a game reads the player view, and the command log it leaves is what the test replays. A script can also send a
command it expects the session to refuse, or preview a round, and the golden records the answer beside the point
in the command log where it came.

Each scenario lists its beats: the events that show it reached the rule it is there for. The generator refuses to
write a golden whose scenario missed a beat, and the test checks the beats again on the golden, so a golden that
silently stopped covering its rule fails loudly.

A scenario whose rule needs particular dice names its seed in a constant, with a comment that says what the seed
gives. `uv run python tests/generate_phase20_goldens.py --search NAME [START]` scans seeds for the scenario called
NAME and prints the first that reaches every beat.

Run `uv run python tests/generate_phase20_goldens.py` to write every file, or pass golden file stems, like
`phase20_melee`, to write only those. Explain any golden change in the commit message.
"""

import json
import sys
from collections.abc import Callable
from pathlib import Path

from osrlib.core.clock import TimeUnit
from osrlib.core.events import Event, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.battle import BattleCandidate
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    CastSpell,
    EndEncounter,
    EngageBattle,
    ResolveBattleRound,
    SessionMode,
    SetGroupMorale,
    SpawnMonsters,
    SpawnNpcParty,
    Wait,
)
from osrlib.data import load_monsters, load_spells
from osrlib.messages import format_message
from phase20_fixtures import (
    Beat,
    Member,
    Run,
    Scenario,
    ScenarioFailed,
    code,
    corridor,
    events_of,
    hall,
    has,
    missing_beats,
    serialize_events,
)

GOLDEN_DIR = Path(__file__).parent / "goldens"

MAX_SCRIPTED_ROUNDS = 30
"""The most rounds a scripted battle may run before the scenario counts as stuck."""


# ---------------------------------------------------------------------- reading events


def battle_rounds(events: list[dict]) -> list[list[dict]]:
    """The events of each battle round, each list starting with its `battle.round.started`."""
    rounds: list[list[dict]] = []
    for event in events:
        if event.get("code") == "battle.round.started":
            rounds.append([])
        if rounds:
            rounds[-1].append(event)
    return rounds


def attacks(events: list[dict], attacker_id: str | None = None, **fields) -> list[dict]:
    found = [event for event in events if event.get("event_type") == "attack_rolled"]
    if attacker_id is not None:
        found = [event for event in found if event["attacker_id"] == attacker_id]
    return [event for event in found if all(event.get(key) == value for key, value in fields.items())]


def is_member(combatant_id: str) -> bool:
    return combatant_id.startswith("character-")


def round_log(golden: dict) -> list[tuple[dict, list[dict]]]:
    """Each `resolve_battle_round` command beside the events of the round it played."""
    resolves = [command for command in golden["command_log"] if command["command_type"] == "resolve_battle_round"]
    return list(zip(resolves, battle_rounds(golden["event_log"]), strict=True))


def declare(member_id: str, action: str = "hold", **fields) -> BattleDeclaration:
    return BattleDeclaration(character_id=member_id, action=action, **fields)


# ---------------------------------------------------------------------- melee

HILD = Member("Hild", "fighter", armour="plate_mail", weapons=("sword",))
BROM = Member("Brom", "fighter", armour="plate_mail", weapons=("two_handed_sword",))
WREN_HASTE = Member("Wren", "magic_user", level=5, hp=30, spells=("haste", "magic_missile"))
HILD_ID, BROM_ID = "character-0001", "character-0002"

MELEE_SEED = 0
"""Seed 0: the hobgoblins close first in round 1, the hasted Hild swings twice, and in a later round the party wins
initiative while Brom's slow blow still comes after the hobgoblins' attacks.
"""


def play_melee(run: Run) -> None:
    run.outfit()
    run.spawn("hobgoblin", 4, 25)
    hild, brom, wren = run.id("Hild"), run.id("Brom"), run.id("Wren")
    group = run.group()
    # Round 1: Hild closes and attacks the group's default target, Brom closes and swings his slow two-handed
    # sword, and Wren hastes Hild.
    run.round(
        declare(hild, "attack", target_group_id=group, move="close"),
        declare(brom, "attack", target_group_id=group, move="close"),
        declare(wren, "cast", spell_id="haste", spell_mode="haste", targets=(hild,)),
    )
    # Round 2: the hasted Hild names the second living monster and swings twice.
    named = run.living(group)
    if len(named) < 2 or not run.able("Hild"):
        raise ScenarioFailed("the second round has nothing to name")
    run.round(
        declare(hild, "attack", target_group_id=group, targets=(named[1],)),
        declare(brom, "attack", target_group_id=group),
    )
    run.fight_on()


def closed_and_attacked(golden: dict) -> bool:
    """Hild closed in the movement step and attacked in the same round."""
    for _, round_ in round_log(golden):
        moved = events_of(round_, code="battle.member.moved", character_id=HILD_ID, move="close")
        if moved and attacks(round_, HILD_ID):
            return True
    return False


def named_target_struck(golden: dict) -> bool:
    """A round where Hild named a monster that isn't the group's first living one, and her first blow struck it."""
    for command, round_ in round_log(golden):
        declared = next(item for item in command["declarations"] if item["character_id"] == HILD_ID)
        blows = attacks(round_, HILD_ID)
        if declared["targets"] and blows and blows[0]["defender_id"] == declared["targets"][0]:
            return True
    return False


def default_target_struck(golden: dict) -> bool:
    for command, round_ in round_log(golden):
        declared = next(item for item in command["declarations"] if item["character_id"] == BROM_ID)
        if declared["action"] == "attack" and not declared["targets"] and attacks(round_, BROM_ID):
            return True
    return False


def hasted_double_swing(golden: dict) -> bool:
    return any(len(attacks(round_, HILD_ID)) >= 2 for _, round_ in round_log(golden))


def slow_blow_last(golden: dict) -> bool:
    """In some round the party won initiative, and still Brom's slow blow came after a monster's attack."""
    for _, round_ in round_log(golden):
        initiative = next((event for event in round_ if event.get("code") == "combat.initiative.rolled"), None)
        if initiative is None or not is_member(initiative["order"][0]):
            continue
        indices = [index for index, event in enumerate(round_) if event.get("event_type") == "attack_rolled"]
        monster = [index for index in indices if not is_member(round_[index]["attacker_id"])]
        brom = [index for index in indices if round_[index]["attacker_id"] == BROM_ID]
        if monster and brom and min(brom) > max(monster):
            return True
    return False


MELEE = Scenario(
    name="melee_close_haste_slow",
    seed=MELEE_SEED,
    roster=(HILD, BROM, WREN_HASTE),
    play=play_melee,
    beats={
        "close_and_attack": closed_and_attacked,
        "named_target": named_target_struck,
        "default_target": default_target_struck,
        "haste_cast": has(code="magic.cast.cast", spell_id="haste"),
        "hasted_double_swing": hasted_double_swing,
        "slow_blow_last": slow_blow_last,
    },
)


# ---------------------------------------------------------------------- missiles

ASH = Member("Ash", "fighter", armour="leather", weapons=("short_bow",), carried=(("arrows", 6),))
COLE = Member("Cole", "fighter", armour="leather", weapons=("crossbow",), carried=(("crossbow_bolts", 10),))
DAG = Member("Dag", "thief", armour="leather", weapons=("dagger",))
TAM_FLASKS = Member("Tam", "cleric", armour="leather", weapons=("mace",), carried=(("oil_flask", 1), ("holy_water", 1)))
ASH_ID, COLE_ID, DAG_ID, TAM_ID = "character-0001", "character-0002", "character-0003", "character-0004"

MISSILES_SEED = 2
"""Seed 2: the skeletons walk in through the bow's long, medium, and short bands, Ash spends all six arrows, Cole's
crossbow sits out a round to reload, and Dag throws his dagger before the skeletons reach the line. Seeds 0 and 1
leave Dag no round in dagger range.
"""


def carried(run: Run, name: str, item_id: str) -> int:
    member = run.session.member(run.id(name))
    return sum(getattr(item, "quantity", 1) for item in member.inventory.items if item.template.id == item_id)


def play_missiles(run: Run) -> None:
    run.outfit(light=True)
    run.spawn("skeleton", 6, 140)
    ash, cole, dag, tam = run.id("Ash"), run.id("Cole"), run.id("Dag"), run.id("Tam")
    for _ in range(MAX_SCRIPTED_ROUNDS):
        if not run.in_battle():
            return
        target = run.target_group()
        distance = target.member_distance_feet
        reloading = run.session.view(Visibility.PLAYER).encounter.reloading
        declared = []
        if carried(run, "Ash", "arrows") and distance[ash] > 5:
            declared.append(declare(ash, "attack", target_group_id=target.id))
        if cole not in reloading and distance[cole] > 5:
            declared.append(declare(cole, "attack", target_group_id=target.id))
        if 5 < distance[dag] <= 30 and not attacks_thrown(run):
            declared.append(declare(dag, "attack", target_group_id=target.id, weapon_id="dagger"))
        if 5 < distance[tam] <= 50:
            for flask in ("oil_flask", "holy_water"):
                if carried(run, "Tam", flask):
                    declared.append(declare(tam, "use_item", item_id=flask, target_group_id=target.id))
                    break
        # Everyone else holds the line until the skeletons arrive, so the bow sees every range band.
        run.round(*declared, default="auto" if min(distance.values()) <= 5 else "hold")
    raise ScenarioFailed("the battle ran too long")


def attacks_thrown(run: Run) -> bool:
    """Whether Dag has thrown his dagger already, so he no longer wields it."""
    member = run.session.member(run.id("Dag"))
    return not any(item.template.id == "dagger" for item in member.inventory.wielded)


def shot_modifiers(golden: dict) -> set[int]:
    return {event["modifier"] for event in attacks(golden["event_log"], ASH_ID, missile=True)}


def arrows_left(golden: dict) -> int:
    ash = golden["final_party"][0]
    return sum(
        item.get("quantity", 1) for item in ash["inventory"]["items"] if item.get("template", {}).get("id") == "arrows"
    )


def reload_skips_a_round(golden: dict) -> bool:
    """Cole shot, then the next round he declared no shot, and the round after he shot again."""
    shot = [bool(attacks(round_, COLE_ID, missile=True)) for _, round_ in round_log(golden)]
    return any(shot[index] and not shot[index + 1] and shot[index + 2] for index in range(len(shot) - 2))


def thrown_flask(item_id: str) -> Beat:
    def check(golden: dict) -> bool:
        for command, round_ in round_log(golden):
            declared = [item for item in command["declarations"] if item["item_id"] == item_id]
            if declared and attacks(round_, TAM_ID, missile=True):
                return True
        return False

    return check


MISSILES = Scenario(
    name="missiles_ranges_reload_thrown_splash",
    seed=MISSILES_SEED,
    roster=(ASH, COLE, DAG, TAM_FLASKS),
    ruleset=Ruleset(weapon_reload=True),
    play=play_missiles,
    beats={
        "short_range": lambda golden: 1 in shot_modifiers(golden),
        "medium_range": lambda golden: 0 in shot_modifiers(golden),
        "long_range": lambda golden: -1 in shot_modifiers(golden),
        "arrows_spent": lambda golden: (
            len(attacks(golden["event_log"], ASH_ID, missile=True)) == 6 and arrows_left(golden) == 0
        ),
        "crossbow_reload": reload_skips_a_round,
        "thrown_dagger": lambda golden: bool(attacks(golden["event_log"], DAG_ID, missile=True, attack_name="Dagger")),
        "oil_flask": thrown_flask("oil_flask"),
        "holy_water": thrown_flask("holy_water"),
    },
)


# ---------------------------------------------------------------------- spells

WREN = Member("Wren", "magic_user", level=5, hp=30, spells=("magic_missile", "magic_missile"))
MIRA = Member("Mira", "magic_user", level=5, hp=30, spells=("charm_person", "charm_person"))
TAM_HEALER = Member("Tam", "cleric", level=3, armour="chainmail", weapons=("mace",), spells=("cure_light_wounds",))

CASTING_SEED = 7
"""Seed 7: a kobold's blow disrupts Wren's missile in one round, and in another her missile kills the kobold Mira tries
to charm, so the charm fizzles. Seeds 0 to 6 bring no disruption.
"""


def play_casting(run: Run) -> None:
    """Wren shoots a magic missile at a kobold and Mira tries to charm the same kobold, round after round.

    Wren stands beside Hild in the first row, so a kobold's blow before her turn disrupts her spell. Mira casts
    after her in the magic phase, so when Wren's missile kills the kobold, Mira's charm fizzles on the re-check,
    because a charm can't name a fallen creature. Tam touches Hild with *cure light wounds* in the first round.
    """
    run.outfit()
    run.spawn("kobold", 8, 5)
    hild, wren, mira, tam = (run.id(name) for name in ("Hild", "Wren", "Mira", "Tam"))
    group = run.group()
    first = True
    while run.in_battle():
        living = run.living(group)
        declared = []
        for caster, spell_id, mode in ((wren, "magic_missile", "missiles"), (mira, "charm_person", "charm")):
            member = run.session.member(caster)
            if living and any(copy.spell_id == spell_id for copy in member.memorized_spells):
                declared.append(declare(caster, "cast", spell_id=spell_id, spell_mode=mode, targets=(living[0],)))
        if first:
            declared.append(declare(tam, "cast", spell_id="cure_light_wounds", spell_mode="heal", targets=(hild,)))
            first = False
        run.round(*[item for item in declared if item.character_id in run.declarers()], default="auto")
        if len(run.session.command_log) > 200:
            raise ScenarioFailed("the battle ran too long")


CASTING = Scenario(
    name="spells_resolve_disrupt_fizzle_touch",
    seed=CASTING_SEED,
    roster=(HILD, WREN, MIRA, TAM_HEALER),
    play=play_casting,
    beats={
        "resolved": has(code="magic.cast.cast", spell_id="magic_missile"),
        "disrupted": has(code="magic.cast.disrupted"),
        "fizzled": has(code="magic.cast.fizzled", reason="magic.cast.unknown_target"),
        "touch_spell": has(code="magic.cast.cast", spell_id="cure_light_wounds"),
    },
)

OSRIC = Member("Osric", "fighter", armour="plate_mail", weapons=("sword",))
WREN_AREA = Member("Wren", "magic_user", level=5, hp=30, spells=("sleep", "magic_missile", "web", "web", "fire_ball"))
TAM_HOLD = Member(
    "Tam", "cleric", level=5, armour="chainmail", weapons=("mace",), spells=("cure_light_wounds", "hold_person_c")
)

AREA_SEED = 0
"""Seed 0: the fire ball catches Hild and Osric, the hold paralyses at least one hobgoblin, and the sleep takes at least
two goblins.
"""


def play_area(run: Run) -> None:
    """Three groups in a hall: goblins in melee, hobgoblins farther off, and goblins at the back.

    Wren drops a *fire ball* on the goblins Hild and Osric are fighting, which catches the two of them, and Tam
    holds up to four hobgoblins. In the next round Wren puts the far goblins to sleep with the Hit Dice budget.
    """
    run.outfit()
    run.spawn("goblin", 3, 5)
    run.spawn("hobgoblin", 4, 40)
    run.spawn("goblin", 6, 60)
    hild, osric, wren, tam = (run.id(name) for name in ("Hild", "Osric", "Wren", "Tam"))
    melee, holdable, sleepers = run.group(0), run.group(1), run.group(2)
    run.round(
        declare(hild, "attack", target_group_id=melee),
        declare(osric, "attack", target_group_id=melee),
        declare(wren, "cast", spell_id="fire_ball", spell_mode="damage", target_group_id=melee),
        declare(tam, "cast", spell_id="hold_person_c", spell_mode="group", targets=tuple(run.living(holdable))),
    )
    if not run.able("Wren"):
        raise ScenarioFailed("Wren can't cast the sleep")
    run.round(declare(wren, "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=sleepers), default="auto")
    run.fight_on()


def caught_in_the_fire_ball(golden: dict) -> bool:
    cast = events_of(golden["event_log"], code="magic.cast.cast", spell_id="fire_ball")
    return bool(cast) and any(is_member(target) for target in cast[0]["target_ids"])


AREA = Scenario(
    name="spells_area_sleep_hold",
    seed=AREA_SEED,
    roster=(HILD, OSRIC, WREN_AREA, TAM_HOLD),
    adventure=hall,
    play=play_area,
    beats={
        "fire_ball_friendly_fire": caught_in_the_fire_ball,
        "sleep_hd_budget": lambda golden: (
            len(events_of(golden["event_log"], code="effects.condition.gained", condition="asleep")) >= 2
        ),
        "hold_person_up_to_n": lambda golden: (
            len(events_of(golden["event_log"], code="effects.condition.gained", condition="paralysed")) >= 1
            and bool(events_of(golden["event_log"], code="magic.cast.cast", spell_id="hold_person_c"))
        ),
    },
)

FOCUS = load_spells().get("protection_from_evil_mu").model_copy(update={"id": "ward_of_focus", "name": "Ward of focus"})


def concentration_hall() -> Adventure:
    """The corridor, with a bundled spell that lasts while its caster concentrates on it."""
    spell = FOCUS.model_copy(update={"duration_spec": FOCUS.duration_spec.model_copy(update={"kind": "concentration"})})
    return corridor().model_copy(update={"spells": (spell,)})


WREN_FOCUS = Member("Wren", "magic_user", level=5, hp=30, spells=("ward_of_focus", "magic_missile"))

DEVICES_SEED = 0
"""Seed 0: the goblins don't reach Wren before the fourth round, so she keeps the ward through the cast and the hold,
and the scroll and the wand both go off.
"""


def play_devices(run: Run) -> None:
    """Wren keeps a concentration spell through a cast and a hold, drops it to read a scroll, then fires a wand."""
    run.outfit(light=True)
    scroll = run.grant("Wren", "spell_scroll_1", spell_ids=("magic_missile",))
    wand = run.grant("Wren", "wand_of_paralysation")
    run.spawn("goblin", 6, 50)
    wren = run.id("Wren")
    group = run.group()
    run.round(declare(wren, "cast", spell_id="ward_of_focus", spell_mode="ward"))
    run.round(declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles", targets=(run.living(group)[0],)))
    run.round(declare(wren, "hold"))
    run.round(declare(wren, "use_item", item_id=scroll, targets=(run.living(group)[0],)))
    run.round(declare(wren, "use_item", item_id=wand, target_group_id=group))
    run.fight_on()


def concentration_kept_then_dropped(golden: dict) -> bool:
    attached = events_of(golden["event_log"], code="effects.effect.attached", kind="ward_of_focus")
    released = [event for event in golden["event_log"] if event.get("event_type") == "effect_released"]
    if not attached or not released:
        return False
    rounds = round_log(golden)
    # Attached in the first round, still on through the second and third, released in the fourth.
    return attached[0] in rounds[0][1] and any(event in rounds[3][1] for event in released)


DEVICES = Scenario(
    name="spells_concentration_scroll_wand",
    seed=DEVICES_SEED,
    roster=(HILD, WREN_FOCUS),
    adventure=concentration_hall,
    play=play_devices,
    beats={
        "concentration_kept_then_dropped": concentration_kept_then_dropped,
        "scroll_read": code("items.scroll.read"),
        "wand_used": code("items.device.activated"),
    },
)


# ---------------------------------------------------------------------- turning

TAM_TURNER = Member("Tam", "cleric", level=1, armour="chainmail", weapons=("mace",))

TURNING_SEED = 3
"""Seed 3: the turning turns some of the sixteen skeletons and not the rest, so the turned ones split off and flee.
Seeds 0 and 2 fail the turning roll, and under seed 1 the battle runs past the round limit.
"""


def play_turning(run: Run) -> None:
    run.outfit()
    run.spawn("skeleton", 16, 30)
    run.round(declare(run.id("Tam"), "turn_undead"), default="auto")
    run.fight_on()


TURNING = Scenario(
    name="turning_splits_the_group",
    seed=TURNING_SEED,
    roster=(HILD, OSRIC, TAM_TURNER),
    play=play_turning,
    beats={
        "turned": code("magic.turning.turned"),
        "split_and_fled": lambda golden: any(
            event.get("source_group_id") for event in events_of(golden["event_log"], code="battle.side.fled")
        ),
    },
)


# ---------------------------------------------------------------------- stealth

BRAKK = Member("Brakk", "fighter", armour="plate_mail", weapons=("sword",))
NIM = Member("Nim", "thief", level=7, armour="leather", weapons=("dagger",))
NIM_ID = "character-0003"

HIDING_SEED = 4
"""Seed 4: Nim's hide in shadows roll passes and his move silently roll fails, so the back-stab from hiding is a back-
stab under one setting of `back_stab_needs_both_skills` and not under the other. Seeds 0 to 3 roll a skill the other
way, or the berserkers attack Nim or nobody in the rounds that would show them passing him over.
"""


def play_hiding(run: Run) -> None:
    """Nim hides in the second row, Brakk falls back alone so Nim stands in the berserkers' reach, and Nim back-stabs.

    The berserkers pass over the hidden Nim while Hild is in reach.
    """
    run.outfit()
    run.spawn("berserker", 6, 5)
    hild, brakk, nim = run.id("Hild"), run.id("Brakk"), run.id("Nim")
    group = run.group()
    run.round(declare(nim, "hide"), default="auto")
    run.round(
        declare(nim, "hold"),
        declare(brakk, "move", move="fighting_withdrawal"),
        declare(hild, "attack", target_group_id=group),
    )
    run.round(declare(nim, "attack", target_group_id=group, back_stab=True), default="auto")
    run.fight_on()


def hide_rolls(golden: dict) -> tuple[bool | None, bool | None]:
    log = golden["event_log"]
    hide = events_of(log, event_type="detection_rolled", kind="hide_in_shadows", character_id=NIM_ID)
    move = events_of(log, event_type="detection_rolled", kind="move_silently", character_id=NIM_ID)
    return (hide[0]["passed"] if hide else None, move[0]["passed"] if move else None)


def passed_over(golden: dict) -> bool:
    """A round after Brakk fell back, with Nim in the berserkers' reach, where the berserkers attacked only Hild."""
    for _, round_ in round_log(golden)[1:3]:
        monsters = [event for event in attacks(round_) if not is_member(event["attacker_id"])]
        if monsters and all(event["defender_id"] == HILD_ID for event in monsters):
            return True
    return False


def back_stab_from_hiding(expected: bool) -> Beat:
    def check(golden: dict) -> bool:
        stab = [
            event
            for command, round_ in round_log(golden)
            for item in command["declarations"]
            if item["back_stab"] and item["character_id"] == NIM_ID
            for event in attacks(round_, NIM_ID)
        ]
        return bool(stab) and stab[0]["back_stab"] is expected

    return check


HIDING_BOTH = Scenario(
    name="hide_back_stab_needs_both_skills",
    seed=HIDING_SEED,
    roster=(HILD, BRAKK, NIM, TAM_TURNER),
    play=play_hiding,
    beats={
        "hide_passed_move_failed": lambda golden: hide_rolls(golden) == (True, False),
        "passed_over": passed_over,
        "lone_fighting_withdrawal": has(code="battle.member.moved", move="fighting_withdrawal"),
        "no_back_stab_with_one_skill": back_stab_from_hiding(False),
    },
)

HIDING_EITHER = Scenario(
    name="hide_back_stab_either_skill",
    seed=HIDING_SEED,
    roster=HIDING_BOTH.roster,
    ruleset=Ruleset(back_stab_needs_both_skills=False),
    play=play_hiding,
    beats={
        "hide_passed_move_failed": lambda golden: hide_rolls(golden) == (True, False),
        "back_stab_with_one_skill": back_stab_from_hiding(True),
    },
)

NIM_FRONT = Member("Nim", "thief", level=3, armour="leather", weapons=("dagger",))

FREE_ROUND_SEED = 2
"""Seed 2: the goblins are surprised and the party isn't, so the party gets the free round. Seeds 0 and 1 don't surprise
the goblins.
"""


def play_free_round(run: Run) -> None:
    """The party surprises the goblins, and Nim, in the front rank, back-stabs in the free round."""
    run.outfit()
    run.spawn("goblin", 3, 5, aware=False)
    if not run.encounter().party_free_round:
        raise ScenarioFailed("the party didn't surprise the goblins")
    run.round(declare(run.id("Nim"), "attack", target_group_id=run.group(), back_stab=True), default="auto")
    run.fight_on()


FREE_ROUND = Scenario(
    name="back_stab_in_the_free_round",
    seed=FREE_ROUND_SEED,
    roster=(NIM_FRONT, HILD),
    play=play_free_round,
    beats={
        "monsters_surprised": has(code="encounter.surprise.rolled", side="monsters", surprised=True),
        "back_stab": lambda golden: bool(attacks(golden["event_log"], "character-0001", back_stab=True)),
    },
)


# ---------------------------------------------------------------------- movement

HILD_SHIELD = Member("Hild", "fighter", armour="chainmail", weapons=("sword", "shield"))

LONE_RETREAT_SEED = 1
"""Seed 1: the berserkers win initiative in the first round and strike the retreating Hild. Under seed 0 the party acts
first and Hild is out of reach.
"""


def play_lone_retreat(run: Run) -> None:
    """Hild turns and runs alone while the others fight, and the berserkers strike her with +2 and no shield."""
    run.outfit()
    run.spawn("berserker", 4, 5)
    hild = run.id("Hild")
    run.round(declare(hild, "move", move="retreat"), default="auto")
    run.fight_on()


def retreat_attacked(golden: dict) -> bool:
    command, round_ = round_log(golden)[0]
    on_hild = [event for event in attacks(round_) if event["defender_id"] == HILD_ID]
    return bool(on_hild) and all(event["modifier"] >= 2 for event in on_hild)


LONE_RETREAT = Scenario(
    name="lone_retreat",
    seed=LONE_RETREAT_SEED,
    roster=(HILD_SHIELD, OSRIC, BRAKK),
    play=play_lone_retreat,
    beats={
        "lone_retreat": has(code="battle.member.moved", move="retreat", character_id=HILD_ID),
        "attacked_with_bonus": retreat_attacked,
    },
)

RUNNERS = (
    Member("Hild", "fighter", armour="leather", weapons=("sword",)),
    Member("Osric", "fighter", armour="leather", weapons=("sword",)),
)

PURSUIT_SEED = 0
"""Seed 0: the orcs, as fast as the party, pursue it and catch it in the first round of the chase, and the battle starts
again.
"""


def play_party_retreat(template_id: str, count: int) -> Callable[[Run], None]:
    def play(run: Run) -> None:
        run.outfit()
        run.spawn(template_id, count, 60)
        run.round(*(declare(member_id, "move", move="retreat") for member_id in run.declarers()))
        while run.session.mode.value == "encounter":
            run.x(Wait())
        # Monsters that catch the party bring the battle back, and it's fought out.
        run.fight_on()

    return play


PURSUIT = Scenario(
    name="party_retreat_pursued",
    seed=PURSUIT_SEED,
    roster=RUNNERS,
    play=play_party_retreat("orc", 3),
    beats={"fled": code("battle.ended.fled"), "pursuit": code("encounter.pursuit.round")},
)

EVASION_SEED = 0
"""Seed 0: the zombies are slower than the party, so the retreat is an evasion at once, whatever the dice."""

EVASION = Scenario(
    name="party_retreat_evades",
    seed=EVASION_SEED,
    roster=RUNNERS,
    play=play_party_retreat("zombie", 3),
    beats={"fled": code("battle.ended.fled"), "evaded": code("encounter.evasion.succeeded")},
)


# ---------------------------------------------------------------------- monsters

TAM_FIGHTING = Member("Tam", "cleric", level=3, armour="plate_mail", weapons=("mace",))
LINE = (HILD, OSRIC, BRAKK, TAM_FIGHTING)
"""Four members in plate, two by two in the corridor."""
FRONT_ROW = ("character-0001", "character-0002")


def end_after(run: Run, rounds: int) -> None:
    """Fight `rounds` more rounds, then close the encounter by the referee's word if the battle still runs."""
    for _ in range(rounds):
        if not run.in_battle():
            return
        run.round(default="auto")
    if run.in_battle():
        run.x(EndEncounter(outcome="departed"))


CLOSING_SEED = 0
"""Seed 0: the hobgoblins close to 5' while the party holds, and they strike only the first row."""


def play_closing(run: Run) -> None:
    """The party holds while six hobgoblins close from 60' and strike, and only the front ranks meet."""
    run.outfit()
    run.spawn("hobgoblin", 6, 60)
    run.round()
    run.round()
    run.fight_on()


def front_ranks_only(golden: dict) -> bool:
    """Every monster blow lands on the first row, and no round has more than two hobgoblins striking."""
    monster = [event for event in attacks(golden["event_log"]) if not is_member(event["attacker_id"])]
    if not monster:
        return False
    for _, round_ in round_log(golden):
        strikers = {event["attacker_id"] for event in attacks(round_) if not is_member(event["attacker_id"])}
        if len(strikers) > 2:
            return False
    return all(event["defender_id"] in FRONT_ROW for event in monster)


CLOSING = Scenario(
    name="monsters_close_and_strike_the_front_rank",
    seed=CLOSING_SEED,
    roster=LINE,
    play=play_closing,
    beats={
        "group_closed": has(code="battle.group.moved", distance_feet=5),
        "front_ranks_only": front_ranks_only,
    },
)

BOULDER_SEED = 0
"""Seed 0: the stone giant throws a boulder rather than closing."""


def play_boulder(run: Run) -> None:
    """A stone giant 120' off throws boulders at the first row while the party holds, then the referee ends it."""
    run.outfit()
    run.spawn("stone_giant", 1, 120)
    for _ in range(3):
        if run.in_battle():
            run.round()
    end_after(run, 0)


BOULDER = Scenario(
    name="monster_shoots_a_boulder",
    seed=BOULDER_SEED,
    roster=LINE,
    play=play_boulder,
    beats={
        "boulder": lambda golden: any(
            event["missile"] and not is_member(event["attacker_id"]) for event in attacks(golden["event_log"])
        ),
    },
)

BREATH_SEED = 0
"""Seed 0: the dragon breathes in the first round and catches all four members."""

TOUGH_LINE = tuple(member.__class__(**{**member.__dict__, "hp": 120}) for member in LINE)


def play_breath(template_id: str, rounds: int) -> Callable[[Run], None]:
    def play(run: Run) -> None:
        run.outfit()
        run.spawn(template_id, 1, 30)
        for _ in range(rounds):
            if run.in_battle():
                run.round(default="auto")
        end_after(run, 0)

    return play


def breathed_on(golden: dict) -> set[str]:
    """The members who saved against a breath weapon."""
    return {
        event["target_id"]
        for event in golden["event_log"]
        if event.get("event_type") == "saving_throw_rolled" and event.get("category") == "breath"
    }


DRAGON = Scenario(
    name="dragon_area_breath",
    seed=BREATH_SEED,
    roster=TOUGH_LINE,
    adventure=hall,
    play=play_breath("red_dragon", 2),
    beats={"area_breath": lambda golden: len(breathed_on(golden)) >= 2},
)

HELLHOUND_SEED = 0
"""Seed 0: the hellhound's 2-in-6 breath comes up once in four rounds, at one member."""

HELLHOUND = Scenario(
    name="hellhound_single_breath",
    seed=HELLHOUND_SEED,
    roster=TOUGH_LINE,
    play=play_breath("hellhound_3", 4),
    beats={"single_breath": lambda golden: len(breathed_on(golden)) == 1},
)

GAZERS = (
    Member("Hild", "fighter", armour="plate_mail", weapons=("sword",)),
    Member("Osric", "fighter", armour="plate_mail", weapons=("sword",), carried=(("mirror", 1),)),
    Member("Brakk", "fighter", armour="plate_mail", weapons=("sword",)),
    TAM_FIGHTING,
)

GAZE_SEED = 0
"""Seed 0: Brakk meets the gaze in the first round, and the basilisk bites Hild, who averts her eyes, with its +2."""


def play_gaze(run: Run) -> None:
    """A basilisk in a hall: Hild averts her eyes, Osric fights by his mirror, and Brakk meets the gaze."""
    run.outfit()
    run.spawn("basilisk", 1, 5)
    hild, osric, brakk = run.id("Hild"), run.id("Osric"), run.id("Brakk")
    for _ in range(3):
        if not run.in_battle():
            break
        group = run.group()
        declared = []
        if run.able("Hild"):
            declared.append(declare(hild, "attack", target_group_id=group, gaze_defense="avert_eyes"))
        if run.able("Osric"):
            declared.append(declare(osric, "attack", target_group_id=group, gaze_defense="mirror"))
        if run.able("Brakk"):
            declared.append(declare(brakk, "attack", target_group_id=group))
        run.round(*declared)
    end_after(run, 0)


def gaze_saves(golden: dict) -> set[str]:
    """The members who saved against the gaze in the first round: the saves before any monster's attack roll."""
    _, round_ = round_log(golden)[0]
    first_attack = next(
        index for index, event in enumerate(round_) if event in attacks(round_) and not is_member(event["attacker_id"])
    )
    return {event["target_id"] for event in round_[:first_attack] if event.get("event_type") == "saving_throw_rolled"}


def gazer_bonus_on_the_averter(golden: dict) -> bool:
    on_hild = [event for event in attacks(golden["event_log"]) if event["defender_id"] == "character-0001"]
    return any(event["modifier"] == 2 for event in on_hild)


GAZE = Scenario(
    name="petrifying_gaze_guards",
    seed=GAZE_SEED,
    roster=GAZERS,
    adventure=hall,
    play=play_gaze,
    beats={
        "averted_eyes_minus_four": lambda golden: (
            {event["modifier"] for event in attacks(golden["event_log"], "character-0001")} == {-4}
        ),
        "mirror_minus_one": lambda golden: (
            {event["modifier"] for event in attacks(golden["event_log"], "character-0002")} == {-1}
        ),
        "gaze_passes_the_guarded": lambda golden: (
            "character-0003" in gaze_saves(golden) and not gaze_saves(golden) & {"character-0001", "character-0002"}
        ),
        "gazer_bonus_on_the_averter": gazer_bonus_on_the_averter,
    },
)

CURSE_SEED = 0
"""Seed 0: the six sprites curse a member in the first round."""


def play_curse(run: Run) -> None:
    run.outfit()
    run.spawn("sprite", 6, 20)
    run.round()
    run.round()
    run.fight_on()


CURSE = Scenario(
    name="sprites_curse",
    seed=CURSE_SEED,
    roster=LINE,
    play=play_curse,
    beats={"curse": lambda golden: any(event.get("event_type") == "joint_spell" for event in golden["event_log"])},
)

HIT_EFFECTS_SEED = 0
"""Seed 0: each monster's hit lands its effect within four rounds: a ghoul's paralysis, a pit viper's poison, a wight's
energy drain, and a mummy's rot.
"""


def play_hit_effects(template_id: str, count: int) -> Callable[[Run], None]:
    def play(run: Run) -> None:
        run.outfit()
        run.spawn(template_id, count, 5)
        end_after(run, 4)

    return play


def hit_effect_scenario(name: str, template_id: str, count: int, beat: Beat) -> Scenario:
    return Scenario(
        name=name,
        seed=HIT_EFFECTS_SEED,
        roster=TOUGH_LINE,
        play=play_hit_effects(template_id, count),
        beats={name: beat},
    )


GHOUL = hit_effect_scenario("ghoul_paralysis", "ghoul", 3, has(code="effects.condition.gained", condition="paralysed"))
VIPER_POISON = hit_effect_scenario(
    "pit_viper_poison", "pit_viper", 3, has(event_type="saving_throw_rolled", category="death")
)
WIGHT = hit_effect_scenario("wight_energy_drain", "wight", 2, code("combat.drain.drained"))
MUMMY = hit_effect_scenario("mummy_rot", "mummy", 1, has(code="effects.effect.attached", kind="mummy_rot"))

TROLL_SEED = 3
"""Seed 3: a flask of burning oil hits a troll, and the trolls then check morale against a score below their usual 10.
Seeds 0 to 2 make no such check.
"""

FIRE_LINE = (
    HILD,
    OSRIC,
    Member("Brakk", "fighter", armour="plate_mail", weapons=("sword",), carried=(("oil_flask", 4),)),
    Member("Tam", "cleric", level=3, armour="plate_mail", weapons=("mace",), carried=(("oil_flask", 4),)),
)


def play_troll(run: Run) -> None:
    """Brakk and Tam throw burning oil over the front row at a troll while the fighters hold it."""
    run.outfit()
    run.spawn("troll", 2, 5)
    brakk, tam = run.id("Brakk"), run.id("Tam")
    for _ in range(4):
        if not run.in_battle():
            break
        group = run.target_group()
        if group is None:
            break
        throws = [
            declare(member_id, "use_item", item_id="oil_flask", target_group_id=group.id)
            for member_id in (brakk, tam)
            if member_id in run.declarers()
        ]
        run.round(*throws, default="auto")
    end_after(run, 0)


def morale_against_fire(golden: dict) -> bool:
    """A morale check of the trolls after the fire, against a score below their usual 10."""
    checks = [event for event in golden["event_log"] if event.get("event_type") == "morale_checked"]
    return any(event["score"] < 10 for event in checks)


TROLL = Scenario(
    name="troll_under_fire",
    seed=TROLL_SEED,
    roster=FIRE_LINE,
    play=play_troll,
    beats={
        "fire_damage": lambda golden: any(
            event.get("non_regenerable") for event in events_of(golden["event_log"], code="combat.damage.dealt")
        ),
        "morale_against_fire": morale_against_fire,
    },
)

MORALE_SEED = 5
"""Seed 5: the goblins fail their morale check at the first death, run, and get away, and the sleepers stay behind.
Seeds 0 to 4 hold that check.
"""

WREN_SLEEP = Member("Wren", "magic_user", level=5, hp=30, spells=("sleep",))


def play_morale(run: Run) -> None:
    """Wren sleeps some of the goblins, the fighters kill the rest, and the band breaks and leaves its sleepers."""
    run.outfit()
    run.spawn("goblin", 8, 30)
    group = run.group()
    run.round(declare(run.id("Wren"), "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group))
    run.fight_on()


MORALE = Scenario(
    name="morale_breaks_and_leaves_the_helpless",
    seed=MORALE_SEED,
    roster=(HILD, OSRIC, WREN_SLEEP),
    play=play_morale,
    beats={
        "broke_on_first_death": lambda golden: morale_checks(golden)[:1] == [False],
        "fled": code("battle.side.fled"),
        "escaped": code("battle.side.escaped"),
        "left_behind": code("battle.group.left_behind"),
    },
)

HALF_SEED = 2
"""Seed 2: the hobgoblins hold their morale at the first death and fail it when half of them are down. Seeds 0 and 1
fail the first check or never make the second.
"""


def play_half(run: Run) -> None:
    run.outfit()
    run.spawn("hobgoblin", 4, 5)
    run.fight_on()


def morale_checks(golden: dict) -> list[bool | None]:
    """Whether each morale check the monsters made held, in order."""
    return [event["held"] for event in golden["event_log"] if event.get("event_type") == "morale_checked"]


HALF = Scenario(
    name="morale_on_half_casualties",
    seed=HALF_SEED,
    roster=LINE,
    play=play_half,
    beats={"held_on_first_death_broke_on_half": lambda golden: morale_checks(golden)[:2] == [True, False]},
)


def craven_corridor() -> Adventure:
    """The corridor, with a bundled goblin whose morale score is 2."""
    craven = (
        load_monsters().get("goblin").model_copy(update={"id": "craven_goblin", "name": "Craven goblin", "morale": 2})
    )
    return corridor().model_copy(update={"monsters": (craven,)})


CRAVEN_SEED = 0
"""Seed 0: the craven goblins run as the battle opens, whatever the dice, and the ordinary goblins fight."""


def play_craven(run: Run) -> None:
    run.outfit()
    run.spawn("craven_goblin", 3, 40, engage=False)
    run.spawn("goblin", 3, 30)
    run.fight_on()


def escaped_before_the_first_round(golden: dict) -> bool:
    for event in golden["event_log"]:
        if event.get("code") == "battle.round.started":
            return False
        if event.get("code") == "battle.side.escaped":
            return True
    return False


CRAVEN = Scenario(
    name="morale_two_flees_at_the_start",
    seed=CRAVEN_SEED,
    roster=LINE,
    adventure=craven_corridor,
    play=play_craven,
    beats={"escaped_before_the_first_round": escaped_before_the_first_round},
)

ORDER_SEED = 0
"""Seed 0: the pit vipers and the zombies both stand in the first round, so the initiative event fixes both places."""


def play_fixed_order(run: Run) -> None:
    run.outfit()
    run.spawn("pit_viper", 2, 5)
    run.spawn("zombie", 2, 5)
    end_after(run, 3)


def fixed_places(golden: dict) -> bool:
    for _, round_ in round_log(golden):
        initiative = next((event for event in round_ if event.get("code") == "combat.initiative.rolled"), None)
        if initiative and len(initiative.get("fixed") or ()) == 2:
            return True
    return False


FIXED_ORDER = Scenario(
    name="pit_viper_first_zombie_last",
    seed=ORDER_SEED,
    roster=TOUGH_LINE,
    play=play_fixed_order,
    beats={"fixed_places": fixed_places},
)


# ---------------------------------------------------------------------- npc adventurers

NPC_SEED = 11
"""Seed 11: in the basic NPC party, a caster casts a damage spell, an archer shoots, and an NPC wakes a sleeper. Seeds 0
to 10 miss at least one of the three.
"""

WREN_NPC = Member("Wren", "magic_user", level=5, hp=30, spells=("sleep", "magic_missile"))


def play_npc(kind: str, *, sleep: bool, hold: int) -> Callable[[Run], None]:
    """An NPC party 60' off that won't break. With `sleep`, Wren puts some of them to sleep in the first round.

    The party holds the line for `hold` rounds, so the NPCs shoot and cast at it, then fights.
    """

    def play(run: Run) -> None:
        run.outfit(light=True)
        run.x(SpawnNpcParty(party_kind=kind, count_fixed=6, distance_feet=60))
        run.x(SetGroupMorale(group_id=run.group(), score=12))
        if run.session.mode is SessionMode.ENCOUNTER:
            run.x(EngageBattle())
        group = run.group()
        if sleep:
            run.round(declare(run.id("Wren"), "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group))
        for _ in range(hold):
            if run.in_battle():
                run.round()
        end_after(run, 8)

    return play


def npc_did(kind: str) -> Beat:
    """A beat: an NPC adventurer cast a spell, shot, drank a potion, or woke a sleeper."""

    def check(golden: dict) -> bool:
        log = golden["event_log"]
        if kind == "cast":
            return any(
                event.get("caster_id", "").startswith("npc-") for event in events_of(log, code="magic.cast.cast")
            )
        if kind == "shot":
            return any(event["missile"] and event["attacker_id"].startswith("npc-") for event in attacks(log))
        if kind == "potion":
            return any(
                (event.get("character_id") or "").startswith("npc-")
                for event in events_of(log, code="items.potion.drunk")
            )
        return any(event["waker_id"].startswith("npc-") for event in events_of(log, code="magic.sleep.woken"))

    return check


NPC_BASIC = Scenario(
    name="npc_party_casts_shoots_and_wakes",
    seed=NPC_SEED,
    roster=(*LINE, WREN_NPC),
    play=play_npc("basic", sleep=True, hold=3),
    beats={kind: npc_did(kind) for kind in ("cast", "shot", "wake")},
)

NPC_POTION_SEED = 452
"""Seed 452: an expert NPC falls below half its hit points while carrying a potion of healing, with no NPC cleric to
heal it first. Seeds 0 to 451 miss this.
"""

NPC_EXPERT = Scenario(
    name="npc_party_drinks_a_potion",
    seed=NPC_POTION_SEED,
    roster=TOUGH_LINE,
    play=play_npc("expert", sleep=False, hold=0),
    beats={"potion": npc_did("potion")},
)


# ---------------------------------------------------------------------- protection

WREN_WARDS = Member("Wren", "magic_user", level=5, hp=30, spells=("magic_missile", "mirror_image", "invisibility"))
TAM_WARD = Member("Tam", "cleric", level=3, armour="plate_mail", weapons=("mace",), spells=("protection_from_evil_c",))
WARD_LINE = (TAM_WARD, WREN_WARDS, HILD, OSRIC)

WARDS_SEED = 0
"""Seed 0: the golems strike Wren's image, and they strike Tam only after his own blow."""


def play_wards(run: Run) -> None:
    """Wood golems against wards, in a hall where all four members stand in the first row.

    Round 1: Tam wards himself against evil, which bars the golems' blows, and Wren casts *mirror image*. Round 2:
    Wren makes Hild invisible. Round 3: Hild attacks, which ends her invisibility, and Tam strikes a golem, which
    breaks his ward. The golems take no harm from plain weapons, so the referee ends the fight after a few rounds.
    """
    run.outfit()
    run.spawn("wood_golem", 3, 5)
    tam, wren, hild = run.id("Tam"), run.id("Wren"), run.id("Hild")
    group = run.group()
    run.round(
        declare(tam, "cast", spell_id="protection_from_evil_c", spell_mode="ward"),
        declare(wren, "cast", spell_id="mirror_image", spell_mode="images"),
    )
    run.round(declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(hild,)))
    run.round(declare(hild, "attack", target_group_id=group), declare(tam, "attack", target_group_id=group))
    end_after(run, 2)


TAM_WARD_ID, WARD_HILD_ID = "character-0001", "character-0003"


def ward_bars_then_breaks(golden: dict) -> bool:
    """No golem strikes Tam before his own blow lands on one, and a golem strikes him after it."""
    log = golden["event_log"]
    blow = next((index for index, event in enumerate(log) if event in attacks(log, TAM_WARD_ID)), None)
    if blow is None:
        return False
    on_tam = [index for index, event in enumerate(log) if event in attacks(log) and event["defender_id"] == TAM_WARD_ID]
    return bool(on_tam) and min(on_tam) > blow


WARDS = Scenario(
    name="wards_mirror_image_and_invisibility",
    seed=WARDS_SEED,
    roster=WARD_LINE,
    adventure=hall,
    play=play_wards,
    beats={
        "image_absorbed": code("effects.mirror_image.destroyed"),
        "ward_cast": has(code="magic.cast.cast", spell_id="protection_from_evil_c"),
        "ward_bars_then_breaks": ward_bars_then_breaks,
        "invisibility_ends_on_attack": has(
            code="effects.condition.removed", condition="invisible", target_id=WARD_HILD_ID
        ),
    },
)

SCROLL_WARD_SEED = 0
"""Seed 0: the skeletons stay out of melee while the circle holds, and Tam's blow breaks it."""


def play_scroll_ward(run: Run) -> None:
    """Tam reads a scroll of protection from undead, which keeps the skeletons out of melee until a blow breaks it."""
    run.outfit(light=True)
    scroll = run.grant("Tam", "scroll_of_protection_from_undead")
    run.spawn("skeleton", 4, 5)
    run.round(declare(run.id("Tam"), "use_item", item_id=scroll))
    run.round()
    run.fight_on()


SCROLL_WARD = Scenario(
    name="scroll_of_protection",
    seed=SCROLL_WARD_SEED,
    roster=WARD_LINE,
    play=play_scroll_ward,
    beats={
        "scroll_read": code("items.scroll.read"),
        "barred_round": lambda golden: (
            not [event for event in attacks(round_log(golden)[1][1]) if not is_member(event["attacker_id"])]
        ),
        "ward_broken": has(event_type="effect_released", kind="protection_ward"),
    },
)


# ---------------------------------------------------------------------- confusion

WREN_CONFUSION = Member("Wren", "magic_user", level=7, hp=30, spells=("confusion",))

CONFUSION_SEED = 0
"""Seed 0: the confusion takes Hild and at least one gnoll."""


def play_confusion(run: Run) -> None:
    """Wren's *confusion* names three gnolls and Hild, and both sides act by the behaviour table."""
    run.outfit()
    run.spawn("gnoll", 4, 5)
    group = run.group()
    targets = (*run.living(group)[:3], run.id("Hild"))
    run.round(
        declare(run.id("Wren"), "cast", spell_id="confusion", spell_mode="confuse", targets=targets), default="auto"
    )
    end_after(run, 4)


CONFUSION = Scenario(
    name="confusion_on_both_sides",
    seed=CONFUSION_SEED,
    roster=(HILD, WREN_CONFUSION, OSRIC),
    play=play_confusion,
    beats={
        "member_confused": has(code="effects.condition.gained", condition="confused", target_id=HILD_ID),
        "monster_confused": lambda golden: any(
            not is_member(event["target_id"])
            for event in events_of(golden["event_log"], code="effects.condition.gained", condition="confused")
        ),
    },
)


# ---------------------------------------------------------------------- surprise and initiative

SURPRISE_SEED = 2
"""Seed 2: the gnolls surprise the party, so they take the free round as the battle opens. Seeds 0 and 1 don't surprise
the party.
"""


def play_ambush(run: Run) -> None:
    """The gnolls surprise the party and take a free round before it can act."""
    run.outfit()
    run.spawn("gnoll", 3, 5, party_aware=False, stance=ReactionResult.ATTACKS)
    run.fight_on()


def monsters_free_round(golden: dict) -> bool:
    """The monsters attacked as the battle opened, before the first round the party declared."""
    log = golden["event_log"]
    opened = next(index for index, event in enumerate(log) if event.get("code") == "battle.started")
    first = next(index for index, event in enumerate(log) if event.get("code") == "battle.round.started")
    free = attacks(log[opened:first])
    return bool(free) and not any(is_member(event["attacker_id"]) for event in free)


SURPRISE = Scenario(
    name="monsters_free_round",
    seed=SURPRISE_SEED,
    roster=LINE,
    play=play_ambush,
    beats={
        "party_surprised": has(code="encounter.surprise.rolled", side="party", surprised=True),
        "monsters_alone_in_round_one": monsters_free_round,
    },
)

INDIVIDUAL_SEED = 0
"""Seed 0: the party wins the fight under individual initiative."""

INDIVIDUAL = Scenario(
    name="individual_initiative",
    seed=INDIVIDUAL_SEED,
    roster=LINE,
    ruleset=Ruleset(individual_initiative=True),
    play=play_half,
    beats={"individual": has(code="combat.initiative.rolled", mode="individual"), "won": code("battle.ended.victory")},
)

SHREW_SEED = 0
"""Seed 0: the shrews take their fixed first attack."""


def play_shrews(run: Run) -> None:
    run.outfit()
    run.spawn("shrew_giant", 3, 5)
    run.fight_on()


SHREWS = Scenario(
    name="giant_shrew_initiative",
    seed=SHREW_SEED,
    roster=LINE,
    play=play_shrews,
    beats={
        "fixed_first_attack": lambda golden: any(
            initiative.get("fixed") for initiative in events_of(golden["event_log"], code="combat.initiative.rolled")
        )
    },
)


# ---------------------------------------------------------------------- reinforcements and defeat

DEFEAT_SEED = 0
"""Seed 0: the gnolls join in the second round, and the ogres kill the whole party."""

WEAKLINGS = (
    Member("Hild", "fighter", level=1, hp=6, armour="leather", weapons=("sword",)),
    Member("Osric", "fighter", level=1, hp=6, armour="leather", weapons=("sword",)),
    Member("Wren", "magic_user", level=1, hp=3),
)


def play_defeat(run: Run) -> None:
    """Ogres close on a weak party, a second band joins in the second round, and the party falls."""
    run.outfit()
    run.spawn("ogre", 2, 20)
    run.round(default="auto")
    if not run.in_battle():
        raise ScenarioFailed("the battle ended before the reinforcements came")
    run.x(SpawnMonsters(template_id="gnoll", count_fixed=3, distance_feet=30))
    run.fight_on()


DEFEAT = Scenario(
    name="reinforcements_and_defeat",
    seed=DEFEAT_SEED,
    roster=WEAKLINGS,
    play=play_defeat,
    beats={"joined": code("encounter.group.joined"), "defeat": code("battle.ended.defeat")},
)


# ---------------------------------------------------------------------- reach, touch, and the party line


def refused(code_: str) -> Beat:
    """A beat: the script recorded a refusal with the rejection code `code_`."""
    return lambda golden: any(
        rejection["code"] == code_ for refusal in golden["refusals"] for rejection in refusal["rejections"]
    )


GIVERS = (
    HILD,
    OSRIC,
    Member("Tam", "cleric", level=3, armour="chainmail", weapons=("mace",), carried=(("oil_flask", 2),)),
)

HAND_OVER_SEED = 0
"""Seed 0: the hand-over between Tam and Osric, who stand together, goes through, whatever the dice."""


def play_hand_over(run: Run) -> None:
    """Tam hands Osric a flask while Hild closes 25' on the goblins, then tries to hand Hild one and is refused."""
    run.outfit()
    run.spawn("goblin", 4, 30)
    hild, osric, tam = run.id("Hild"), run.id("Osric"), run.id("Tam")
    group = run.group()
    run.round(
        declare(tam, "give_item", item_id="oil_flask", targets=(osric,)),
        declare(hild, "move", move="close", target_group_id=group),
    )
    planned = [
        declare(tam, "give_item", item_id="oil_flask", targets=(hild,)),
        *(declare(member_id) for member_id in run.declarers() if member_id != tam),
    ]
    run.refuse(ResolveBattleRound(declarations=tuple(planned)))
    run.fight_on()


HAND_OVER = Scenario(
    name="hand_over_within_and_out_of_reach",
    seed=HAND_OVER_SEED,
    roster=GIVERS,
    play=play_hand_over,
    beats={
        "handed_over": lambda golden: any(
            item["template"]["id"] == "oil_flask" for item in golden["final_party"][1]["inventory"]["items"]
        ),
        "out_of_reach": refused("battle.declaration.member_out_of_reach"),
    },
)

SLEEPERS = (
    Member("Hild", "fighter", level=1, hp=8, armour="plate_mail", weapons=("sword",)),
    Member("Osric", "fighter", level=1, hp=8, armour="plate_mail", weapons=("sword",)),
    Member("Wren", "magic_user", level=3, hp=12, spells=("sleep",)),
    Member("Tam", "cleric", level=3, armour="chainmail", weapons=("mace",)),
)

WAKE_SEED = 0
"""Seed 0: Wren's *sleep* takes both fighters before the battle, and Tam and Wren shake them awake in it."""


def play_wake(run: Run) -> None:
    """Wren puts Hild and Osric to sleep in the corridor, the goblins come, and Tam and Wren wake them."""
    run.outfit()
    hild, osric, wren, tam = (run.id(name) for name in ("Hild", "Osric", "Wren", "Tam"))
    run.x(CastSpell(character_id=wren, spell_id="sleep", mode="hd_budget", targets=(hild, osric)))
    run.spawn("goblin", 3, 40)
    run.round(declare(tam, "wake", targets=(hild,)), declare(wren, "wake", targets=(osric,)))
    run.fight_on()


WAKE = Scenario(
    name="members_wake_sleepers",
    seed=WAKE_SEED,
    roster=SLEEPERS,
    play=play_wake,
    beats={
        "both_asleep": lambda golden: (
            len(
                [
                    event
                    for event in events_of(golden["event_log"], code="effects.condition.gained", condition="asleep")
                    if is_member(event["target_id"])
                ]
            )
            == 2
        ),
        "woken": lambda golden: (
            sorted(event["sleeper_id"] for event in events_of(golden["event_log"], code="magic.sleep.woken"))
            == [HILD_ID, BROM_ID]
        ),
    },
)

TOUCHERS = (
    Member("Tam", "cleric", level=3, armour="plate_mail", weapons=("mace",), spells=("cure_light_wounds",)),
    HILD,
    Member("Cleo", "cleric", level=3, armour="plate_mail", weapons=("mace",), spells=("cure_light_wounds",)),
)

TOUCH_SEED = 0
"""Seed 0: Cleo's refusal takes no draw, and Tam's touch from the first row takes its melee attack roll, which
misses.
"""


def play_touch(run: Run) -> None:
    """Cleo, in the second row, is refused a *cause light wounds* on a goblin, and Tam, in the first row, casts it."""
    run.outfit()
    run.spawn("goblin", 4, 5)
    tam, cleo = run.id("Tam"), run.id("Cleo")
    group = run.group()

    def harm(caster: str) -> BattleDeclaration:
        target = run.living(group)[0]
        return declare(
            caster, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(target,)
        )

    run.refuse(
        ResolveBattleRound(
            declarations=(harm(cleo), *(declare(member_id) for member_id in run.declarers() if member_id != cleo))
        )
    )
    run.round(harm(tam), default="auto")
    run.fight_on()


TOUCH = Scenario(
    name="touch_spell_on_a_monster",
    seed=TOUCH_SEED,
    roster=TOUCHERS,
    play=play_touch,
    beats={
        "refused_behind_the_front_rank": refused("battle.declaration.not_in_front_rank"),
        "touched_from_the_front_rank": lambda golden: bool(
            attacks(golden["event_log"], "character-0001", attack_name="cure_light_wounds")
        ),
    },
)

STAFF_BEARERS = (
    Member("Tam", "cleric", level=3, armour="plate_mail", weapons=("mace",)),
    HILD,
    Member("Cleo", "cleric", level=3, armour="plate_mail", weapons=("mace",)),
)

STAVES_SEED = 0
"""Seed 0: a goblin wounds Hild in the first round, so Cleo's touch in the second heals her. Tam's first strike, with
the staff still unidentified, comes up with the slow blows and misses, and his second, with the staff known, hits.
"""


def play_staves(run: Run) -> None:
    """Tam strikes a named goblin with a staff of striking, and Cleo heals Hild with a staff of healing."""
    run.outfit()
    striking = run.grant("Tam", "staff_of_striking")
    healing = run.grant("Cleo", "staff_of_healing")
    run.spawn("goblin", 6, 5)
    tam, cleo, hild = run.id("Tam"), run.id("Cleo"), run.id("Hild")
    group = run.group()
    run.round(declare(tam, "use_item", item_id=striking, target_group_id=group, targets=(run.living(group)[0],)))
    run.round(
        declare(tam, "use_item", item_id=striking, target_group_id=group, targets=(run.living(group)[0],)),
        declare(cleo, "use_item", item_id=healing, targets=(hild,)),
        default="auto",
    )
    run.fight_on()


STAVES = Scenario(
    name="staff_of_striking_and_staff_of_healing",
    seed=STAVES_SEED,
    roster=STAFF_BEARERS,
    play=play_staves,
    beats={
        "struck_unidentified_then_known": lambda golden: (
            len(attacks(golden["event_log"], "character-0001", attack_name="Staff of Striking")) >= 2
        ),
        "healed": has(code="combat.healing.applied", target_id="character-0002"),
    },
)

BLESSERS = (
    HILD,
    OSRIC,
    Member("Tam", "cleric", level=5, armour="plate_mail", weapons=("mace",), spells=("bless",)),
    Member("Wren", "magic_user", level=5, hp=30, spells=("protection_from_evil_10_radius_mu",)),
)

PARTY_AREA_SEED = 0
"""Seed 0: the goblins are still 30' off when Tam blesses the party and Wren wards it."""


def play_party_area(run: Run) -> None:
    """Tam's *bless* is centred on Hild and Wren's *protection from evil 10' radius* on herself."""
    run.outfit()
    run.spawn("goblin", 4, 60)
    tam, wren = run.id("Tam"), run.id("Wren")
    run.round(
        declare(tam, "cast", spell_id="bless", spell_mode="battle", targets=(run.id("Hild"),)),
        declare(wren, "cast", spell_id="protection_from_evil_10_radius_mu", spell_mode="ward"),
    )
    run.fight_on()


def party_area_cast(spell_id: str) -> Beat:
    def check(golden: dict) -> bool:
        cast = events_of(golden["event_log"], code="magic.cast.cast", spell_id=spell_id)
        return bool(cast) and len(cast[0]["target_ids"]) >= 2 and all(map(is_member, cast[0]["target_ids"]))

    return check


PARTY_AREA = Scenario(
    name="area_spells_centred_on_the_party",
    seed=PARTY_AREA_SEED,
    roster=BLESSERS,
    play=play_party_area,
    beats={"bless": party_area_cast("bless"), "ward": party_area_cast("protection_from_evil_10_radius_mu")},
)

FALLEN_TROLL_SEED = 0
"""Seed 0: a troll falls while the other still fights, so Brakk's flask and Hild's blow land on its body. The
members are 10th level, because 3rd-level fighters can't fell a troll before the trolls kill them.
"""


def play_fallen_troll(run: Run) -> None:
    """The party fights two trolls, and once one falls, Brakk throws burning oil at its body and Hild strikes it."""
    run.outfit()
    run.spawn("troll", 2, 5)
    hild, brakk = run.id("Hild"), run.id("Brakk")
    group = run.group()
    run.x(SetGroupMorale(group_id=group, score=12))
    for _ in range(MAX_SCRIPTED_ROUNDS):
        if not run.in_battle():
            raise ScenarioFailed("the battle ended before a troll fell")
        view = next(entry for entry in run.encounter().groups if entry.id == group)
        bodies = [entry.id for entry in view.members if entry.status != "alive"]
        if bodies:
            run.round(
                declare(brakk, "use_item", item_id="oil_flask", target_group_id=group, targets=(bodies[0],)),
                declare(hild, "attack", target_group_id=group, targets=(bodies[0],)),
                default="auto",
            )
            end_after(run, 3)
            return
        run.round(default="auto")
    raise ScenarioFailed("no troll fell")


FALLEN_TROLL = Scenario(
    name="fire_on_a_fallen_troll",
    seed=FALLEN_TROLL_SEED,
    roster=tuple(member.__class__(**{**member.__dict__, "hp": 150, "level": 10}) for member in FIRE_LINE),
    play=play_fallen_troll,
    beats={
        "flask_on_the_body": has(code="battle.fallen.struck", character_id="character-0003"),
        "blow_on_the_body": has(code="battle.fallen.struck", character_id=HILD_ID),
    },
)

LINE_MOVERS = (
    HILD,
    OSRIC,
    Member("Wren", "magic_user", level=5, hp=30, spells=("invisibility",)),
)

LINE_SEED = 0
"""Seed 0: the goblins act first in the second round and are already in reach, so they don't move after the fighters
fall back, and the line moves back at the end of the movement step.
"""

LINE_CLOSING_SEED = 4
"""Seed 4: the party acts first in the second round, so the line moves back to the fighters before the goblins close
on them. Seeds 0 to 3 give the goblins the initiative.
"""


def play_line(run: Run) -> None:
    """Wren turns invisible, then Hild and Osric, the only members the goblins see, fall back alone."""
    run.outfit()
    run.spawn("goblin", 4, 20)
    hild, osric, wren = run.id("Hild"), run.id("Osric"), run.id("Wren")
    run.round(declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(wren,)))
    run.round(declare(hild, "move", move="fighting_withdrawal"), declare(osric, "move", move="fighting_withdrawal"))
    run.fight_on()


def line_moves(golden: dict) -> list[str | None]:
    """For each `battle.line.moved`, the code of the event right after it."""
    log = golden["event_log"]
    return [
        log[index + 1].get("code") if index + 1 < len(log) else None
        for index, event in enumerate(log)
        if event.get("code") == "battle.line.moved"
    ]


LINE = Scenario(
    name="party_line_moves_back",
    seed=LINE_SEED,
    roster=LINE_MOVERS,
    play=play_line,
    beats={
        "line_moved_after_the_members": lambda golden: any(
            after != "battle.group.moved" for after in line_moves(golden)
        ),
    },
)

LINE_CLOSING = Scenario(
    name="group_closes_after_the_line_moves",
    seed=LINE_CLOSING_SEED,
    roster=LINE_MOVERS,
    play=play_line,
    beats={
        "group_closes_after_the_line_moved": lambda golden: "battle.group.moved" in line_moves(golden),
    },
)

SUN_SEED = 0
"""Seed 0: the vampire passes its save against the sunlight in the battle's first round and fails it in the first
round the referee passes.
"""


def daylit() -> Adventure:
    """The corridor, lit by daylight at every hour."""
    return corridor("daylight")


def play_sunlight(run: Run) -> None:
    """A vampire stands in a daylit corridor, and the referee passes rounds while it saves against the sun."""
    run.outfit()
    run.spawn("vampire_7", 1, 60)
    run.round()
    run.x(AdvanceTime(n=10, unit=TimeUnit.ROUND))
    end_after(run, 0)


SUNLIGHT = Scenario(
    name="vampire_in_daylight",
    seed=SUN_SEED,
    roster=TOUGH_LINE,
    adventure=daylit,
    play=play_sunlight,
    beats={"disintegrated": code("battle.monster.disintegrated")},
)

PREVIEW_SEED = 0
"""Seed 0: the preview comes before any draw of the round, so any seed gives it."""


def play_preview(run: Run) -> None:
    """Before the first round, preview Wren's *magic missile* at each goblin and Hild's attack at the group."""
    run.outfit()
    run.spawn("goblin", 3, 20)
    hild, wren = run.id("Hild"), run.id("Wren")
    group = run.group()
    missile = BattleCandidate(
        declaration=declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles"),
        target_field="targets",
        target_ids=tuple(run.living(group)),
    )
    attack = BattleCandidate(
        declaration=declare(hild, "attack", move="close"), target_field="target_group_id", target_ids=(group,)
    )
    run.preview([declare(member_id) for member_id in run.declarers()], [missile, attack])
    run.round(missile.declaration_for(run.living(group)[0]), attack.declaration_for(group), default="auto")
    run.fight_on()


def preview_clean(golden: dict) -> bool:
    """The preview judged each goblin and the group with no rejection, the missile's target count left out."""
    judged = golden["previews"][0]["result"]["candidates"]
    return len(judged) == 2 and all(not found for entry in judged for found in entry["rejections"].values())


PREVIEW = Scenario(
    name="round_preview_with_candidates",
    seed=PREVIEW_SEED,
    roster=(HILD, WREN),
    play=play_preview,
    beats={"previewed": preview_clean, "cast": has(code="magic.cast.cast", spell_id="magic_missile")},
)

ANTS_SEED = 0
"""Seed 0: the ants check morale once they are in melee, against 12, not their usual 7."""


def play_ants(run: Run) -> None:
    run.outfit()
    run.spawn("driver_ant", 3, 5)
    end_after(run, 16)


ANTS = Scenario(
    name="driver_ants_in_melee",
    seed=ANTS_SEED,
    roster=TOUGH_LINE,
    play=play_ants,
    beats={"morale_in_melee": has(event_type="morale_checked", score=12)},
)

NPC_AREA_SEED = 7
"""Seed 7: the expert NPC party has a caster with *fire ball*, and the ball catches all four members. Under seeds 0 to
6 no NPC casts a spell that covers more than one member.
"""

NPC_AREA = Scenario(
    name="npc_area_spell_on_the_party",
    seed=NPC_AREA_SEED,
    roster=TOUGH_LINE,
    play=play_npc("expert", sleep=False, hold=2),
    beats={
        "area_cast": lambda golden: any(
            event["caster_id"].startswith("npc-") and len(set(event["target_ids"])) >= 2
            for event in events_of(golden["event_log"], code="magic.cast.cast")
        )
    },
)


THEMES: dict[str, tuple[Scenario, ...]] = {
    "phase20_melee": (MELEE,),
    "phase20_missiles": (MISSILES,),
    "phase20_spells": (CASTING, AREA, DEVICES),
    "phase20_turning": (TURNING,),
    "phase20_stealth": (HIDING_BOTH, HIDING_EITHER, FREE_ROUND),
    "phase20_movement": (LONE_RETREAT, PURSUIT, EVASION),
    "phase20_monsters": (CLOSING, BOULDER, DRAGON, HELLHOUND, GAZE, CURSE, FIXED_ORDER),
    "phase20_hit_effects": (GHOUL, VIPER_POISON, WIGHT, MUMMY),
    "phase20_morale": (TROLL, MORALE, HALF, CRAVEN),
    "phase20_npc_party": (NPC_BASIC, NPC_EXPERT),
    "phase20_protection": (WARDS, SCROLL_WARD),
    "phase20_confusion": (CONFUSION,),
    "phase20_initiative": (SURPRISE, INDIVIDUAL, SHREWS),
    "phase20_defeat": (DEFEAT,),
    "phase20_reach": (HAND_OVER, WAKE, TOUCH, STAVES, PARTY_AREA, LINE, LINE_CLOSING, PREVIEW),
    "phase20_fallen": (FALLEN_TROLL, SUNLIGHT, ANTS, NPC_AREA),
}
"""Each golden file's stem and the scenarios it holds."""


def run_scenario(scenario: Scenario, seed: int | None = None) -> tuple[Run, dict]:
    """Play `scenario` from its seed, or from `seed`, check that it reached every beat, and return its golden entry.

    Raises:
        ScenarioFailed: If the script can't go on from the state the dice made, or a beat is missing.
    """
    run = Run(scenario, scenario.seed if seed is None else seed)
    scenario.play(run)
    if run.in_battle():
        raise ScenarioFailed("the script ended with the battle still running")
    run.checkpoint("end")
    session = run.session
    golden = {
        "master_seed": run.session.master_seed,
        "adventure": scenario.adventure.__name__,
        "ruleset": scenario.ruleset.model_dump(mode="json"),
        "beats": sorted(scenario.beats),
        "party_document": run.party_document,
        "checkpoints": run.checkpoints,
        "refusals": run.refusals,
        "previews": run.previews,
        "command_log": [command.model_dump(mode="json") for command in session.command_log],
        "event_log": serialize_events(session.event_log),
        "transcript": [format_message(entry) for entry in session.event_log if isinstance(entry, Event)],
        "final_stream_states": {
            key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()
        },
        "final_clock_rounds": session.clock.rounds,
        "final_mode": session.mode.value,
        "final_party": final_party(session),
    }
    missing = missing_beats(scenario.beats, golden)
    if missing:
        raise ScenarioFailed(f"missing beats: {missing}")
    return run, golden


def final_party(session) -> list[dict]:
    """Each member's state at the end, for the ammunition, the hit points, and the conditions a beat reads."""
    return [member.model_dump(mode="json") for member in session.party.members]


def theme_golden(scenarios: tuple[Scenario, ...]) -> dict:
    return {"scenarios": {scenario.name: run_scenario(scenario)[1] for scenario in scenarios}}


def golden_path(theme: str) -> Path:
    return GOLDEN_DIR / f"{theme}.json"


def search(name: str, start: int = 0, stop: int = 2000) -> int:
    """The first seed from `start` at which the scenario called `name` reaches every beat."""
    scenario = next(scenario for scenarios in THEMES.values() for scenario in scenarios if scenario.name == name)
    for seed in range(start, stop):
        try:
            run_scenario(scenario, seed)
        except (ScenarioFailed, ValueError) as reason:
            print(f"seed {seed}: {reason}")
            continue
        return seed
    raise SystemExit(f"no seed in [{start}, {stop}) reached every beat of {name}")


def main(argv: list[str]) -> None:
    if argv[:1] == ["--search"]:
        start = int(argv[2]) if len(argv) > 2 else 0
        print(f"seed {search(argv[1], start)} reaches every beat of {argv[1]}")
        return
    themes = argv or list(THEMES)
    for theme in themes:
        golden = theme_golden(THEMES[theme])
        path = golden_path(theme)
        path.write_text(json.dumps(golden, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {path} ({len(golden['scenarios'])} scenarios)")


if __name__ == "__main__":
    main(sys.argv[1:])
