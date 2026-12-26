"""Hiring retainers in town.

A retainer is an NPC a player character hires to join the party. The OSE SRD's Retainers page has the referee
play the applicants and roll their answers. The engine handles both steps for you.

1. [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] spends a day looking for applicants.
   Read [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants] for their asking terms and
   [`PlayerView.town_offer_rejections`][osrlib.crawl.views.PlayerView.town_offer_rejections] for reasons a
   character can't make an offer.
2. [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] makes an offer on behalf of a character. The engine calls
   [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] to determine the answer. If the applicant
   accepts, they join the party with a [`RetainerRecord`][osrlib.crawl.party.RetainerRecord].

For the referee, [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring] returns a fresh,
read-only [`HiringState`][osrlib.crawl.hiring.HiringState] each time you read it. It combines each employer's
reputation with the town's applicants, ill will, and list of named candidates who have left.

The SRD leaves four matters to the referee, and osrlib rules on each one: how many applicants a search finds and who
they are, what an applicant asks, how the terms of an offer change the roll, and what gives a character a bad
reputation. [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) records the rulings.

Typical usage:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Inventory
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import OfferRetainer, SeekRetainers
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

hild = Character(
    name="Hild",
    class_id="fighter",
    race="human",
    level=2,
    xp=2000,
    scores={ability: 12 for ability in AbilityScore},
    alignment=Alignment.LAWFUL,
    max_hp=12,
    current_hp=12,
    inventory=Inventory(purse=CoinPurse(gp=50)),
)
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hild]), adventure, seed=17)

# A day's search. The applicants are in the player view, with what each one asks.
session.execute(SeekRetainers())
applicants = session.view(Visibility.PLAYER).town_applicants
print([(found.id, found.name, found.class_id, found.level, found.wage_cp_per_day) for found in applicants])
# [('applicant-0001', 'Nils', 'fighter', 2, 200), ('applicant-0002', 'Gisela', 'cleric', 2, 200)]

# Hild offers the first one twice the fee they ask, and the half share of treasure they ask.
offer = OfferRetainer(
    character_id="character-0001", applicant_id="applicant-0001", wage_cp_per_day=400, treasure_share_pct=50
)
result = session.execute(offer)
print([event.code for event in result.events if event.visibility is Visibility.PLAYER])
# ['town.hiring.offer_accepted', 'session.member.added', 'town.hiring.hired']
print([(member.name, session.party.kind_of(member.id).value) for member in session.party.members])
# [('Hild', 'player_character'), ('Nils', 'retainer')]
```
"""

from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, Annotated

from pydantic import ConfigDict, Field, model_validator

from osrlib.core.character import Character
from osrlib.core.events import Event
from osrlib.core.frozen import _Model
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.adventure import _MAX_APPLICANTS, MAX_ID_LENGTH
from osrlib.crawl.events import ReputationChangedEvent
from osrlib.errors import ContentValidationError

if TYPE_CHECKING:
    from osrlib.crawl.states import TownState

__all__ = [
    "Applicant",
    "HiringState",
    "MetCandidate",
]

_WORST_REPUTATION = -2
"""The lowest a character's reputation goes, the larger of the two penalties the SRD allows for "a bad reputation"."""


