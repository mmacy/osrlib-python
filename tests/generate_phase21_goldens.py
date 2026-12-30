"""Generate the phase 21 golden: a retainer hired, an adventure with a companion and a peril check, and a settlement.

One golden file, `phase21_retainers.json`, records one game played through `GameSession.execute` from a fixed master
seed, with no listener registered, so the command log alone replays it:

1. In town, Hild has coin to hire with. A day's `SeekRetainers` rolls the applicants on the `hiring` stream: the
   two candidates the town lists, Pell and Old Tam, and the applicants the town's dice find.
2. Hild's offer to Old Tam, a third-level cleric, is refused at no cost because he is above her level. Her offer to
   Pell rolls on the Retainer Hiring Reactions table, again on the `hiring` stream, and Pell joins as her retainer.
3. The party enters the crypt, and the referee's `JoinParty` brings in Corwin, a companion the adventure writes in
   `Adventure.characters`: an elf who poses as a fighter. The default `Ruleset.companion_control` gives him to the
   referee, so the players see the reduced form of him and never his sheet.
4. Five goblins attack. The battle runs until it ends. Hild falls in it, so the session rolls Pell's loyalty check
   in peril on the `loyalty` stream, and he passes and fights on. Dag falls too, and the goblins don't win.
5. The party takes the goblins' coins and rests a day, which crosses a day boundary, so Pell's wage is paid from
   his dead employer's purse. Corwin leaves at the crypt's mouth with `LeaveParty`.
6. Back in town, Pell's share of the treasure comes due, and `EnterDungeon` is refused at no cost until the party
   settles. `SettleRetainers` pays him, with a bonus, and rolls his loyalty check after the adventure, which he
   passes. The crypt opens to the party again.

The golden records the command log, every event, the transcript, the refusals with the point in the log where each
came, the final state of each random number stream, the clock, the mode, and the party's final records.
`test_phase21_goldens.py` replays the log from the seed, saves and loads the session at every command boundary, and
sweeps everything the players get for a loyalty score, a hiring or loyalty roll, and Corwin's hidden sheet.

The master seed is chosen so that every step above happens as written. `uv run python
tests/generate_phase21_goldens.py --search [START]` scans seeds and prints the first that reaches every beat.

Run `uv run python tests/generate_phase21_goldens.py` to write the file, and explain any golden change in the commit
message.
"""

import json
import sys
from pathlib import Path

