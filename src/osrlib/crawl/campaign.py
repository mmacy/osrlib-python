"""Manage one party across several adventures.

Create a [`Campaign`][osrlib.crawl.campaign.Campaign] with
[`start`][osrlib.crawl.campaign.Campaign.start] or restore one with
[`load_campaign`][osrlib.persistence.load_campaign]. Each
[`CampaignAdventure`][osrlib.crawl.campaign.CampaignAdventure] pairs the adventure as played
with the party's progress there. Each [`CampaignRun`][osrlib.crawl.campaign.CampaignRun] records one
game in the party's history, even if you lost the game and had to abandon it.

Save the campaign and the open [`GameSession`][osrlib.crawl.session.GameSession] separately.
Both documents contain referee secrets. Use [`Campaign.view`][osrlib.crawl.campaign.Campaign.view]
between games and [`GameSession.view`][osrlib.crawl.session.GameSession.view] during play.
Pass [`Visibility.PLAYER`][osrlib.core.events.Visibility.PLAYER] to either for the players' screen.
"""

import hashlib
import json
from operator import is_none
from typing import Any, Literal, Self

from pydantic import ConfigDict, Field

from osrlib.core.events import Visibility
from osrlib.core.frozen import _Model
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl import _journey
from osrlib.crawl._away import _carry_on_options
from osrlib.crawl._hand_off import _keys_named
from osrlib.crawl._names import _check_key, _Key
from osrlib.crawl._start import _refuse_unready, _stand_in
from osrlib.crawl.adventure import (
    MAX_ID_LENGTH,
    MAX_NAME_LENGTH,
    Adventure,
    AdventurePlacement,
    Setting,
    validate_adventure,
    validate_placement,
    validate_setting,
)
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession, _canonical
from osrlib.crawl.states import AdventureState, ChartNote, Journey, PartyState, RegionState, SettingState
from osrlib.crawl.views import CampaignAdventureView, CampaignRunView, CampaignView, ChartView, _chart_view
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import StartRefused

__all__ = ["Campaign", "CampaignAdventure", "CampaignRun"]


class CampaignAdventure(_Model):
    """One entry in [`Campaign.adventures`][osrlib.crawl.campaign.Campaign.adventures].

    Call [`Campaign.add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure] to create an entry.
    Read the entry again after [`Campaign.place_adventure`][osrlib.crawl.campaign.Campaign.place_adventure]
    or [`Campaign.close`][osrlib.crawl.campaign.Campaign.close]. Both replace it with an updated copy.
    """

    model_config = ConfigDict(frozen=True)

    key: _Key
    """The unique name you gave this adventure. Pass it to [`Campaign.open`][osrlib.crawl.campaign.Campaign.open].
    Without a map this also identifies the town in [`SettingState.towns`][osrlib.crawl.states.SettingState.towns].
    """
    adventure: Adventure
    """The complete [`Adventure`][osrlib.crawl.adventure.Adventure] as played, including referee secrets.
    A placed adventure bundles the campaign's setting and its placement."""
    placement: AdventurePlacement | None = Field(default=None, exclude_if=is_none)
    """The [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] for this entry, or `None` if
    the campaign has no map or you haven't placed the adventure yet. On a map, call
    [`Campaign.place_adventure`][osrlib.crawl.campaign.Campaign.place_adventure] before the first run to set or
    change the placement."""
    state: AdventureState | None
    """The [`AdventureState`][osrlib.crawl.states.AdventureState] at the last hand-off, including dungeon maps,
    flags, and quests. `None` until you close a run here. Opening or abandoning a run leaves it unchanged.
    """

    @property
    def status(self) -> Literal["new", "unfinished", "won"]:
        """Return the result of the last hand-off for this adventure.

        The status is `"new"` before the first hand-off, `"unfinished"` after leaving without a win or
        falling, and `"won"` after victory, whatever happens on a later visit. During play, read
        [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] for the live result.
        """
        if self.state is None:
            return "new"
        return "unfinished" if self.state.won_round is None else "won"


class CampaignRun(_Model):
    """A record of one game from [`Campaign.open`][osrlib.crawl.campaign.Campaign.open].

    Look up the current record in [`Campaign.open_run`][osrlib.crawl.campaign.Campaign.open_run].
    Closing or abandoning the run replaces that record in [`Campaign.runs`][osrlib.crawl.campaign.Campaign.runs].
    To replay the commands, retain the separate [`game save`][osrlib.persistence.save_game].
    """

    model_config = ConfigDict(frozen=True)

    number: int = Field(ge=1, strict=True)
    """Position in [`Campaign.runs`][osrlib.crawl.campaign.Campaign.runs], starting at 1. Even an abandoned
    run reserves its number. Use the campaign ID and this number together to locate a game save.
    """
    key: _Key
    """The [`CampaignAdventure.key`][osrlib.crawl.campaign.CampaignAdventure.key] chosen for this run."""
    opening_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    """The SHA-256 digest of [`GameSession.opening`][osrlib.crawl.session.GameSession.opening], without the
    listeners' data, as 64 lowercase hex digits.
    [`Campaign.check_close`][osrlib.crawl.campaign.Campaign.check_close] compares it with the
    game's opening to recognize the run, even after you reload both documents.
    """
    opened_round: int = Field(ge=0, strict=True)
    """The party's clock in rounds when the game opened. Rounds continue across adventures, so on a return this is the
    round the party arrives."""
    closed_round: int | None = Field(default=None, ge=0, strict=True)
    """The party's clock in rounds at hand-off, or `None` while open. Abandoning a run sets this to
    `opened_round` because the campaign discards all progress in that game.
    """
    outcome: Literal["won", "left", "fallen", "abandoned"] | None = None
    """How the run ended, or `None` until you close or abandon it.

    Closing records `"won"` for `victory`, `"left"` for a voluntary departure, and `"fallen"` for `game_over`.
    [`CarryOn`][osrlib.crawl.commands.CarryOn] preserves the outcome, so a `"fallen"` run can be followed by
    another run. A later visit can end in `"left"` or `"fallen"` without changing an earlier win.
    [`Campaign.abandon`][osrlib.crawl.campaign.Campaign.abandon] records `"abandoned"` without a hand-off.
    Read [`Campaign.over`][osrlib.crawl.campaign.Campaign.over] to decide whether the party can continue.
    """