class Applicant(_Model):
    """A person for hire in town: a whole character, and the terms they ask.

    A [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] puts applicants in
    [`HiringState.applicants`][osrlib.crawl.hiring.HiringState.applicants], and an
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] names one by `id`. The players see an applicant's name,
    class, level, and asking terms in
    [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants], and never the rest of the sheet:
    the ability scores, hit points, and gear are the referee's until the applicant joins the party.

    A randomly generated applicant leaves at the next search. A named applicant from
    [`TownRetainers.candidates`][osrlib.crawl.adventure.TownRetainers.candidates] stays until hired or until they
    leave with ill will. On a setting's map, one whom only another adventure names leaves the list when the party starts
    this one, and the town keeps a [`MetCandidate`][osrlib.crawl.hiring.MetCandidate] for them.

    Examples:
        ```python
        from osrlib.core.npc import generate_npc_adventurer
        from osrlib.core.retainers import HIRING_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.crawl.hiring import Applicant

        stream = RngStreams(master_seed=3).get(HIRING_STREAM)
        sword_for_hire = generate_npc_adventurer("fighter", 2, stream=stream, name="Wulf")
        applicant = Applicant(id="applicant-0001", character=sword_for_hire, wage_cp_per_day=200, treasure_share_pct=50)
        print(applicant.character.name, applicant.character.level, applicant.refused)
        # Wulf 2 ()
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The applicant's id, like `"applicant-0001"`, which
    [`OfferRetainer.applicant_id`][osrlib.crawl.commands.OfferRetainer.applicant_id] names. The session's
    [`IdAllocator`][osrlib.core.monsters.IdAllocator] counts the ids up and never gives one out twice, so an id from
    an earlier search never comes to mean somebody else. An applicant who is hired gets a new `character-NNNN` id as
    a party member."""
    character: Character
    """The applicant's sheet: class, level, ability scores, hit points, spells, and the gear they come with. The
    character has no id until they join the party. Read the name, the class, and the level from here."""
    wage_cp_per_day: int = Field(ge=0, le=100_000_000)
    """The daily fee the applicant asks, in copper pieces. A rolled applicant asks 100 for each level, which is 1 gp
    a day at 1st level, the SRD's example of a standard rate. A named normal human, at level 0, asks 50 unless the
    adventure sets their fee."""
    treasure_share_pct: int = Field(ge=0, le=100)
    """The share of treasure the applicant asks, as a percentage of a player character's share. A rolled applicant
    asks 50, the half share of the SRD's standard rate."""
    candidate_id: str | None = None
    """The [`RetainerCandidate.id`][osrlib.crawl.adventure.RetainerCandidate.id] of the named candidate this
    applicant is, or `None` for an applicant the session rolled. The players never see it."""
    refused: tuple[str, ...] = ()
    """The ids of the party members whose offer this applicant has refused, in the order they were refused. The
    applicant accepts no further offer from any of them, and can still accept one from another character."""

    @model_validator(mode="after")
    def _character_can_join(self) -> Applicant:
        # An applicant who accepts an offer joins the party as they are, so the sheet is held to what `AddMember`
        # asks of a character: no id, no effects, and nothing with an instance id, which only a session assigns.
        character = self.character
        if character.id is not None:
            raise ValueError(
                f"an applicant's character has no id until they join the party, and this has {character.id!r}"
            )
        if character.conditions or character.stat_modifiers:
            raise ValueError("an applicant's character can't be under an effect")
        inventory = character.inventory
        if inventory.valuables or any(isinstance(held, MagicItemInstance) for held in inventory.all_instances()):
            raise ValueError("an applicant's character carries mundane gear and coins only")
        return self


class MetCandidate(_Model):
    """A named candidate that a town no longer has on offer, because the adventure in play doesn't name them.

    Several adventures on a map can share a town, and each names its own people for hire there. When the party plays
    another adventure, osrlib keeps this much of each candidate it has met. If the party returns to the candidate's
    adventure and searches again, it finds them under the same applicant ID, and they still refuse the same members.
    """

    model_config = ConfigDict(frozen=True)

    candidate_id: str = Field(min_length=1)
    """The candidate's ID, as in [`Applicant.candidate_id`][osrlib.crawl.hiring.Applicant.candidate_id]."""
    applicant_id: str = Field(min_length=1)
    """The [`Applicant.id`][osrlib.crawl.hiring.Applicant.id] they had."""
    refused: tuple[str, ...] = ()
    """The IDs of the party members whose offers they have refused."""


