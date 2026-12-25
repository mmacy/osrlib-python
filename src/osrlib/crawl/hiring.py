"""Hiring retainers in town: the applicants a search finds, the offer a character makes, and what the town remembers.

A retainer is an NPC whom a player character hires to come on adventures. The OSE SRD's Retainers page has the
referee play the applicants and roll their answers, and a session uses this module to do both with no referee.

The party hires in two steps, both in town:

1. [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] spends a day looking and fills the session's pool of
   applicants. Each one is an [`Applicant`][osrlib.crawl.hiring.Applicant]: a whole character, with the daily fee
   and the share of treasure they ask.
2. [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] has one character make one applicant an offer. The session
   rolls the applicant's answer with [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction]. An
   applicant who accepts joins the party as that character's retainer, with a
   [`RetainerRecord`][osrlib.crawl.party.RetainerRecord].

[`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring] shows the state of hiring as a
[`HiringState`][osrlib.crawl.hiring.HiringState]: the applicants, each character's reputation as an
employer, and whether an applicant in the town has answered an offer with ill will. You can read it and not change it.
The session keeps the reputations in its [`PartyState`][osrlib.crawl.states.PartyState], because they follow the
employer, and the rest in the [`TownState`][osrlib.crawl.states.TownState] of the town. A save contains the hiring
state once it has anything in it.

You don't call anything here yourself. Execute the two commands, and read the applicants and the reasons an offer
would be refused from the player view:
[`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants] and
[`PlayerView.town_offer_rejections`][osrlib.crawl.views.PlayerView.town_offer_rejections]. The models are here so
that a referee's screen and a save can show the whole state.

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

from collections.abc import Sequence
from typing import Annotated

from pydantic import ConfigDict, Field, model_validator

from osrlib.core.character import Character
from osrlib.core.events import Event
from osrlib.core.frozen import _Model
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.adventure import _MAX_APPLICANTS, MAX_ID_LENGTH
from osrlib.crawl.events import ReputationChangedEvent
from osrlib.errors import ContentValidationError

__all__ = [
    "Applicant",
    "HiringState",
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

    An applicant is either one the session rolled or one the adventure named. A rolled applicant leaves at the
    party's next search. A named one, from
    [`TownRetainers.candidates`][osrlib.crawl.adventure.TownRetainers.candidates], stays until hired.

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


class HiringState(_Model):
    """What a session remembers about hiring: the applicants in town, reputations, and ill will.

    Read it from [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring], or from
    [`RefereeView.hiring`][osrlib.crawl.views.RefereeView.hiring]. It's frozen, because it only shows the state. The
    session keeps the reputations in [`PartyState.reputation`][osrlib.crawl.states.PartyState.reputation] and the rest
    in the town's [`TownState`][osrlib.crawl.states.TownState], and the commands write those. A save contains the state
    under `hiring` once anything in it differs from an empty state, so a game that never looks for retainers saves
    as it did before osrlib had them.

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
        """Whether nothing has happened yet that the state records, which is when a save leaves it out."""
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
    """Raise `ValueError` when two applicants have the same id, for the models that contain a town's applicants."""
    if len({applicant.id for applicant in applicants}) != len(applicants):
        raise ValueError("two applicants share an id")


# ---------------------------------------------------------------------------- the session's hooks


def _refuse_oversized_hiring(state: HiringState) -> None:
    """Raise `ContentValidationError` for more applicants than a town can have, or an applicant id that's too long.

    `load_game` calls it before it builds the session. The player view answers for every pair of a member and an
    applicant, so neither can be left without a limit. Play stays inside both: `_MAX_APPLICANTS` says why, and the
    session's allocator assigns every applicant's id. It goes through the applicants once.
    """
    if len(state.applicants) > _MAX_APPLICANTS:
        raise ContentValidationError(
            f"the save has {len(state.applicants)} applicants for hire, and a town has at most {_MAX_APPLICANTS}"
        )
    problems = [
        f"applicant {index}'s id is {len(applicant.id)} characters long, and an id has at most"
        f" {MAX_ID_LENGTH}: it starts with {applicant.id[:40]!r}"
        for index, applicant in enumerate(state.applicants)
        if len(applicant.id) > MAX_ID_LENGTH
    ]
    if problems:
        raise ContentValidationError("the save has applicant ids that are too long:\n" + "\n".join(problems))


def _forget_member(session, member_id: str) -> None:
    """Drop what the state records about hiring by a member who left the party: their reputation and their refusals.

    The session never gives a member's id to anyone else, so the entries could only ever be read again by mistake.
    """
    session.party_state.reputation.pop(member_id, None)
    for town in session.setting_state.towns.values():
        if any(member_id in applicant.refused for applicant in town.applicants):
            town.applicants = [
                applicant.model_copy(
                    update={"refused": tuple(other for other in applicant.refused if other != member_id)}
                )
                for applicant in town.applicants
            ]


def _set_reputation(session, character_id: str, reputation: int) -> list[Event]:
    """Set a member's reputation, from -2 to 0, and return the event, or nothing when it's already that."""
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
