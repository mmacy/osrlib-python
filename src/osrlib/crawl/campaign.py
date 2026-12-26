"""One party's adventures and the history of its runs.

Keep the [`Campaign`][osrlib.crawl.campaign.Campaign] and the open
[`GameSession`][osrlib.crawl.session.GameSession] in separate documents. Both contain referee secrets.
"""

import hashlib
import json
from typing import Any, Literal, Self

from pydantic import ConfigDict, Field

from osrlib.core.frozen import _Model
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl._names import _check_key
from osrlib.crawl._start import _refuse_unready
from osrlib.crawl.adventure import MAX_ID_LENGTH, MAX_NAME_LENGTH, Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession, _canonical
from osrlib.crawl.states import AdventureState, PartyState, SettingState, _AdventureKey
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import StartRefused

__all__ = ["Campaign", "CampaignAdventure", "CampaignRun"]


class CampaignAdventure(_Model):
    """An adventure and the changes the party left there."""

    model_config = ConfigDict(frozen=True)

    key: _AdventureKey
    """The campaign's name for the adventure and its town."""
    adventure: Adventure
    """The adventure as written."""
    state: AdventureState | None
    """The last hand-off, or `None` before the first completed run."""

    @property
    def status(self) -> Literal["new", "unfinished", "won"]:
        """Return the adventure's status at the last hand-off."""
        if self.state is None:
            return "new"
        return "unfinished" if self.state.won_round is None else "won"


class CampaignRun(_Model):
    """One opening and its outcome, if known."""

    model_config = ConfigDict(frozen=True)

    number: int = Field(ge=1, strict=True)
    """Position in the history, starting at one."""
    key: _AdventureKey
    """The adventure played."""
    opening_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    """SHA-256 of the opening with its JSON keys sorted."""
    opened_round: int = Field(ge=0, strict=True)
    """Round when the party set out."""
    closed_round: int | None = Field(default=None, ge=0, strict=True)
    """Round of the hand-off, or the opening round for an abandoned run."""
    outcome: Literal["won", "left", "fallen", "abandoned"] | None = None
    """How play ended, or `None` for the open run."""


_OUTCOMES = {SessionMode.LEFT: "left", SessionMode.VICTORY: "won", SessionMode.GAME_OVER: "fallen"}


def _digest(opening: dict[str, object]) -> str:
    """Include the entire opening as recorded by the originating engine."""
    return hashlib.sha256(json.dumps(_canonical(opening), sort_keys=True).encode()).hexdigest()