class HiringState(_Model):
    """A frozen record of the town's applicants, ill will, and departed candidates, plus employer reputations.

    [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring] combines
    [`PartyState.reputation`][osrlib.crawl.states.PartyState.reputation] with hiring information from
    [`TownState`][osrlib.crawl.states.TownState]. Read it again after a command to see the latest values.
    Its lists and dictionary reject edits. [`RefereeView.hiring`][osrlib.crawl.views.RefereeView.hiring]
    contains an independent copy with ordinary lists and a dictionary.

    Assigning to a field raises `pydantic.ValidationError`. Construction also fails validation if two applicants
    share an ID or a reputation is outside the range -2 to -1. Omit the entry for an employer with no penalty.

    Examples:
        ```python
        from osrlib.crawl.hiring import HiringState

        state = HiringState(reputation={"character-0002": -1})
        print(state.reputation_of("character-0002"), state.reputation_of("character-0001"), state.is_empty)
        # -1 0 False
        ```
    """

    model_config = ConfigDict(frozen=True)

    applicants: list[Applicant] = Field(default_factory=list)
    """The people the party can make an offer to now, in the order the player view lists them: the adventure's named
    candidates first, then the applicants the last search rolled. Empty until the party's first
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers]. No two applicants share an id."""
    reputation: dict[str, Annotated[int, Field(ge=-2, le=-1)]] = Field(default_factory=dict)
    """Each character's bad reputation as an employer, keyed by member id: -1 or -2. A character with no entry has
    none. The value is the penalty to the hiring roll of every offer the character makes, which the SRD allows "if
    the hiring PC has a bad reputation". The session lowers it by 1, to -2 at worst, when a retainer of the
    character leaves with pay still owed: one who deserts, quits after
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], or is let go with a
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. A referee's
    [`SetReputation`][osrlib.crawl.commands.SetReputation] sets it. The session removes the entry when the
    member leaves the party. Read one with
    [`reputation_of`][osrlib.crawl.hiring.HiringState.reputation_of]."""
    ill_will: bool = False
    """Whether an applicant in this town has answered an offer with ill will. While it's true, every hiring roll
    in the town has a penalty of 1, which the SRD gives "further hiring reaction rolls made in the same settlement
    or area". A second applicant's ill will adds nothing. An adventure has one town, so the session keeps one
    value. A referee's [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill] sets and clears it."""
    departed_candidates: list[str] = Field(default_factory=list)
    """The [`RetainerCandidate.id`][osrlib.crawl.adventure.RetainerCandidate.id] of each named candidate who is no
    longer for hire, because the party hired them or because they left with ill will. A search doesn't bring them
    back."""

    @model_validator(mode="after")
    def _applicant_ids_are_unique(self) -> HiringState:
        _refuse_shared_applicant_ids(self.applicants)
        return self

    @property
    def is_empty(self) -> bool:
        """Whether all collections are empty and the town has no ill will.

        When true, [`RefereeView`][osrlib.crawl.views.RefereeView] omits `hiring` from its JSON dump.
        """
        return not (self.applicants or self.reputation or self.ill_will or self.departed_candidates)

    def applicant(self, applicant_id: str) -> Applicant | None:
        """Return the applicant with `applicant_id`, or `None` when nobody for hire has that id.

        Args:
            applicant_id: The applicant's id, such as `"applicant-0001"`.

        Returns:
            The [`Applicant`][osrlib.crawl.hiring.Applicant], or `None` for an id that names nobody in
                `applicants`, such as an applicant who was hired or who left at the last search.
        """
        return next((applicant for applicant in self.applicants if applicant.id == applicant_id), None)

    def reputation_of(self, character_id: str) -> int:
        """Return a character's reputation as an employer: 0, or the penalty of -1 or -2 a bad one gives.

        Args:
            character_id: The member's id, such as `"character-0001"`.

        Returns:
            The modifier the character's reputation gives each hiring roll: 0 for a character with no bad
                reputation, which includes an id that names nobody.
        """
        return self.reputation.get(character_id, 0)


def _refuse_shared_applicant_ids(applicants: Sequence[Applicant]) -> None:
    """Reject duplicate applicant IDs in both the town and the hiring record."""
    if len({applicant.id for applicant in applicants}) != len(applicants):
        raise ValueError("two applicants share an id")