from osrlib.core.events import Event
from osrlib.crawl.adventure import Adventure, CharacterSpec, RetainerCandidate, TownRetainers
from osrlib.crawl.commands import (
    EndEncounter,
    EnterDungeon,
    EquipItem,
    GrantCoins,
    GrantItem,
    JoinParty,
    LeaveParty,
    MoveParty,
    OfferRetainer,
    Rest,
    RetainerBonus,
    SeekRetainers,
    SessionMode,
    SettleRetainers,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction, WanderingSpec
from osrlib.messages import format_message
from phase20_fixtures import (
    Beat,
    Member,
    Run,
    Scenario,
    ScenarioFailed,
    corridor,
    events_of,
    missing_beats,
    serialize_events,
)

GOLDEN_PATH = Path(__file__).parent / "goldens" / "phase21_retainers.json"

SEED = 8
"""The master seed: the first that reaches every beat. Pell accepts Hild's offer with a hiring roll of 13, which gives
him a loyalty of 9. Hild dies in the battle, and Pell's check in peril rolls 7. Dag dies too, and the party wins. Pell's
check after the adventure rolls 4. Under seeds 0 to 7, Pell refuses the offer, or neither Pell's employer nor half
the party falls, or Pell quits at the settlement.
"""

EMPLOYER = "Hild"
"""The character who hires the retainer."""

PELL = RetainerCandidate(id="pell", name="Pell", class_id="fighter", level=1)
"""The candidate Hild hires, on the standard terms and the standard kit."""

OLD_TAM = RetainerCandidate(id="old-tam", name="Old Tam", class_id="cleric", level=3)
"""A candidate above Hild's level, so an offer to him is refused at no cost."""

CORWIN = CharacterSpec(
    id="the-hidden-one",
    name="Corwin",
    class_id="elf",
    level=3,
    scores={"str": 17, "int": 16, "wis": 15, "dex": 14, "con": 13, "cha": 12},
    hit_points=17,
    alignment="chaotic",
    item_ids=("chainmail", "sword", "garlic"),
    appears_as="fighter",
)
"""The companion: an elf who poses as a fighter. The roster is lawful, and Corwin is the only elf and the only one
with garlic, so those values identify his sheet."""

ROSTER = (
    Member(
        name="Hild", class_id="fighter", level=2, hp=9, armour="chainmail", weapons=("sword",), scores=(("cha", 13),)
    ),
    Member(name="Osric", class_id="cleric", level=2, hp=8, armour="chainmail", weapons=("mace",)),
    Member(name="Wren", class_id="magic_user", level=2, hp=4, weapons=("dagger",)),
    Member(name="Dag", class_id="thief", level=2, hp=5, armour="leather", weapons=("short_sword",)),
)
"""The party. Hild's Charisma of 13 gives +1 on the hiring roll, up to five retainers, and a loyalty of 8."""

GOBLINS = 5
"""The goblins that attack in the crypt."""

BONUS_CP = 2_000
"""Hild's bonus to Pell at the settlement: 20 gp."""


def crypt() -> Adventure:
    """The phase 20 corridor in daylight, with the town's candidates and Corwin to join."""
    adventure = corridor("daylight")
    (dungeon,) = adventure.dungeons
    (level,) = dungeon.levels
    quiet = level.model_copy(update={"wandering": WanderingSpec(chance_in_six=0)})
    dungeon = dungeon.model_copy(update={"levels": (quiet,)})
    town = adventure.town.model_copy(
        update={"retainers": TownRetainers(applicants_dice="1d2", candidates=(PELL, OLD_TAM))}
    )
    return adventure.model_copy(update={"town": town, "dungeons": (dungeon,), "characters": (CORWIN,)})


def outfit(run: Run) -> None:
    """Grant and equip each member's armour and weapons in town, and give Hild coin to hire and pay with."""
    for spec, member in zip(ROSTER, run.session.party.members, strict=True):
        for item_id in (*((spec.armour,) if spec.armour else ()), *spec.weapons):
            # Wren throws a dagger in each of eight rounds from the back rank. Give her one per throw so
            # the same combat rolls still bring down Pell's employer and test his loyalty in peril.
            quantity = 8 if item_id == "dagger" else 1
            run.x(GrantItem(character_id=member.id, item_id=item_id, quantity=quantity))
            run.x(EquipItem(character_id=member.id, item_id=item_id))
        run.x(GrantItem(character_id=member.id, item_id="rations_standard", quantity=2))
    run.x(GrantCoins(character_id=run.id(EMPLOYER), coins={"gp": 60}))


def applicant(run: Run, candidate_id: str) -> str:
    """The id of the applicant who is the named candidate."""
    return next(entry.id for entry in run.session.hiring.applicants if entry.candidate_id == candidate_id)


def play(run: Run) -> None:
    hild = run.id(EMPLOYER)
    outfit(run)
    # The hire.
    run.x(SeekRetainers())
    run.refuse(
        OfferRetainer(
            character_id=hild, applicant_id=applicant(run, OLD_TAM.id), wage_cp_per_day=300, treasure_share_pct=50
        )
    )
    run.x(
        OfferRetainer(
            character_id=hild, applicant_id=applicant(run, PELL.id), wage_cp_per_day=100, treasure_share_pct=50
        )
    )
    if not run.session.party.retainers:
        raise ScenarioFailed("Pell didn't accept")
    run.checkpoint("hired")
    # The adventure, and the companion.
    run.x(EnterDungeon(dungeon_id="crypt"))
    run.x(JoinParty(character_ref=CORWIN.id))
    run.x(MoveParty(direction=Direction.EAST))
    run.checkpoint("joined")
    # The battle.
    run.spawn("goblin", GOBLINS, 20)
    run.fight_on()
    if run.session.mode is SessionMode.ENCOUNTER:
        run.x(EndEncounter(outcome="departed"))
    if run.session.mode is not SessionMode.EXPLORING:
        raise ScenarioFailed(f"the battle ended in {run.session.mode.value}")
    run.checkpoint("after_battle")
    # The loot, a day's rest, and the companion's leaving.
    run.x(GrantCoins(character_id=hild, coins={"gp": 150, "sp": 40}))
    run.x(Rest(kind="day"))
    run.x(MoveParty(direction=Direction.WEST))
    run.x(LeaveParty(character_ref=CORWIN.id))
    # The return and the settlement.
    run.x(TravelToTown())
    run.checkpoint("returned")
    run.refuse(EnterDungeon(dungeon_id="crypt"))
    pell = next(record.member_id for record in run.session.party.retainers)
    run.x(SettleRetainers(bonuses=(RetainerBonus(member_id=pell, bonus_cp=BONUS_CP),)))
    run.x(EnterDungeon(dungeon_id="crypt"))


def has_code(name: str, **fields) -> Beat:
    return lambda golden: bool(events_of(golden["event_log"], code=name, **fields))


def refused_with(code_: str) -> Beat:
    """A beat: the script recorded a refusal with this code alone."""
    return lambda golden: any(
        [rejection["code"] for rejection in refusal["rejections"]] == [code_] for refusal in golden["refusals"]
    )


def peril_check_passed(golden: dict) -> bool:
    """The session rolled Pell's loyalty in peril, because his employer fell or half the party had, and he passed."""
    return any(
        event["cause"] in ("employer_fell", "half_fallen")
        for event in events_of(golden["event_log"], code="retainer.loyalty.passed")
    )


def companion_joined_under_the_referee(golden: dict) -> bool:
    return any(
        event["controller_id"] is None
        for event in events_of(golden["event_log"], code="session.member.added", kind="companion")
    )


def stayed_after_the_settlement(golden: dict) -> bool:
    """Pell passed the check after the adventure, stayed, and is a retainer in the party at the end."""
    passed = events_of(golden["event_log"], code="retainer.loyalty.passed", cause="after_adventure")
    settled = events_of(golden["event_log"], code="town.retainers.settled")
    retainers = [record["member_id"] for record in golden["final_party_records"]["retainers"]]
    return bool(passed) and bool(settled) and settled[-1]["character_ids"] == retainers and len(retainers) == 1


BEATS: dict[str, Beat] = {
    "applicants_found": has_code("town.hiring.applicants_found"),
    "offer_above_level_refused": refused_with("town.hiring.applicant_level_too_high"),
    "hired": has_code("town.hiring.hired"),
    "companion_joined": companion_joined_under_the_referee,
    "peril_check_passed": peril_check_passed,
    "wage_paid": has_code("session.retainer.wage_paid"),
    "companion_left": has_code("session.member.removed", reason="left"),
    "share_due": has_code("town.retainers.share_due"),
    "unsettled_dungeon_refused": refused_with("town.retainers.unsettled"),
    "paid_with_a_bonus": has_code("town.retainers.paid", bonus_cp=BONUS_CP),
    "stayed_after_the_settlement": stayed_after_the_settlement,
    "back_in_the_crypt": lambda golden: golden["final_mode"] == "exploring",
}
"""Each step of the scenario, as a check over the golden. The generator refuses a seed that misses one."""

SCENARIO = Scenario(name="phase21_retainers", seed=SEED, roster=ROSTER, play=play, beats=BEATS, adventure=crypt)


def final_party(session) -> list[dict]:
    """Each member's sheet at the end."""
    return [member.model_dump(mode="json") for member in session.party.members]


def final_party_records(session) -> dict:
    """The party's retainer and companion records at the end."""
    party = session.party
    return {
        "retainers": [record.model_dump(mode="json") for record in party.retainers],
        "companions": [record.model_dump(mode="json") for record in party.companions],
    }


def stream_states(session) -> dict:
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


def run_scenario(seed: int = SEED) -> tuple[Run, dict]:
    """Play the scenario from `seed`, check that it reached every beat, and return the run and its golden.

    Raises:
        ScenarioFailed: If the script can't go on from the state the dice made, or a beat is missing.
    """
    run = Run(SCENARIO, seed)
    play(run)
    session = run.session
    golden = {
        "master_seed": seed,
        "ruleset": SCENARIO.ruleset.model_dump(mode="json"),
        "beats": sorted(BEATS),
        "party_document": run.party_document,
        "checkpoints": run.checkpoints,
        "refusals": run.refusals,
        "command_log": [command.model_dump(mode="json") for command in session.command_log],
        "event_log": serialize_events(session.event_log),
        "transcript": [format_message(entry) for entry in session.event_log if isinstance(entry, Event)],
        "final_stream_states": stream_states(session),
        "final_clock_rounds": session.clock.rounds,
        "final_mode": session.mode.value,
        "final_party": final_party(session),
        "final_party_records": final_party_records(session),
        "final_hiring": session.hiring.model_dump(mode="json"),
    }
    missing = missing_beats(BEATS, golden)
    if missing:
        raise ScenarioFailed(f"missing beats: {missing}")
    return run, golden


def search(start: int = 0, stop: int = 2000) -> int:
    """The first seed from `start` at which the scenario reaches every beat."""
    for seed in range(start, stop):
        try:
            run_scenario(seed)
        except (ScenarioFailed, ValueError) as reason:
            print(f"seed {seed}: {reason}")
            continue
        return seed
    raise SystemExit(f"no seed in [{start}, {stop}) reached every beat")


def write(golden: dict) -> None:
    GOLDEN_PATH.write_text(json.dumps(golden, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: list[str]) -> None:
    if argv[:1] == ["--search"]:
        start = int(argv[1]) if len(argv) > 1 else 0
        print(f"seed {search(start)} reaches every beat")
        return
    _, golden = run_scenario()
    write(golden)
    print(f"wrote {GOLDEN_PATH} from seed {SEED} ({len(golden['command_log'])} commands)")


if __name__ == "__main__":
    main(sys.argv[1:])