_OUTCOMES = {SessionMode.LEFT: "left", SessionMode.VICTORY: "won", SessionMode.GAME_OVER: "fallen"}


def _digest(opening: dict[str, Any]) -> str:
    """Hash the opening as recorded by the originating engine, except for the listeners' data.

    That data can be anything, so it might not fit into JSON, or come back from JSON as something else.
    """
    state = {name: value for name, value in opening["adventure_state"].items() if name != "listener_state"}
    hashed = _canonical({**opening, "adventure_state": state})
    return hashlib.sha256(json.dumps(hashed, sort_keys=True).encode()).hexdigest()


def _previous_march(journey: Journey) -> Journey | None:
    """Keep the previous march until the first opening chooses a home town, without bringing along chart notes."""
    if journey.day is None and not journey.days_marched and not journey.overmarched:
        return None
    fields = {"setting", "at", "day", "days_marched", "overmarched"}
    return Journey.model_validate(journey.model_dump(include=fields))


class Campaign(_Model):
    """One party, its towns, its adventures, and its run history.

    Use [`start`][osrlib.crawl.campaign.Campaign.start] for a new campaign and
    [`load_campaign`][osrlib.persistence.load_campaign] to continue a saved one.
    To play several adventures on the same map, choose a [`Setting`][osrlib.crawl.adventure.Setting]
    at the start. Call [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure] once per adventure
    and supply a placement for each one on the map.
    Each call to [`open`][osrlib.crawl.campaign.Campaign.open] starts a run, one
    [`GameSession`][osrlib.crawl.session.GameSession] in one adventure. Only one run can be open at a time.

    Send commands to the game. When play ends, [`close`][osrlib.crawl.campaign.Campaign.close] transfers
    the party, towns, and adventure progress back to the campaign. Save the campaign with
    [`save_campaign`][osrlib.persistence.save_campaign] after each change. Save the open game separately
    with [`save_game`][osrlib.persistence.save_game] to resume it later.

    Examples:
        ```python
        from osrlib.core.character import CHARACTER_CREATION_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import TownSpec
        from osrlib.crawl.campaign import Campaign
        from osrlib.crawl.commands import AdvanceTime, LeaveAdventure
        from osrlib.crawl.generation import generate_adventure
        from osrlib.crawl.party import Party
        from osrlib.crawl.party_generation import generate_party

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
        party = Party(members=list(rolled.characters))
        campaign = Campaign.start("The Salt Road", party, id="road-31")
        mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
        campaign.add_adventure(mines, key="mines")
        assert campaign.check_open("mines", seed=17) == ()
        game = campaign.open("mines", seed=17)
        for order in (AdvanceTime(n=3, unit="turn"), LeaveAdventure()):
            result = game.execute(order)
            assert result.accepted, result.rejections

        assert campaign.check_close(game) == ()
        campaign.close(game)
        run = campaign.runs[-1]
        print(run.key, run.outcome, run.closed_round)
        # mines left 180
        ```
    """

    model_config = ConfigDict(validate_assignment=True)

    id: str = Field(min_length=1, max_length=MAX_ID_LENGTH, frozen=True)
    """A permanent ID of 1 to 200 characters. Choose a different ID for each campaign so
    [`check_close`][osrlib.crawl.campaign.Campaign.check_close] can distinguish otherwise identical games.
    """
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    """The display name, 1 to 200 characters. You can rename the campaign without changing its ID."""
    ruleset: Ruleset
    """Rules for each game you open. Assign a new [`Ruleset`][osrlib.core.ruleset.Ruleset] between runs.
    Assignment while a run is open raises `ValueError` with `campaign.run.open` and leaves the rules unchanged.
    """
    party_state: PartyState
    """The [`PartyState`][osrlib.crawl.states.PartyState] at the start of the campaign or the last hand-off.
    During a run, read [`GameSession.party_state`][osrlib.crawl.session.GameSession.party_state] for current
    members, belongings, effects, and time.
    """
    from_party_state: bool = Field(default=False, frozen=True)
    """True if [`start`][osrlib.crawl.campaign.Campaign.start] copied a party from a hand-off. That party
    retains its starting hour even at round zero and can still need items for adventures outside this
    campaign. The value is fixed at creation.
    """
    setting_state: SettingState
    """Towns and map changes at the last hand-off. Look up hiring history in
    [`towns`][osrlib.crawl.states.SettingState.towns] by adventure key or, on a map, `<setting>:<town>`.
    Look up discoveries, piles, and shared flags in
    [`regions`][osrlib.crawl.states.SettingState.regions] by setting ID.
    """
    setting: Setting | None = Field(default=None, frozen=True, exclude_if=is_none)
    """The [`Setting`][osrlib.crawl.adventure.Setting] chosen at the start, or `None` without a map.
    You can't add or replace the setting later."""
    adventures: list[CampaignAdventure]
    """Entries in the order you added them. Read each
    [`CampaignAdventure.status`][osrlib.crawl.campaign.CampaignAdventure.status] to distinguish new,
    unfinished, and won adventures.
    """
    runs: list[CampaignRun]
    """One [`CampaignRun`][osrlib.crawl.campaign.CampaignRun] per successful opening, oldest first.
    Includes abandoned runs and the open run, if any. Empty until you open the first game.
    """

    def __setattr__(self, name: str, value: Any) -> None:
        """Guard the ruleset before assignment, so a refusal leaves it untouched."""
        if name == "ruleset" and self.open_run is not None:
            raise ValueError("campaign.run.open")
        super().__setattr__(name, value)

    @classmethod
    def start(
        cls,
        name: str,
        party: Party | PartyState,
        *,
        id: str,
        ruleset: Ruleset | None = None,
        setting: Setting | None = None,
    ) -> Self:
        """Start a campaign with new characters or a party from an earlier game.

        This method copies the party. A plain [`Party`][osrlib.crawl.party.Party] starts at round zero
        with the first adventure's starting hour. The fresh start rules of
        [`GameSession.new`][osrlib.crawl.session.GameSession.new] apply to IDs, equipment, and effects.
        To preserve the clock, ID counters, active effects, and items needed by unfinished adventures,
        pass the [`PartyState`][osrlib.crawl.states.PartyState] from a hand-off after settling any open trip.
        A new campaign starts with fresh town records and a fresh chart even on the same map.
        On a map, the party keeps its marching day and any rest it owes.

        Args:
            name: Display name of 1 to 200 characters.
            party: Characters in marching order or the `party_state` from
                [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] or
                [`load_party_state`][osrlib.persistence.load_party_state].
            id: Permanent ID of 1 to 200 characters. Your application must ensure it's unique among its campaigns.
            ruleset: Rules for all runs until you replace them. Defaults to [`Ruleset`][osrlib.core.ruleset.Ruleset]().
            setting: Optional [`Setting`][osrlib.crawl.adventure.Setting] for the whole campaign. The party
                starts in the first adventure's home town. Omit this to give each adventure a separate town.

        Returns:
            A campaign with no adventures or runs. Call
            [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure] to choose what to play.

        Raises:
            osrlib.errors.ContentValidationError: The setting failed validation.
            StartRefused: Check `rejections` for `session.start.party_invalid` (inspect the message for
                invalid party data), `session.start.party_fallen` (restore someone who fell), or
                `session.start.expedition_open` (finish the trip before handing off).
            ValueError: The name or ID is empty or too long, or the ruleset assigns companions
                to an absent referee.
        """
        if not isinstance(party, Party | PartyState):
            raise TypeError("a campaign needs a Party or PartyState")
        if setting is not None:
            validate_setting(setting)
        # Run the same checks as a standalone game. GameSession.new copies a PartyState
        # but modifies a plain Party in place. Discard the temporary adventure and town.
        starting = party.model_copy(deep=True) if isinstance(party, Party) else party
        game = GameSession.new(starting, _stand_in(), seed=0, ruleset=ruleset)
        if isinstance(party, Party):
            _refuse_unready(game.party_state, game.setting_state, None, None, continued=True)
        elif setting is not None and party.journey is not None:
            march = _previous_march(party.journey)
            if march is not None and march.day is not None and march.day.began > party.clock.rounds:
                raise StartRefused(
                    "the marching day began after the current round", [Rejection(code="session.start.party_invalid")]
                )
            game.party_state.journey = march
        return cls(
            id=id,
            name=name,
            ruleset=game.ruleset,
            party_state=game.party_state,
            from_party_state=isinstance(party, PartyState),
            setting=setting,
            setting_state=SettingState(),
            adventures=[],
            runs=[],
        )

    def add_adventure(self, adventure: Adventure, *, key: str, placement: AdventurePlacement | None = None) -> None:
        """Validate an adventure and add it to the campaign under a unique key.

        Pass the key to [`open`][osrlib.crawl.campaign.Campaign.open]. Adding the same adventure under
        another key gives it independent progress. Towns on a map are shared. A qualified ID such as
        `@tomb/relic` reserves the key `tomb` while the party, a town, or an adventure state holds it.
        Keys in [`PartyState.needed`][osrlib.crawl.states.PartyState.needed] and towns in
        [`PartyState.away`][osrlib.crawl.states.PartyState.away] also reserve their keys.

        On a map, you can add an adventure without a placement and call
        [`place_adventure`][osrlib.crawl.campaign.Campaign.place_adventure] before its first run.
        If the adventure bundles a different setting, supply a replacement placement now.
        A campaign without a map accepts only adventures without a setting or placement.

        Args:
            adventure: The [`Adventure`][osrlib.crawl.adventure.Adventure] to play. Placing it creates
                a copy with the campaign's map and the chosen placement. The original stays unchanged.
            key: A name of 1 to 40 lowercase ASCII letters, digits, hyphens, or underscores.
                Start with a letter or digit.
            placement: The [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] to use.
                Defaults to the bundled placement if the bundled setting matches the campaign's.

        Raises:
            ValueError: The key is malformed, already registered, or reserved by a qualified ID,
                `PartyState.needed`, or a town in `PartyState.away`. Also raised if the campaign has reached
                [`MAX_CAMPAIGN_ADVENTURES`][osrlib.persistence.MAX_CAMPAIGN_ADVENTURES] (100), you supply or bundle
                a placement without a campaign map, or a different bundled map has no replacement placement.
            osrlib.errors.ContentValidationError: The adventure or placement failed validation.
        """
        from osrlib.persistence import MAX_CAMPAIGN_ADVENTURES

        _check_key(key)
        if len(self.adventures) >= MAX_CAMPAIGN_ADVENTURES:
            raise ValueError(f"a campaign can have at most {MAX_CAMPAIGN_ADVENTURES} adventures")
        if any(entry.key == key for entry in self.adventures):
            raise ValueError(f"duplicate adventure key {key!r}")
        states = (entry.state for entry in self.adventures if entry.state is not None)
        if key in self.party_state.needed or key in _keys_named(
            self.party_state, *self.setting_state.towns.values(), *self.setting_state.regions.values(), *states
        ):
            raise ValueError(f"adventure key {key!r} is already in use")
        if adventure.setting is not None and placement is None:
            if self.setting is None:
                raise ValueError("to play this adventure, start the campaign with its bundled setting")
            if self.setting != adventure.setting:
                raise ValueError("the adventure bundles a different setting. To play it here, pass a placement")
            placement = adventure.placement
        if placement is None:
            validate_adventure(adventure, load_monsters(), load_equipment())
        else:
            adventure = self._placed_adventure(adventure, placement)
        self.adventures.append(CampaignAdventure(key=key, adventure=adventure, placement=placement, state=None))

    def _placed_adventure(self, adventure: Adventure, placement: AdventurePlacement) -> Adventure:
        """Build the same adventure document that a game on this map uses."""
        if self.setting is None:
            raise ValueError("placing an adventure requires a campaign with a setting")
        validate_placement(adventure, self.setting, placement)
        return adventure.model_copy(update={"setting": self.setting, "placement": placement})

    def place_adventure(self, key: str, placement: AdventurePlacement) -> None:
        """Set or change an adventure's placement before its first opening.

        Call this when [`check_open`][osrlib.crawl.campaign.Campaign.check_open] returns
        `campaign.adventure.unplaced` or to move an unplayed adventure. The first successful
        [`open`][osrlib.crawl.campaign.Campaign.open] fixes the placement even if you abandon that run.
        A failed placement leaves the previous entry unchanged.

        Args:
            key: The key you passed to [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure].
            placement: Its [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] on the map.

        Raises:
            ValueError: The campaign lacks a setting, the key is unknown, or this adventure has already opened.
            osrlib.errors.ContentValidationError: The adventure can't be played at this placement.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import AdventurePlacement, Setting, SettingTown, SitePlacement, TownSpec
            from osrlib.crawl.campaign import Campaign
            from osrlib.crawl.generation import generate_adventure
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party
            from osrlib.crawl.region import RegionSpec

            region = RegionSpec(rows=("PP",), legend={"P": "clear"})
            alder = SettingTown(id="alder", at="0101", town=TownSpec(name="Alder"))
            vale = Setting(id="vale", name="The Vale", region=region, towns=(alder,))
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
            campaign = Campaign.start("The Vale", Party(members=list(rolled.characters)), id="vale-1", setting=vale)
            mine = generate_adventure(name="Mine", town=TownSpec(name="Ford"), seed=11).adventure
            campaign.add_adventure(mine, key="mine")
            print(campaign.check_open("mine")[0].code)
            # campaign.adventure.unplaced
            site = AdventurePlacement(town="alder", dungeons={"dungeon": SitePlacement(at="0201")})
            campaign.place_adventure("mine", site)
            game = campaign.open("mine", seed=17)
            print(game.view("player").town_name, game.view("player").travel.chart.sites[0].at)
            # Alder 0201
            ```
        """
        if any(run.key == key for run in self.runs):
            raise ValueError("an adventure's placement is fixed after its first opening")
        for index, entry in enumerate(self.adventures):
            if entry.key == key:
                adventure = self._placed_adventure(entry.adventure, placement)
                self.adventures[index] = entry.model_copy(update={"adventure": adventure, "placement": placement})
                return
        raise ValueError(f"unknown adventure key {key!r}")

    @property
    def over(self) -> bool:
        """Return whether the party was still fallen at the last hand-off.

        True means the campaign has ended. You can read its history, but
        [`open`][osrlib.crawl.campaign.Campaign.open] refuses further play with `campaign.over`.
        While a game is open, check [`PlayerView.party_fallen`][osrlib.crawl.views.PlayerView.party_fallen]
        and attempt any rescue before closing. Characters who stayed in a town can go on with
        [`CarryOn`][osrlib.crawl.commands.CarryOn]. Winning an adventure alone never ends the campaign.
        """
        return bool(self.party_state.fallen)

    @property
    def open_run(self) -> CampaignRun | None:
        """Return the run awaiting a hand-off, or `None` between runs.

        The record remains open even after the game ends. Use its
        [`number`][osrlib.crawl.campaign.CampaignRun.number] and the campaign ID to find the matching
        game save. Call [`close`][osrlib.crawl.campaign.Campaign.close] with the ended game or
        [`abandon`][osrlib.crawl.campaign.Campaign.abandon] if you lost it.
        """
        return self.runs[-1] if self.runs and self.runs[-1].outcome is None else None

    def view(self, visibility: Visibility) -> CampaignView:
        """Return the run history and the party and chart as of the last hand-off.

        Players see an adventure as soon as you open it, even if you later abandon the run.
        While `run_open` is true, use [`GameSession.view`][osrlib.crawl.session.GameSession.view]
        for live play. Until you first [`close`][osrlib.crawl.campaign.Campaign.close] a run,
        the summary shows the starting party. If you started with a plain
        [`Party`][osrlib.crawl.party.Party], the hour is provisional until then.

        Both audiences see the same party summary and, on a map, the players'
        [`chart`][osrlib.crawl.views.CampaignView.chart]. A lost party's marker and discoveries appear
        where the party believes they are. Referees can read
        [`Campaign.party_state`][osrlib.crawl.campaign.Campaign.party_state] for hidden details.

        Args:
            visibility: [`Visibility.PLAYER`][osrlib.core.events.Visibility.PLAYER] for the adventures
                the party has opened or [`Visibility.REFEREE`][osrlib.core.events.Visibility.REFEREE]
                for all adventures and the opening digest of each run.

        Returns:
            A [`CampaignView`][osrlib.crawl.views.CampaignView] including any open run.

        Raises:
            ValueError: The visibility is unknown.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.events import Visibility
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import TownSpec
            from osrlib.crawl.campaign import Campaign
            from osrlib.crawl.generation import generate_adventure
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
            campaign = Campaign.start("The Salt Road", Party(members=list(rolled.characters)), id="road-31")
            mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
            campaign.add_adventure(mines, key="mines")
            assert not campaign.view(Visibility.PLAYER).adventures
            game = campaign.open("mines", seed=17)
            view = campaign.view(Visibility.PLAYER)
            print(view.runs[-1].adventure_name, view.run_open)
            # Salt Mines True
            ```
        """
        visibility = Visibility(visibility)
        referee = visibility is Visibility.REFEREE
        opened = {run.key for run in self.runs}
        journey = self.party_state.journey if self.setting_state.regions else None
        chart = None
        if self.setting is not None:
            region = self.setting_state.regions.get(self.setting.id, RegionState())
            chart = _chart_view(self.setting, region, journey, {})
            # As in the travel view, two drawings of the same hex must share no route objects.
            chart = ChartView.model_validate_json(chart.model_dump_json())
        adventures = {
            entry.key: CampaignAdventureView(key=entry.key, name=entry.adventure.name, status=entry.status)
            for entry in self.adventures
            if referee or entry.key in opened
        }
        return CampaignView(
            id=self.id,
            name=self.name,
            party=self.party_state.view(ruleset=self.ruleset),
            adventures=tuple(adventures.values()),
            runs=tuple(
                CampaignRunView(
                    number=run.number,
                    key=run.key,
                    adventure_name=adventures[run.key].name,
                    opened_round=run.opened_round,
                    closed_round=run.closed_round,
                    outcome=run.outcome,
                    opening_digest=run.opening_digest if referee else None,
                )
                for run in self.runs
            ),
            run_open=self.open_run is not None,
            over=self.over,
            chart=chart,
            at=None if journey is None else _journey._believed_at(journey),
            town_id=None if journey is None else journey.town,
        )

    def _prepare(self, key: str, seed: int, player_handle_key: bytes | None) -> GameSession:
        """Build the proposed game on copies so only `open` changes the history."""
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
        elif self.setting is not None and entry.placement is None:
            problems.append(Rejection(code="campaign.adventure.unplaced", params={"key": key}))
        if problems:
            raise StartRefused(", ".join(problem.code for problem in problems), problems)
        assert entry is not None
        party = self.party_state
        if not self.setting_state.towns:
            if not self.from_party_state:
                party = party.model_copy(update={"start_hour": entry.adventure.start_hour})
            elif party.journey is not None and self.setting is not None and entry.placement is not None:
                home = self.setting.town(entry.placement.town)
                journey = party.journey.model_copy(update={"setting": self.setting.id, "at": home.at, "town": home.id})
                party = party.model_copy(update={"journey": journey})
        return GameSession.new(
            party,
            entry.adventure,
            key=key,
            seed=seed,
            ruleset=self.ruleset,
            setting=self.setting,
            placement=entry.placement,
            setting_state=self.setting_state,
            player_handle_key=player_handle_key,
            adventure_state=entry.state,
        )

    def check_open(self, key: str, *, seed: int = 0, player_handle_key: bytes | None = None) -> tuple[Rejection, ...]:
        """Check whether you can open an adventure without starting a run or changing the campaign.

        Pass the same arguments you intend to use with [`open`][osrlib.crawl.campaign.Campaign.open].
        Read each [`Rejection`][osrlib.core.validation.Rejection] by `code` and `params`.

        - `campaign.over` means the party fell. Start a new campaign with new characters.
        - `campaign.run.open` identifies the outstanding run in `params["run"]`. Resume it or close it
          if play has ended. Abandon it only if you lost the game.
        - `campaign.run.limit` means the history has reached `params["limit"]` runs, including abandoned
          runs. You can still read the campaign.
        - `campaign.adventure.unknown` means the key is malformed or unregistered. Check the spelling
          of the supplied string in `params["key"]` against [`adventures`][osrlib.crawl.campaign.Campaign.adventures].
        - `campaign.adventure.unplaced` means you need to call
          [`place_adventure`][osrlib.crawl.campaign.Campaign.place_adventure] with `params["key"]` first.

        If the campaign checks pass, the game can still refuse the start. The same limits apply as in
        [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new].

        - `session.start.adventure_invalid` means the adventure failed authoring checks.
          Call [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] for details.
        - `session.start.setting_invalid` or `session.start.placement_invalid` means the map or the adventure
          on it failed validation. Run [`validate_setting`][osrlib.crawl.adventure.validate_setting]
          and [`validate_placement`][osrlib.crawl.adventure.validate_placement] for details.
        - `session.start.wrong_setting` means the saved journey or region doesn't fit the map.
          Restore a matching campaign save.
        - `session.start.party_invalid` means the party or towns failed validation. Inspect the
          [`StartRefused`][osrlib.errors.StartRefused] message from `open` for the invalid data or limit.
        - `session.start.party_fallen` means nobody stands or the party still needs a rescue.
          Rescue someone or use [`CarryOn`][osrlib.crawl.commands.CarryOn] in the original game before hand-off.
        - `session.start.expedition_open` means the trip can't continue with the saved party and map.
          Restore a save with the same map and region as the open trip.
        - `session.start.key_in_use` means the party or towns already use the key in `params["key"]`.
          Add the adventure under a different key.
        - `session.start.adventure_state_invalid` means the saved
          [`state`][osrlib.crawl.campaign.CampaignAdventure.state] failed validation. Restore a valid campaign.
        - `session.start.wrong_adventure` or `session.start.wrong_party` means the saved progress conflicts with
          the adventure or party. Check the original adventure and the party's clock, IDs, and effects.

        Args:
            key: The key you supplied to [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure].
            seed: Proposed master seed, from 0 through `2**128 - 1`. Defaults to 0 for a preview.
            player_handle_key: Optional server key of at least 32 bytes for opaque feature handles.

        Returns:
            An empty tuple if you can open the adventure, otherwise the reasons for refusal.

        Raises:
            ValueError: The seed is out of range, the handle key is too short, or the ruleset assigns
                companions to an absent referee.
        """
        try:
            self._prepare(key, seed, player_handle_key)
        except StartRefused as error:
            return error.rejections
        return ()

    def open(self, key: str, *, seed: int, player_handle_key: bytes | None = None) -> GameSession:
        """Start a game and append a numbered run to the history.

        Opening a run fixes this adventure's placement. The game copies the party and setting state.
        Without a map, each run starts in the adventure's town. On a map, the first run starts in
        its home town. Later runs start where the party stopped, with any trip still open.
        Switching adventures takes no time. Travel to the next town or dungeon during play.
        Register listeners on the new game before playing.

        If the entry has a [`state`][osrlib.crawl.campaign.CampaignAdventure.state] from an earlier hand-off,
        the game copies it and starts in `returning`. Send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]
        first so listeners can respond to events the party missed. The party can visit a won adventure but
        can't win it again. To start over, add the adventure under another key.

        Save the campaign with [`save_campaign`][osrlib.persistence.save_campaign] immediately and
        the game with [`save_game`][osrlib.persistence.save_game] as play progresses.

        Args:
            key: The adventure key you supplied to [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure].
            seed: Master seed for this run's random streams, from 0 through `2**128 - 1`.
            player_handle_key: Server key of at least 32 bytes for opaque feature handles.
                By default the game derives handles from the seed. For network play, supply a
                fresh seed and a separate random key for each run.

        Returns:
            The [`GameSession`][osrlib.crawl.session.GameSession] to play. Pass it to
            [`close`][osrlib.crawl.campaign.Campaign.close] when play ends.

        Raises:
            StartRefused: The campaign or game refused the start. No run was added.
                [`check_open`][osrlib.crawl.campaign.Campaign.check_open] lists the codes in
                [`StartRefused.rejections`][osrlib.errors.StartRefused.rejections] and how to respond.
            ValueError: The seed is out of range, the handle key is too short, or the ruleset assigns
                companions to an absent referee.
        """
        game = self._prepare(key, seed, player_handle_key)
        number = len(self.runs) + 1
        assert game.opening is not None
        game.opening.update(campaign_id=self.id, run_number=number)
        self.runs.append(
            CampaignRun(number=number, key=key, opened_round=game.clock.rounds, opening_digest=_digest(game.opening))
        )
        return game

    def check_close(self, session: GameSession) -> tuple[Rejection, ...]:
        """Check that a game belongs to the open run and is ready for hand-off without changing either.

        - `campaign.run.mismatch` means there's no open run or the game doesn't match it. Check the
          campaign ID and run number in [`GameSession.opening`][osrlib.crawl.session.GameSession.opening].
          Load the matching save. A closed or abandoned run can't accept a later save.
        - `session.hand_off.still_playing` includes the current mode in `params["mode"]`. Continue play
          or send [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in town or on the road. In
          `returning`, execute [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] first.
        - `session.hand_off.reserved_id` identifies a local ID in the reserved form `@<key>/<id>`
          in `params["id"]`. That game can't be handed off.
        - `campaign.party.can_carry_on` means the party fell but someone in town can continue.
          Each eligible town has one refusal. On a map, `params["town"]` gives its ID.
          Its `params["characters"]` lists the IDs of those
          who can return as standing player characters. Send [`CarryOn`][osrlib.crawl.commands.CarryOn]
          with one or more IDs from a single group and check again.

        The game must match the opening digest, adventure and key, setting, placement, seed, and ruleset.
        The game must include all previous towns and can add towns on the map. The clock must be
        at or after the opening round. Once those checks pass,
        [`GameSession.check_hand_off`][osrlib.crawl.session.GameSession.check_hand_off] checks the ending.
        Only then does the game check who can carry on after the time away.

        Args:
            session: The game from [`open`][osrlib.crawl.campaign.Campaign.open] or its restored copy
                from [`load_game`][osrlib.persistence.load_game].

        Returns:
            An empty tuple if [`close`][osrlib.crawl.campaign.Campaign.close] can proceed, otherwise
            the reasons for refusal.
        """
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
            or session.ruleset != self.ruleset
            or session.clock.rounds < run.opened_round
            or not self._matches_run(session, run.key)
        ):
            return (Rejection(code="campaign.run.mismatch"),)
        if rejections := session.check_hand_off():
            return rejections
        if session.party_state.fallen:
            return _carry_on_options(session)
        return ()

    def _matches_run(self, game: GameSession, key: str) -> bool:
        """Compare the documents in play and the towns and region the run can have changed."""
        entry = next((entry for entry in self.adventures if entry.key == key), None)
        if (
            entry is None
            or game.adventure != entry.adventure
            or game.adventure.setting != self.setting
            or game.adventure.placement != entry.placement
        ):
            return False
        before, after = self.setting_state, game.setting_state
        if self.setting is None:
            return (
                game.party_state.journey is None
                and not after.regions
                and after.towns.keys() == before.towns.keys() | {key}
            )
        if (
            game.mode is SessionMode.LEFT
            and game.dungeon_state.location.kind == "wilderness"
            and game.party_state.expedition is None
        ):
            return False
        played = {entry.key for entry in self.adventures if entry.state is not None} | {key}
        return (
            before.towns.keys() <= after.towns.keys()
            and not _journey._session_place_problems(game)
            and self._map_problem(after, game.party_state, played) is None
        )

    def _map_problem(self, state: SettingState, party: PartyState, played: set[str]) -> str | None:
        """Check every town and known entrance against the map and the adventures played there."""
        setting, journey = self.setting, party.journey
        if setting is None or journey is None or journey.setting != setting.id or state.regions.keys() != {setting.id}:
            return "the journey or region doesn't match the campaign setting"
        region = state.regions[setting.id]
        towns = {_journey._town_key(setting.id, town.id) for town in setting.towns}
        if not state.towns.keys() <= towns or region.sites.keys() != played:
            return "the towns or chart don't match the adventures played"
        if not self.from_party_state and any(record.town not in state.towns for record in party.away):
            return "a party member stayed in an unknown town"
        # Index by both names. Two adventures can each have a dungeon called "mine".
        expected = {}
        required = set()
        for entry in self.adventures:
            if entry.key not in played:
                continue
            placement = entry.placement
            if placement is None or _journey._town_key(setting.id, placement.town) not in state.towns:
                return f"adventure {entry.key!r} has no recorded home town"
            for dungeon in entry.adventure.dungeons:
                if site := placement.dungeons.get(dungeon.id):
                    expected[entry.key, dungeon.id] = site.at
                    if site.charted and site.shown_when is None:
                        required.add((entry.key, dungeon.id))
        for record in (region, *journey.notes):
            for key, sites in record.sites.items():
                if key not in played:
                    return f"the chart names an unplayed adventure {key!r}"
                for site in sites:
                    pair = key, site.dungeon_id
                    if expected.pop(pair, None) != site.at or (isinstance(record, ChartNote) and record.at != site.at):
                        return f"adventure {key!r} has an invalid chart entry for dungeon {site.dungeon_id!r}"
                    required.discard(pair)
        if required:
            key, dungeon_id = min(required)
            return f"adventure {key!r} is missing the chart entry for dungeon {dungeon_id!r}"
        return None

    def close(self, session: GameSession) -> None:
        """Record the outcome and transfer the party, setting state, and adventure progress to the campaign.

        Leaving on the road preserves the open trip for the next run. A win settles the trip even
        on the road or underground. The next game outside town opens a new trip.

        Call this in `victory`, `left`, or `game_over`. Finish any rescue first. If the party fell and somebody
        who stayed in a town can go on, send [`CarryOn`][osrlib.crawl.commands.CarryOn] first. If the party is
        still fallen at hand-off, [`over`][osrlib.crawl.campaign.Campaign.over] becomes true.
        The game stays unchanged. Save the updated campaign with
        [`save_campaign`][osrlib.persistence.save_campaign] before discarding the game.
        Retain a [`game save`][osrlib.persistence.save_game] if you need the logs or want to replay it.

        Args:
            session: The ended game from [`open`][osrlib.crawl.campaign.Campaign.open] or
                [`load_game`][osrlib.persistence.load_game] for the current run.

        Raises:
            ValueError: The game doesn't match the open run or can't be handed off, or somebody can still carry on.
                The campaign stays unchanged. Call [`check_close`][osrlib.crawl.campaign.Campaign.check_close]
                for the refusal codes and their parameters.
        """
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
        """Give up a lost game and record its run as `"abandoned"`.

        Use this only when you can't recover the open game's save. The party, clock, towns, chart,
        shared flags, and adventure progress stay as they were before the run. The run stays in the
        history, so the adventure's placement remains fixed. Even if you
        later find the save, [`close`][osrlib.crawl.campaign.Campaign.close] will refuse it.
        Save the campaign with [`save_campaign`][osrlib.persistence.save_campaign] before opening a
        replacement game.

        Raises:
            ValueError: `campaign.run.mismatch` if [`open_run`][osrlib.crawl.campaign.Campaign.open_run]
                is `None`. There's no run to abandon.
        """
        run = self.open_run
        if run is None:
            raise ValueError("campaign.run.mismatch")
        self.runs[-1] = run.model_copy(update={"closed_round": run.opened_round, "outcome": "abandoned"})

    def _check_history(self) -> None:
        """Check the run sequence and match each town and state to the runs that produced it."""
        states = {entry.key: entry.state for entry in self.adventures}
        if len(states) != len(self.adventures):
            raise ValueError("duplicate adventure key")
        for entry in self.adventures:
            if entry.placement != entry.adventure.placement or (
                entry.placement is not None and entry.adventure.setting != self.setting
            ):
                raise ValueError(f"the adventure {entry.key!r} doesn't match the campaign map")
        # A death after victory or departure still records the fall without changing the terminal mode.
        if self.over and (not self.runs or self.runs[-1].outcome in (None, "abandoned")):
            raise ValueError("a fallen party needs a final hand-off")

        clock = self.party_state.clock.rounds
        expected_round = 0
        if self.from_party_state:
            expected_round = self.runs[0].opened_round if self.runs else clock
        first: dict[str, int] = {}
        last: dict[str, int] = {}
        latest = None
        unplaced = {entry.key for entry in self.adventures if entry.placement is None}
        won: set[str] = set()
        for number, run in enumerate(self.runs, 1):
            if self.setting is not None and run.key in unplaced:
                raise ValueError(f"run {number} has no placement")
            if run.number != number or run.key not in states or run.opened_round != expected_round:
                raise ValueError(f"run {number} has the wrong number, key or opening round")
            if run.outcome is None:
                if run.closed_round is not None or number != len(self.runs):
                    raise ValueError("only the last run can be open, with no closing round")
                continue
            if run.closed_round is None or not run.opened_round <= run.closed_round <= clock:
                raise ValueError(f"run {number} has an invalid closing round")
            expected_round = run.closed_round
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
            latest = run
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

        if clock != expected_round:
            raise ValueError("the party's clock disagrees with the run history")
        journey = self.party_state.journey
        if self.setting is None or latest is None:
            if self.setting_state.towns.keys() != last.keys() or self.setting_state.regions:
                raise ValueError("the towns or map don't match the adventures played")
            if journey is not None and (
                self.setting is None
                or not self.from_party_state
                or journey != _previous_march(journey)
                or (journey.day is not None and journey.day.began > clock)
            ):
                raise ValueError("only a previous party's marching day can precede the first hand-off on a map")
        else:
            if problem := self._map_problem(self.setting_state, self.party_state, set(last)):
                raise ValueError(problem)
            current = states[latest.key]
            if journey is None or current is None or current.dungeon.location.town_id != journey.town:
                raise ValueError("the journey doesn't match the last hand-off")
            if journey.entered is not None and (journey.town is not None or latest.outcome == "left"):
                raise ValueError("only a win or fall underground can leave a dungeon entrance on the journey")
        on_trip = journey is not None and journey.town is None and latest is not None and latest.outcome == "left"
        if (self.party_state.expedition is not None) != on_trip:
            raise ValueError("the open expedition disagrees with the run history")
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
            location = state.dungeon.location
            if self.setting is None:
                if location.kind != "town" or location.town_id is not None:
                    raise ValueError(f"the party hasn't left the dungeon in {key!r}")
            elif location.kind == "town":
                if (
                    location.town_id is None
                    or _journey._town_key(self.setting.id, location.town_id) not in self.setting_state.towns
                ):
                    raise ValueError(f"the party left {key!r} in an unknown town")
            elif location.kind != "wilderness":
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