# ---------------------------------------------------------------------------- the session's hooks


def _refuse_oversized_hiring(applicants: Sequence[Applicant]) -> None:
    """Raise `ContentValidationError` for more applicants than a town can have, or an applicant id that's too long.

    [`load_game`][osrlib.persistence.load_game] checks each town separately. The player view
    evaluates every pair of a party member and an applicant, so both counts need limits.
    """
    if len(applicants) > _MAX_APPLICANTS:
        raise ContentValidationError(
            f"the save has {len(applicants)} applicants for hire, and a town has at most {_MAX_APPLICANTS}"
        )
    problems = [
        f"applicant {index}'s id is {len(applicant.id)} characters long, and an id has at most"
        f" {MAX_ID_LENGTH}: it starts with {applicant.id[:40]!r}"
        for index, applicant in enumerate(applicants)
        if len(applicant.id) > MAX_ID_LENGTH
    ]
    if problems:
        raise ContentValidationError("the save has applicant ids that are too long:\n" + "\n".join(problems))


def _forget_refusals(session, member_id: str) -> list[str]:
    """Make every applicant in every town forget that they turned a former member down, and return their ids."""
    forgot: list[str] = []
    for town in session.setting_state.towns.values():
        forgot.extend(applicant.id for applicant in town.applicants if member_id in applicant.refused)
        forgot.extend(met.applicant_id for met in town.met_candidates if member_id in met.refused)
        _change_refusals(town, lambda _, refused: tuple(other for other in refused if other != member_id))
    return forgot


def _remember_refusals(session, member_id: str, applicant_ids: Collection[str]) -> None:
    """Undo `_forget_refusals` for a member who comes back, for the applicants a town still remembers."""
    for town in session.setting_state.towns.values():
        _change_refusals(
            town, lambda applicant_id, refused: (*refused, member_id) if applicant_id in applicant_ids else refused
        )


def _change_refusals(town: TownState, change: Callable[[str, tuple[str, ...]], tuple[str, ...]]) -> None:
    """Give each applicant and each met candidate the refusals that `change` returns for their id and their own."""
    applicants = [(one, change(one.id, one.refused)) for one in town.applicants]
    if any(one.refused != refused for one, refused in applicants):
        town.applicants = [one.model_copy(update={"refused": refused}) for one, refused in applicants]
    met = [(one, change(one.applicant_id, one.refused)) for one in town.met_candidates]
    if any(one.refused != refused for one, refused in met):
        town.met_candidates = [one.model_copy(update={"refused": refused}) for one, refused in met]


def _set_reputation(session, character_id: str, reputation: int) -> list[Event]:
    """Set an employer's reputation (-2 to 0) and return an event only if it changed."""
    reputations: dict[str, int] = session.party_state.reputation
    previous = reputations.get(character_id, 0)
    if reputation == previous:
        return []
    if reputation:
        reputations[character_id] = reputation
    else:
        reputations.pop(character_id, None)
    return [ReputationChangedEvent(character_id=character_id, reputation=reputation, previous_reputation=previous)]


def _lower_reputation(session, character_id: str) -> list[Event]:
    """Take 1 from a member's reputation for a retainer who left them unpaid, to the floor of -2.

    A departure that lets a retainer go with pay still owed calls this once for that retainer and adds the events
    to its own: a desertion, in `_peril._leave`, and a quit after `SettleRetainers` or a `DismissRetainer`, in
    `_pay._let_go`. The public docstrings that say what changes a reputation list each caller, so a new one adds
    itself to them: `SetReputation`, `ReputationChangedEvent`, `MemberView.reputation`, and
    `HiringState.reputation`. It returns a `ReputationChangedEvent`, or nothing for a character already at -2. The
    caller has checked that `character_id` names a party member.
    """
    lowered = max(_WORST_REPUTATION, session.party_state.reputation.get(character_id, 0) - 1)
    return _set_reputation(session, character_id, lowered)