class Campaign(_Model):
    """One party, its towns, and its adventures between runs.

    Call [`start`][osrlib.crawl.campaign.Campaign.start] once. Save with
    [`save_campaign`][osrlib.persistence.save_campaign] after opening, closing or abandoning a run.
    Only the [`GameSession`][osrlib.crawl.session.GameSession] plays commands and advances time.
    """

    model_config = ConfigDict(validate_assignment=True)

    id: str = Field(min_length=1, max_length=MAX_ID_LENGTH, frozen=True)
    """An ID the application assigns, unique among its campaigns."""
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    """What the players call this campaign."""
    ruleset: Ruleset
    """Rules for every run. Replace only between runs."""
    party_state: PartyState
    """The party at rest, including its clock and ID counters."""
    from_party_state: bool = Field(default=False, frozen=True)
    """Whether the party brought its own starting hour and prior commitments, even at round zero."""
    setting_state: SettingState
    """The towns, keyed by adventure."""
    adventures: list[CampaignAdventure]
    """Adventures in the order they were added."""
    runs: list[CampaignRun]
    """All runs in opening order, including abandoned ones."""

    def __setattr__(self, name: str, value: Any) -> None:
        """Guard the ruleset before assignment, so a refusal leaves it untouched."""
        if name == "ruleset" and self.open_run is not None:
            raise ValueError("campaign.run.open")
        super().__setattr__(name, value)

    @classmethod
    def start(cls, name: str, party: Party | PartyState, *, id: str, ruleset: Ruleset | None = None) -> Self:
        """Copy a plain party or continue from a [`PartyState`][osrlib.crawl.states.PartyState].

        The first adventure sets the starting hour only for a plain party. A party with nobody standing
        raises [`StartRefused`][osrlib.errors.StartRefused].
        """
        if not isinstance(party, Party | PartyState):
            raise TypeError("a campaign needs a Party or PartyState")
        # Reuse the plain-party start for IDs, worn items and conditions. The stand-in has no
        # content and contributes neither a town nor a run to the campaign.
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        empty = Adventure(
            name="Start", town=TownSpec(name="Start"), dungeons=(DungeonSpec(id="start", levels=(level,)),)
        )
        # GameSession.new copies a PartyState and checks readiness itself for that case.
        starting = party.model_copy(deep=True) if isinstance(party, Party) else party
        game = GameSession.new(starting, empty, seed=0, ruleset=ruleset)
        if isinstance(party, Party):
            _refuse_unready(game.party_state, game.setting_state, None, continued=True)
        return cls(
            id=id,
            name=name,
            ruleset=game.ruleset,
            party_state=game.party_state,
            from_party_state=isinstance(party, PartyState),
            setting_state=SettingState(),
            adventures=[],
            runs=[],
        )

    def add_adventure(self, adventure: Adventure, *, key: str) -> None:
        """Validate and append an adventure under a unique key. The same adventure can have several keys."""
        from osrlib.persistence import MAX_CAMPAIGN_ADVENTURES

        _check_key(key)
        if len(self.adventures) >= MAX_CAMPAIGN_ADVENTURES:
            raise ValueError(f"a campaign can have at most {MAX_CAMPAIGN_ADVENTURES} adventures")
        if any(entry.key == key for entry in self.adventures):
            raise ValueError(f"duplicate adventure key {key!r}")
        validate_adventure(adventure, load_monsters(), load_equipment())
        self.adventures.append(CampaignAdventure(key=key, adventure=adventure, state=None))

    @property
    def over(self) -> bool:
        """Return whether the last hand-off left the party fallen."""
        return bool(self.party_state.fallen)

    @property
    def open_run(self) -> CampaignRun | None:
        """Return the outstanding run, or `None` between runs."""
        return self.runs[-1] if self.runs and self.runs[-1].outcome is None else None

    def _prepare(self, key: str, seed: int, player_handle_key: bytes | None) -> GameSession:
        """Check and build on copies. Only open records a run."""
        from osrlib.persistence import MAX_CAMPAIGN_RUNS

        entry = next((entry for entry in self.adventures if entry.key == key), None)
        problems = []
        if self.over:
            problems.append(Rejection(code="campaign.over"))
        if run := self.open_run:
            problems.append(Rejection(code="campaign.run.open", params={"run": run.number}))
        if len(self.runs) >= MAX_CAMPAIGN_RUNS:
            problems.append(Rejection(code="campaign.run.limit", params={"limit": MAX_CAMPAIGN_RUNS}))
        if entry is None:
            problems.append(
                Rejection(code="campaign.adventure.unknown", params={"key": key} if isinstance(key, str) else {})
            )
        if problems:
            raise StartRefused(", ".join(problem.code for problem in problems), problems)
        assert entry is not None
        party = self.party_state
        if not self.from_party_state and not self.setting_state.towns:
            party = party.model_copy(update={"start_hour": entry.adventure.start_hour})
        # Returning to an adventure will pass its state to GameSession.new here.
        if entry.state is not None:
            played = Rejection(code="campaign.adventure.played", params={"key": key})
            raise StartRefused(played.code, (played,))
        return GameSession.new(
            party,
            entry.adventure,
            key=key,
            seed=seed,
            ruleset=self.ruleset,
            setting_state=self.setting_state,
            player_handle_key=player_handle_key,
        )

    def check_open(self, key: str, *, seed: int = 0, player_handle_key: bytes | None = None) -> tuple[Rejection, ...]:
        """Return campaign or game start refusals without opening a run."""
        try:
            self._prepare(key, seed, player_handle_key)
        except StartRefused as error:
            return error.rejections
        return ()

    def open(self, key: str, *, seed: int, player_handle_key: bytes | None = None) -> GameSession:
        """Open a run on copies of the states. Raise [`StartRefused`][osrlib.errors.StartRefused] on refusal."""
        game = self._prepare(key, seed, player_handle_key)
        number = len(self.runs) + 1
        assert game.opening is not None
        game.opening.update(campaign_id=self.id, run_number=number)
        self.runs.append(
            CampaignRun(number=number, key=key, opened_round=game.clock.rounds, opening_digest=_digest(game.opening))
        )
        return game

    def check_close(self, session: GameSession) -> tuple[Rejection, ...]:
        """Check that the game belongs to the open run and can be handed off."""
        run = self.open_run
        opening = session.opening
        if (
            run is None
            or opening is None
            or opening.get("campaign_id") != self.id
            or opening.get("run_number") != run.number
            or _digest(opening) != run.opening_digest
            or session.adventure_state.key != run.key
            or session.master_seed != opening.get("seed")
            or session.setting_state.towns.keys() != self.setting_state.towns.keys() | {run.key}
            or session.ruleset != self.ruleset
            or session.clock.rounds < run.opened_round
            or not any(e.key == run.key and e.adventure == session.adventure for e in self.adventures)
        ):
            return (Rejection(code="campaign.run.mismatch"),)
        return session.check_hand_off()

    def close(self, session: GameSession) -> None:
        """Take back the three states, or raise `ValueError` without changing the campaign."""
        if problems := self.check_close(session):
            raise ValueError(", ".join(problem.code for problem in problems))
        run = self.open_run
        assert run is not None
        handoff = session.hand_off()
        index = next(i for i, entry in enumerate(self.adventures) if entry.key == run.key)
        entry = self.adventures[index].model_copy(update={"state": handoff.adventure_state})
        closed = run.model_copy(
            update={"closed_round": handoff.party_state.clock.rounds, "outcome": _OUTCOMES[session.mode]}
        )

        self.party_state = handoff.party_state
        self.setting_state = handoff.setting_state
        self.adventures[index] = entry
        self.runs[-1] = closed

    def abandon(self) -> None:
        """Give up the open run without taking its progress. Raise `ValueError` if none is open."""
        run = self.open_run
        if run is None:
            raise ValueError("campaign.run.mismatch")
        self.runs[-1] = run.model_copy(update={"closed_round": run.opened_round, "outcome": "abandoned"})

    def _check_history(self) -> None:
        """Check the run sequence and match each town and state to the runs that produced it."""
        states = {entry.key: entry.state for entry in self.adventures}
        if len(states) != len(self.adventures):
            raise ValueError("duplicate adventure key")
        if self.party_state.expedition is not None:
            raise ValueError("a campaign can't have an open expedition")
        # A death after victory or departure still records the fall without changing the terminal mode.
        if self.over and (not self.runs or self.runs[-1].outcome in (None, "abandoned")):
            raise ValueError("a fallen party needs a final hand-off")

        clock = self.party_state.clock.rounds
        previous = 0
        first: dict[str, int] = {}
        last: dict[str, int] = {}
        won: set[str] = set()
        for number, run in enumerate(self.runs, 1):
            if run.number != number or run.key not in states or not previous <= run.opened_round <= clock:
                raise ValueError(f"run {number} has the wrong number, key or opening round")
            if run.outcome is None:
                if run.closed_round is not None or number != len(self.runs):
                    raise ValueError("only the last run can be open, with no closing round")
                continue
            if run.closed_round is None or not run.opened_round <= run.closed_round <= clock:
                raise ValueError(f"run {number} has an invalid closing round")
            previous = run.closed_round
            if run.outcome == "abandoned":
                if run.closed_round != run.opened_round:
                    raise ValueError("an abandoned run can't advance the clock")
                continue
            if (
                not first
                and not self.from_party_state
                and self.party_state.start_hour
                != next(entry.adventure.start_hour for entry in self.adventures if entry.key == run.key)
            ):
                raise ValueError("the party must keep the starting hour of its first adventure")
            first.setdefault(run.key, run.opened_round)
            last[run.key] = run.closed_round
            if run.outcome == "won":
                state = states[run.key]
                if (
                    run.key in won
                    or state is None
                    or state.won_round is None
                    or not run.opened_round <= state.won_round <= run.closed_round
                ):
                    raise ValueError(f"run {number} doesn't match the adventure's victory")
                won.add(run.key)

        if self.setting_state.towns.keys() != last.keys():
            raise ValueError("the towns don't match the adventures played")
        # A party from another game can still need items for adventures outside this campaign.
        needed = self.party_state.needed.keys()
        if needed & won or (not self.from_party_state and needed - last.keys()):
            raise ValueError("only unfinished adventures can still need items")
        for key, state in states.items():
            if state is None:
                if key in last:
                    raise ValueError(f"missing adventure state for {key!r}")
                continue
            if state.key != key or state.opened_round != first.get(key) or state.left_round != last.get(key):
                raise ValueError(f"adventure state for {key!r} doesn't match its runs")
            if state.dungeon.location.kind != "town":
                raise ValueError(f"the party hasn't left the dungeon in {key!r}")
            if (state.concluded_by is None) != (state.concluded_round is None):
                raise ValueError(f"incomplete conclusion for {key!r}")
            if state.concluded_round is not None and state.concluded_round < state.opened_round:
                raise ValueError(f"conclusion before the opening of {key!r}")
            if state.won_round is not None and (
                state.concluded_round is None or state.won_round < state.concluded_round
            ):
                raise ValueError(f"victory without a prior conclusion in {key!r}")
            if (state.won_round is not None) != (key in won):
                raise ValueError(f"victory in {key!r} doesn't match its runs")
