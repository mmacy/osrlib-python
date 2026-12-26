"""The adventuring party: marching order, group movement, and combat ranks.

You build a [`Party`][osrlib.crawl.party.Party] from
[`Character`][osrlib.core.character.Character] objects, usually ones
[`create_character`][osrlib.core.character.create_character] made, and pass it to
[`GameSession.new`][osrlib.crawl.session.GameSession.new] with the adventure. From then on the
game moves the party as one group. `session.party` is the same object you passed.
To continue with the same party in another adventure, pass the
[`PartyState`][osrlib.crawl.states.PartyState] from [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off]
instead. The new game copies that state.

The order of the member list is the marching order, so the first member is the one in front.
The list is the only record of the order.

In a fight, the front rank is the living members at the front of the marching order, as many
as fit side by side. Only they can attack in melee. With the `formation_width_limit` ruleset
flag off, every living member is in the front rank. [`ranks`][osrlib.crawl.party.Party.ranks]
splits the party into ranks. On a hex the default is three abreast.
The party can choose to stand fewer abreast than the space allows,
which the SRD calls marching in a "two-column formation": its
[`columns`][osrlib.crawl.party.Party.columns] caps every rank, and
[`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns] sets it.

Three things change the list:

- Outside a fight, [`ReorderParty`][osrlib.crawl.commands.ReorderParty] sets the order. The
  session calls [`reorder`][osrlib.crawl.party.Party.reorder] when it accepts one.
- In a battle, a member who makes a fighting withdrawal or a retreat alone trades places with
  the member named in
  [`BattleDeclaration.replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id].
  The new order lasts after the battle.
- [`AddMember`][osrlib.crawl.commands.AddMember] adds a new member at the back, and
  [`RemoveMember`][osrlib.crawl.commands.RemoveMember] takes a member out for good. Both are
  referee commands, ones your game logic issues rather than a player.

Dead members stay in the list, with their gear still on them, until a `RemoveMember` takes them
out. The rules that count party members skip the dead: movement rate, combat ranks, traps, and food and
water all use [`living_members`][osrlib.crawl.party.Party.living_members].

Not every member is a player's character. A member is one of three kinds, which
[`MemberKind`][osrlib.crawl.party.MemberKind] names: a player character, a retainer that a player
character hired, or a companion who travels with the party for a reason of the story. A retainer and a
companion are ordinary members, so the marching order, light, encumbrance, and battles treat them as
they treat anyone. What sets them apart is one record each, a
[`RetainerRecord`][osrlib.crawl.party.RetainerRecord] in
[`Party.retainers`][osrlib.crawl.party.Party.retainers] or a
[`CompanionRecord`][osrlib.crawl.party.CompanionRecord] in
[`Party.companions`][osrlib.crawl.party.Party.companions], and a member with neither is a player
character. A B/X retainer covers what other editions call a henchman.

Each record names the member's controller: the player character whose player gives the member's
orders, or `None` when the referee gives them. Ask
[`kind_of`][osrlib.crawl.party.Party.kind_of] and
[`controller_of`][osrlib.crawl.party.Party.controller_of] about any member.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib.core._descriptions import _StrEnum
from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.effects import Condition, has_condition
from osrlib.core.frozen import _Model
from osrlib.core.ruleset import Ruleset
from osrlib.data import load_ability_tables, load_classes

__all__ = [
    "MAX_PARTY_MEMBERS",
    "CompanionRecord",
    "LoyaltyCheckCause",
    "MemberKind",
    "MemberLeaveReason",
    "Party",
    "RetainerRecord",
]

MAX_PARTY_MEMBERS = 100
"""The most members a party in a session can have: 100.

The number isn't a rule of the game. It keeps the time and the size of a
[`PlayerView`][osrlib.crawl.views.PlayerView] within bounds, because the view answers some questions for every pair of
members. No [`Ruleset`][osrlib.core.ruleset.Ruleset] option and no adventure changes it. An adventure's
[`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size] is a separate limit, on the living player characters
the players can enrol.

Everyone in [`Party.members`][osrlib.crawl.party.Party.members] counts: player characters, retainers, and companions,
whether they're alive, dead, or turned to stone, and whether or not the players see their sheets. A member who leaves
for any [`MemberLeaveReason`][osrlib.crawl.party.MemberLeaveReason] stops counting, so a
[`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] of a dead member makes room for a new one.

A `Party` you build can have more members, but no session accepts it:

- [`GameSession.new`][osrlib.crawl.session.GameSession.new], [`load_game`][osrlib.persistence.load_game], and
  [`replay_game`][osrlib.persistence.replay_game] raise
  [`ContentValidationError`][osrlib.errors.ContentValidationError] for a party over the limit.
- [`AddMember`][osrlib.crawl.commands.AddMember], [`JoinParty`][osrlib.crawl.commands.JoinParty],
  [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit], and [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] are
  refused with `party.full` while the party is at the limit, and so is
  [`RollRecruit`][osrlib.crawl.commands.RollRecruit], because the party couldn't enrol the recruit it rolled.
- [`generate_party`][osrlib.crawl.party_generation.generate_party] raises `ValueError` for a `count` that takes the
  party it's given over the limit.
"""


class MemberKind(_StrEnum):
    """What a party member is to the party: a player's character, a hired retainer, or a companion.

    Read a member's kind from [`Party.kind_of`][osrlib.crawl.party.Party.kind_of], from
    [`MemberView.kind`][osrlib.crawl.views.MemberView.kind] in the player view, or from the events that report a
    member joining or changing kind. The kind decides who gives the member's orders by default, whether the member
    is paid, and how much of an experience share the member keeps. Every other rule treats the three kinds alike.

    The values are lowercase strings, and saves and events contain them, so a value never changes within one
    `schema_version`.
    """

    PLAYER_CHARACTER = "player_character"
    """A player's character: a member with no record in [`Party.retainers`][osrlib.crawl.party.Party.retainers] or
    [`Party.companions`][osrlib.crawl.party.Party.companions]. The starting party's members are player characters,
    and so is a member that [`AddMember`][osrlib.crawl.commands.AddMember] adds, such as a replacement for a
    character who died. A player gives their orders, and they take a full share of experience."""
    RETAINER = "retainer"
    """An NPC a player character hired to come on adventures, with a
    [`RetainerRecord`][osrlib.crawl.party.RetainerRecord]. The OSE SRD's Retainers page says "Retainers are NPCs
    hired to accompany a character on adventures". The employer's player gives a retainer's orders, and a retainer
    has a loyalty score, a wage, and shares of treasure and experience."""
    COMPANION = "companion"
    """An NPC who travels with the party because of the story and not for pay, with a
    [`CompanionRecord`][osrlib.crawl.party.CompanionRecord]: a freed prisoner, a guide, or a person the party
    escorts. The SRD has no rule for one, so the kind is osrlib's. The referee gives a companion's orders unless a
    player has been given them, and a companion has no employer, no pay, and no loyalty score."""


class MemberLeaveReason(_StrEnum):
    """Why a member left the party, as a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] states it.

    Read it from [`MemberRemovedEvent.reason`][osrlib.crawl.events.MemberRemovedEvent.reason] to tell the players
    why someone is gone. Every departure reports the same event, whatever caused it, and this value says which
    cause it was. Whatever the reason, the member is gone from the party, and the session never gives their id to
    another member. Check [`PlayerView.away`][osrlib.crawl.views.PlayerView.away] for who can return.

    The values are lowercase strings, and saves and events contain them, so a value never changes within one
    `schema_version`.
    """

    REMOVED = "removed"
    """A referee's [`RemoveMember`][osrlib.crawl.commands.RemoveMember] took the member out. It's also the reason
    on an event from a log written before the field existed."""
    DESERTED = "deserted"
    """A retainer who failed a loyalty check in great danger fled, with what they carried."""
    QUIT = "quit"
    """A retainer left an employer's service of their own accord: one who failed the loyalty check that
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] rolls after an adventure."""
    DISMISSED = "dismissed"
    """An employer sent a retainer away, with [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]."""
    LEFT = "left"
    """A companion parted from the party, as the adventure or the referee had them do with a
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], such as a guide who goes no further than the bridge."""
    LEFT_BEHIND = "left_behind"
    """The players left a dead or petrified member behind in town, with
    [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], or went on without a member of a fallen party, with
    [`CarryOn`][osrlib.crawl.commands.CarryOn]."""
    RETIRED = "retired"
    """A standing player character stayed in town with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind].
    They can return with [`Rejoin`][osrlib.crawl.commands.Rejoin] unless the party was fallen when they left."""


class LoyaltyCheckCause(_StrEnum):
    """Why a retainer made a loyalty check that a session rolled.

    The session puts the value in the check's referee-visible
    [`LoyaltyCheckedEvent.cause`][osrlib.core.events.LoyaltyCheckedEvent.cause], and, when the retainer deserts, in
    [`RetainerSetEvent.cause`][osrlib.crawl.events.RetainerSetEvent.cause] and
    [`ControlChangedEvent.cause`][osrlib.crawl.events.ControlChangedEvent.cause], which the players see. The first two
    are the situations the session counts as the OSE SRD's "unexpectedly great danger", and it rolls a check for them
    only while [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on.

    The values are lowercase strings, and saves and events contain them, so a value never changes within one
    `schema_version`.
    """

    EMPLOYER_FELL = "employer_fell"
    """The retainer's employer was killed or turned to stone, in a battle or out of one."""
    HALF_FALLEN = "half_fallen"
    """Half or more of the members who began the battle are dead, paralysed, turned to stone, or asleep."""
    RULING = "ruling"
    """A referee's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty], or one an adventure's trigger issued,
    called for the check."""
    AFTER_ADVENTURE = "after_adventure"
    """The check after an adventure, which [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] rolls while
    [`Ruleset.retainer_adventure_checks`][osrlib.core.ruleset.Ruleset.retainer_adventure_checks] is on. A retainer
    who fails it quits, and never deserts, so this value is never on either of those events."""


def _own_controller(data: Any, id_field: str) -> Any:
    """Give a player character's record with no `controller_id` the id in its `id_field`.

    The event and the view that state a member's controller use `None` for the referee, so one written before
    they had the field can't default to `None`: every member was a player character then, whose own player gives
    their orders. A record with no `kind`, or with the kind `player_character`, gets the member's id. A retainer's or
    a companion's record keeps the missing key, which validates as `None`, because neither controls themself and
    the referee has the orders of a member nobody was given. The record is returned unchanged when it has the key,
    when it has no id to take, and when it isn't a mapping.
    """
    if not isinstance(data, Mapping) or "controller_id" in data or data.get(id_field) is None:
        return data
    if data.get("kind", MemberKind.PLAYER_CHARACTER) != MemberKind.PLAYER_CHARACTER:
        return data
    return {**data, "controller_id": data[id_field]}


class RetainerRecord(_Model):
    """What makes a party member a retainer: who hired them, who gives their orders, and the terms of the hire.

    A party has one of these in [`Party.retainers`][osrlib.crawl.party.Party.retainers] for each retainer, and
    [`Party.retainer_record`][osrlib.crawl.party.Party.retainer_record] finds a member's. The retainer is an
    ordinary [`Character`][osrlib.core.character.Character] in
    [`Party.members`][osrlib.crawl.party.Party.members], and the record adds only what the retainer rules need. An
    accepted [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] writes the record of the applicant it hires, the
    referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] writes or changes any record, and
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] deletes one. Don't write to the party's list
    yourself, because the command log wouldn't record the change.

    A record is frozen. The session replaces a member's record to change it, so every change is checked against the
    party's rules for records, which [`Party.retainers`][osrlib.crawl.party.Party.retainers] lists.

    The session acts on these fields:

    - It gives the retainer `xp_share_pct` of every experience award, and it reports `controller_id` in the views.
    - At each day boundary it takes the retainer's `wage_cp_per_day` from the party's purses, and adds what the
      purses can't pay to `owed_cp`.
    - When the party travels back to town, it works out the retainer's `treasure_share_pct` share of the treasure
      the adventure brought home, adds it to `owed_cp`, records it in `adventure_share_cp`, and sets `unsettled`.
    - [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] pays `owed_cp`, clears `unsettled`, and rolls the
      loyalty check after the adventure against `loyalty`, which it may raise or lower by 1 first. A retainer who
      fails it quits. [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] pays `owed_cp` and lets the
      retainer go.
    - It rolls loyalty checks in great danger, while
      [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on, and one for each
      [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty]. A retainer who fails one deserts: the session sets
      `deserting` and clears `controller_id`, which it leaves as it is when
      [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] is `"absent"`. While `deserting` is set and a player
      character stands, the session accepts only a retreat for the retainer in a battle, and the retainer leaves the
      party once no encounter is open, as the field describes.
    - During an adventure, `treasure_baseline_cp` contains a copy of what the retainer brought on it, for the referee.

    A retainer who leaves with `owed_cp` above 0, by deserting, quitting, or being dismissed, costs their employer
    1 reputation. A referee's `SetRetainer` changes the terms, the loyalty score, what is owed, and `deserting`.

    The referee sees the whole record, in [`RefereeView.party`][osrlib.crawl.views.RefereeView.party]. The players
    see [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer], which has everything here except `loyalty`
    and `treasure_baseline_cp`.

    Examples:
        ```python
        from osrlib.crawl.party import RetainerRecord

        record = RetainerRecord(
            member_id="character-0003",
            employer_id="character-0001",
            controller_id="character-0001",
            loyalty=7,
            wage_cp_per_day=100,
            treasure_share_pct=50,
            xp_share_pct=50,
        )
        print(record.owed_cp, record.deserting)
        # 0 False
        ```
    """

    model_config = ConfigDict(frozen=True)

    member_id: str
    """The retainer, by the id of a member of the party."""
    employer_id: str
    """The player character who hired the retainer, by member id. The employer is another member, and a player
    character: a retainer or a companion can't employ anyone, because the SRD sets the limit on retainers "per
    PC". The employer can be dead, and the record stays until a command changes it."""
    controller_id: str | None
    """Who gives the retainer's orders: the employer's id, which means the employer's player, or `None`, which means
    the referee. A retainer's controller is their employer until the referee takes control with
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl], or the retainer fails a loyalty check and deserts, which
    clears it. [`GrantControl`][osrlib.crawl.commands.GrantControl] gives it back. No other member can control a
    retainer."""
    loyalty: int = Field(ge=2, le=12)
    """The retainer's loyalty score, from 2 to 12. The SRD says "Loyalty is determined by the hiring character’s
    CHA", and has a loyalty check roll 2d6 against the score. The session rolls each check with
    [`check_loyalty`][osrlib.core.retainers.check_loyalty], which passes on a roll at or under the score plus the
    check's modifier. The session changes the score only at
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], by 1 either way. It's for the referee alone: no
    player view and no player-visible event contains it."""
    wage_cp_per_day: int = Field(ge=0)
    """The retainer's daily fee, in copper pieces, 0 or more. The SRD's example of a standard rate is "a fee of 1gp
    per day", which is 100."""
    treasure_share_pct: int = Field(ge=0, le=100)
    """The retainer's share of the treasure an adventure brings home, as a percentage of a player character's share,
    from 0 to 100. 50 is the half share of the SRD's standard rate, 100 is a full share, and 0 is none."""
    xp_share_pct: int = Field(ge=0, le=100)
    """How much of each experience award the retainer keeps, as a percentage from 0 to 100. The SRD says the XP a
    retainer receives "is penalised by –50%", which is 50, and a new record gets
    [`Ruleset.retainer_xp_pct`][osrlib.core.ruleset.Ruleset.retainer_xp_pct] unless the command that writes it says
    otherwise. [`Party.xp_share_pct`][osrlib.crawl.party.Party.xp_share_pct] reads it for every award."""
    owed_cp: int = Field(default=0, ge=0)
    """Pay that has come due and hasn't been paid, in copper pieces. 0 when the retainer is paid up.

    Two things add to it: the part of a day's wage the party's purses couldn't pay at a day boundary, and the
    retainer's share of treasure when a trip they took ends.
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] and
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] pay it from the party's purses, as far as the coin
    goes. A retainer still owed pay when the loyalty check after an adventure comes loses 1 loyalty first, and an
    employer whose retainer leaves still owed pay gets a worse reputation. The referee sets it with
    [`SetRetainer`][osrlib.crawl.commands.SetRetainer]."""
    deserting: bool = False
    """Whether the retainer is deserting, as the SRD says a retainer who fails a loyalty check in peril "will likely
    flee". The session sets it when the retainer fails a loyalty check, and a referee sets and clears it with
    [`SetRetainer`][osrlib.crawl.commands.SetRetainer]. The players see it in
    [`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting].

    While it's set and a player character stands, which means that one is neither dead nor turned to stone, the
    session treats the retainer as fleeing, whoever gives their orders:

    - In a battle, the only declaration it accepts from the retainer is a retreat, or a hold when the retainer
      can't move, and it refuses anything else with `battle.declaration.member_deserting`. On the grid of a
      tactical battle the retainer may move and takes no action, and a spell or a scroll read they declared before
      they began to desert is dropped, with a
      [`DeclarationDroppedEvent`][osrlib.crawl.events.DeclarationDroppedEvent], so they can run.
    - In an encounter outside a battle, it refuses every command the retainer would carry out with
      `session.command.member_deserting`.
    - At the end of the first command that leaves the session in `town` or `exploring`, where no encounter is
      open, the retainer leaves the party with everything they carry, and a
      [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `deserted` reports it. A retainer
      who can't move, because they're paralysed, asleep, turned to stone, or caught in a *web*, stays until they can. A
      dead retainer never leaves this way. A deserter who leaves with `owed_cp` above 0 costs their employer 1
      reputation, as [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation] describes.

    While no player character stands, a deserter stays and takes orders as a retainer in service does, in a battle and
    in an encounter too, so the players can go on. The field stays set. As soon as a player character stands again,
    because the players promoted, enrolled, or revived one, the rules in the list apply again to every member who is
    still deserting. A [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] of the deserter deletes the record,
    and the desertion with it.

    To keep a deserter, clear the field before the encounter ends, and give the orders back to the employer with
    [`GrantControl`][osrlib.crawl.commands.GrantControl]."""
    treasure_baseline_cp: int | None = Field(default=None, ge=0)
    """What the retainer brought on the adventure under way, in copper pieces, or `None` when no adventure is under
    way.

    It's a copy of the retainer's entry in
    [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp], which is where
    the session keeps what every member brought and which it reads when a member leaves. The session writes it, and
    no command sets it. It's set when the party enters a dungeon, at the moment
    [`treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp] is, and for a member who becomes
    a retainer during the adventure, at the end of the command that makes them one. A member who becomes a retainer
    then keeps what they brought, so treasure they found before doesn't count. It's cleared when the snapshot is.
    It's valued as the return award values treasure: coins and valuables at their exact value, and gear at zero.

    A wage paid from the retainer's own purse lowers it by the same amount, to 0 at the least, because the coin they
    brought has left with the wage. A wage doesn't change the snapshot: the session counts wages separately, in
    [`GameSession.adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp], and the award adds
    them back to the gain.

    When the retainer leaves, for any reason, the snapshot drops by this amount, or by what they carry then if
    that's less, so the coins a retainer brought on the adventure don't count against the party's award, and the
    treasure they found and took earns nothing. Coins aren't marked, so when the retainer hands coins or valuables
    to another member, the value moves from this baseline to the recipient's first, up to this baseline. A save
    written before the field existed loads with the session's entry, as [`load_game`][osrlib.persistence.load_game]
    describes for a save with no entries, and a save whose record and entry differ loads with the entry."""
    unsettled: bool = False
    """Whether the party still needs to settle with this retainer after a trip.

    This becomes true at the end of a trip the retainer took if they're still in service, even for a
    zero share. While anyone in service is unsettled, [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]
    refuses to set out. [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] pays what it can,
    checks loyalty, and clears the flag. For a retainer who has since died, turned to stone, or begun
    deserting, it clears the flag without payment or a check. Older saves default to `False`."""
    adventure_share_cp: int = Field(default=0, ge=0)
    """The retainer's treasure share in copper pieces at the end of the last trip they took.

    Before the first trip this is zero. Each trip adds the new share to `owed_cp`. On a map,
    `adventure_share_cp` also includes earlier shares still unsettled when the trip ended,
    even if the latest trip earned nothing.

    A bonus in [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] of more than nothing and at least the
    larger of this and `wage_cp_per_day` raises the retainer's loyalty by 1 before the check, as the OSE SRD's
    "granting generous treasure rewards may increase loyalty" allows. The day's wage is the floor so that a tip
    after an adventure that brought nothing home doesn't buy loyalty."""


class CompanionRecord(_Model):
    """What makes a party member a companion: who gives their orders, and their share of experience.

    A party has one of these in [`Party.companions`][osrlib.crawl.party.Party.companions] for each companion, and
    [`Party.companion_record`][osrlib.crawl.party.Party.companion_record] finds a member's. The companion is an
    ordinary [`Character`][osrlib.core.character.Character] in
    [`Party.members`][osrlib.crawl.party.Party.members]. A companion has no employer, no pay, no share of treasure,
    and no loyalty score. A companion who wants pay becomes a retainer, with the referee's
    [`SetRetainer`][osrlib.crawl.commands.SetRetainer], and
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] makes one a player character.

    A record is frozen. The session replaces a member's record to change it, so every change is checked against the
    party's rules for records, which [`Party.companions`][osrlib.crawl.party.Party.companions] lists.

    Examples:
        ```python
        from osrlib.crawl.party import CompanionRecord

        guide = CompanionRecord(member_id="character-0005")
        print(guide.controller_id, guide.xp_share_pct)
        # None 50
        ```
    """

    model_config = ConfigDict(frozen=True)

    member_id: str
    """The companion, by the id of a member of the party."""
    controller_id: str | None = None
    """Who gives the companion's orders: the id of a player character, which means that character's player, or
    `None`, the default, which means the referee. The referee's
    [`GrantControl`][osrlib.crawl.commands.GrantControl] and
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl] change it. The controller is always a player character,
    never a retainer or another companion."""
    xp_share_pct: int = Field(default=50, ge=0, le=100)
    """How much of each experience award the companion keeps, as a percentage from 0 to 100. The default, 50, is
    osrlib's, the same half that the SRD gives a retainer. A person the party escorts, who takes no part in its
    decisions or its fights, has 0. [`Party.xp_share_pct`][osrlib.crawl.party.Party.xp_share_pct] reads it for every
    award."""
    appears_as: str | None = None
    """The id of the built-in class the players see while the referee controls the companion, or `None` for the
    companion's own. [`JoinParty`][osrlib.crawl.commands.JoinParty] copies it from
    [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as], so the disguise lasts into the
    next adventure."""

    @field_validator("appears_as")
    @classmethod
    def _appears_as_a_class(cls, value: str | None) -> str | None:
        if value is not None:
            load_classes().get(value)
        return value


class Party(_Model):
    """The adventuring party, in marching order.

    Construct one with at least one member, and at most
    [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS], and pass it to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new], which assigns each member an id and
    keeps the party for the life of the session. To add a member during play, execute
    [`AddMember`][osrlib.crawl.commands.AddMember]. The methods return facts about the group as a
    whole: who is still alive, how fast the group walks, and who stands where in a fight.

    A party is mutable. The session heals, wounds, and re-equips its members in place, and assigning
    a new list to `members` validates it. The list is never empty: when the last member dies, the
    session ends in `game_over` and the dead stay in the list.

    Attributes:
        members: The characters, front of the line first.
        columns: How many members stand side by side at most, or `None` for as many as the space allows.
        retainers: The record of each member who is a retainer. Empty by default.
        companions: The record of each member who is a companion. Empty by default.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.party import Party

        rolled = {
            "name": "Hild",
            "class_id": "fighter",
            "race": "human",
            "level": 1,
            "xp": 0,
            "scores": {ability: 12 for ability in AbilityScore},
            "alignment": Alignment.LAWFUL,
            "max_hp": 8,
            "current_hp": 8,
        }
        party = Party(members=[Character(**rolled), Character(**{**rolled, "name": "Osric"})])
        print([member.name for member in party.living_members()])
        # ['Hild', 'Osric']
        ```
    """

    model_config = ConfigDict(validate_assignment=True)

    members: list[Character] = Field(min_length=1)
    """The party's characters, in marching order: index 0 walks in front and meets whatever the party
    walks into first. At least one member is required, and a session accepts at most
    [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS].
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns ids when the party joins a
    session, so a member you just built has `None` as its `id` until then.

    Don't change this list directly. Use a command, so the change is logged and a replay
    reproduces it:

    - To add a member during play, execute [`AddMember`][osrlib.crawl.commands.AddMember]. It
      assigns the new member's id and puts them at the back.
    - To take a member out of play, execute
      [`RemoveMember`][osrlib.crawl.commands.RemoveMember].
    - To change the order outside a fight, execute
      [`ReorderParty`][osrlib.crawl.commands.ReorderParty].
    - In a battle, a member who withdraws alone names the member to trade places with in
      [`BattleDeclaration.replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id].
    """
    columns: int | None = Field(default=None, ge=1)
    """How many members the players choose to stand side by side at most, or `None` for the default.

    On a wilderness hex the party normally stands three abreast. In a dungeon it fills the available space.

    The SRD leaves the formation to the players: "players may decide to move in a two-column formation, with
    well-armoured characters in front". In a dungeon each rank holds the smaller of this number and the number the
    space allows ([`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width]). So with
    `columns=2`, a party of six in an open room stands in three ranks of two, and only the first two members can be
    attacked in melee until one of them falls or moves. The monsters' front rank and an area's footprint still use the
    space's width, so a narrow line has fewer members in front and more monsters can reach each of them.

    Set it with [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns] in town, on the road or while exploring.
    The command makes the change replayable. It lasts until the next `SetPartyColumns`, across
    battles, and it's saved with the party. A save written before osrlib had the field loads with it unset. A number
    larger than the living members, as after a death, does no harm: a rank never holds more members than there are.
    [`PlayerView.party_columns`][osrlib.crawl.views.PlayerView.party_columns] shows it, and in an encounter
    [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] shows the width it gives where the party
    stands."""
    retainers: list[RetainerRecord] = Field(default_factory=list)
    """One [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] for each member who is a retainer, in the order the
    members became retainers. Empty for a party with no retainers.

    Don't change this list directly. The referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] makes a member
    a retainer or changes a record, and [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] deletes
    one. [`RemoveMember`][osrlib.crawl.commands.RemoveMember] deletes the record of the member it removes, and
    removes an employer's retainers with the employer.

    The party checks the records in this list and in `companions` together, when it's built, when a save loads, and
    each time either list or `members` is assigned:

    - Each record's `member_id` names a member, and a member has at most one record, so no member is both a
      retainer and a companion.
    - A retainer's `employer_id` names another member who is a player character, so a retainer or a companion
      employs nobody.
    - A retainer's `controller_id` is the employer's id or `None`.
    - A companion's `controller_id` is the id of a player character or `None`.

    A party that breaks one of these fails validation, and an assignment that would break one raises and leaves the
    party as it was. The members of a party with records need ids, so build such a party from members a session
    has already given ids, or let the commands write the records.

    The party's serialized form has no `retainers` key while the list is empty, so a party with no retainers and
    no companions serializes as it did before osrlib had either, and a save written before then loads with both
    lists empty."""
    companions: list[CompanionRecord] = Field(default_factory=list)
    """One [`CompanionRecord`][osrlib.crawl.party.CompanionRecord] for each member who is a companion, in the order
    the members became companions. Empty for a party with no companions.

    Don't change this list directly. [`SetRetainer`][osrlib.crawl.commands.SetRetainer] takes a companion into a
    character's service, which deletes the record here and writes one in `retainers`,
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] deletes a record, and
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember] deletes the record of the member it removes.
    [`retainers`][osrlib.crawl.party.Party.retainers] lists the rules both lists keep. The party's serialized form
    has no `companions` key while the list is empty."""

    @model_validator(mode="after")
    def _records_name_members(self) -> Party:
        if not self.retainers and not self.companions:
            return self
        problems = _record_problems(self.members, self.retainers, self.companions)
        if problems:
            raise ValueError("the party's retainer and companion records are inconsistent: " + "; ".join(problems))
        return self

    @model_serializer(mode="wrap")
    def _omit_empty_records(self, handler: SerializerFunctionWrapHandler):
        # A party of player characters serializes as it did before the records existed, so a save and a referee
        # view of such a party are byte for byte what an earlier version wrote.
        # The method has no return annotation on purpose. Pydantic builds the serialization JSON schema of a model
        # with a wrap serializer from that annotation, so `-> dict[str, Any]` would replace the schema's properties
        # with a bare object, and with none it keeps the schema the fields give.
        dumped = handler(self)
        for name in ("retainers", "companions"):
            if not getattr(self, name):
                dumped.pop(name, None)
        return dumped

    def __setattr__(self, name: str, value: Any) -> None:
        """Assign a field, and leave the party as it was when the new value fails validation.

        Pydantic checks the rules that span several fields after it stores the new value, so without this a refused
        assignment to `members`, `retainers`, or `companions` would leave the party holding the value that broke
        the rule.
        """
        if name not in type(self).model_fields:
            super().__setattr__(name, value)
            return
        before = getattr(self, name)
        fields_set = set(self.__pydantic_fields_set__)
        try:
            super().__setattr__(name, value)
        except ValidationError:
            # The failed assignment can leave the model with a new `__dict__`, so read it again here.
            stored: dict[str, Any] = vars(self)
            stored[name] = before
            object.__setattr__(self, "__pydantic_fields_set__", fields_set)
            raise

    def living_members(self) -> list[Character]:
        """Return the living members, in marching order.

        A member is living until they have the `dead` condition. Every rule that applies to the group
        uses this list, so a member who dies stops counting toward movement, ranks, and checks at
        once, without leaving the party.

        A member turned to stone isn't dead, so they stay in this list and keep their rank. The
        session's `game_over` check asks a narrower question: whether any member is neither dead
        nor petrified.

        Returns:
            The members without the `dead` condition, in marching order. Empty when every member
                is dead.
        """
        return [member for member in self.members if not has_condition(member, Condition.DEAD)]

    def member(self, character_id: str) -> Character:
        """Return the member with `character_id`.

        Use this to turn an id from a command or an event into the character it refers to. Events
        identify characters by id, not by name. The ids come from
        [`GameSession.new`][osrlib.crawl.session.GameSession.new], which gives each member an id like
        `character-0001`, in party order. [`AddMember`][osrlib.crawl.commands.AddMember] gives a
        member who joins during play the next id. Inside a session,
        [`GameSession.member`][osrlib.crawl.session.GameSession.member] does the same lookup.

        Args:
            character_id: The member's id, like `"character-0001"`.

        Returns:
            The character. Dead members are returned too, because their gear and their record are
                still the party's.

        Raises:
            ValueError: If no member has that id. The message includes the id.

        Examples:
            ```python
            from osrlib.core.abilities import AbilityScore
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import Character
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            members = [
                Character(
                    name=name,
                    class_id="fighter",
                    race="human",
                    level=1,
                    xp=0,
                    scores={ability: 12 for ability in AbilityScore},
                    alignment=Alignment.LAWFUL,
                    max_hp=8,
                    current_hp=8,
                )
                for name in ("Hild", "Osric")
            ]
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=members), adventure, seed=7)

            # Ids come from the session; an event about the second member carries "character-0002".
            print(session.party.member("character-0002").name)
            # Osric
            ```
        """
        for member in self.members:
            if member.id == character_id:
                return member
        raise ValueError(f"no party member with id {character_id!r}")

    def retainer_record(self, character_id: str) -> RetainerRecord | None:
        """Return the retainer record of the member with `character_id`, or `None` when the member isn't a retainer.

        Use it to read a retainer's employer, loyalty, and terms. It answers `None` for a player character, for a
        companion, and for an id that names no member, so it also tests whether a member is a retainer.
        [`kind_of`][osrlib.crawl.party.Party.kind_of] returns the member's kind instead.

        Args:
            character_id: The member's id, such as `"character-0003"`.

        Returns:
            The member's [`RetainerRecord`][osrlib.crawl.party.RetainerRecord], which is frozen, or `None`.
        """
        return next((record for record in self.retainers if record.member_id == character_id), None)

    def companion_record(self, character_id: str) -> CompanionRecord | None:
        """Return the companion record of the member with `character_id`, or `None` when the member isn't a companion.

        Use it to read a companion's controller and experience share. It answers `None` for a player character, for
        a retainer, and for an id that names no member.

        Args:
            character_id: The member's id, such as `"character-0005"`.

        Returns:
            The member's [`CompanionRecord`][osrlib.crawl.party.CompanionRecord], which is frozen, or `None`.
        """
        return next((record for record in self.companions if record.member_id == character_id), None)

    def kind_of(self, character_id: str) -> MemberKind:
        """Return what the member with `character_id` is: a player character, a retainer, or a companion.

        A member with a record in [`retainers`][osrlib.crawl.party.Party.retainers] is a retainer, one with a record
        in [`companions`][osrlib.crawl.party.Party.companions] is a companion, and every other member is a player
        character. A dead member keeps their kind.

        Args:
            character_id: The member's id, such as `"character-0001"`.

        Returns:
            The member's [`MemberKind`][osrlib.crawl.party.MemberKind].

        Raises:
            ValueError: If no member has that id.

        Examples:
            ```python
            from osrlib.core.abilities import AbilityScore
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import Character
            from osrlib.crawl.party import CompanionRecord, Party, RetainerRecord

            rolled = {
                "class_id": "fighter",
                "race": "human",
                "level": 1,
                "xp": 0,
                "scores": {ability: 12 for ability in AbilityScore},
                "alignment": Alignment.LAWFUL,
                "max_hp": 8,
                "current_hp": 8,
            }
            names = ("Hild", "Osric", "Wulf")
            members = [Character(id=f"character-000{n}", name=name, **rolled) for n, name in enumerate(names, 1)]
            # Osric is Hild's retainer on the standard rate, and Wulf is a guide the referee runs.
            osric = RetainerRecord(
                member_id="character-0002",
                employer_id="character-0001",
                controller_id="character-0001",
                loyalty=7,
                wage_cp_per_day=100,
                treasure_share_pct=50,
                xp_share_pct=50,
            )
            wulf = CompanionRecord(member_id="character-0003", xp_share_pct=0)
            party = Party(members=members, retainers=[osric], companions=[wulf])

            print([party.kind_of(member.id).value for member in party.members])
            # ['player_character', 'retainer', 'companion']
            print([party.controller_of(member.id) for member in party.members])
            # ['character-0001', 'character-0001', None]
            print([party.xp_share_pct(member.id) for member in party.members])
            # [100, 50, 0]
            hild = "character-0001"
            print([member.name for member in party.retainers_of(hild)], party.retainer_limit(hild))
            # ['Osric'] 4
            ```
        """
        self.member(character_id)
        if self.retainer_record(character_id) is not None:
            return MemberKind.RETAINER
        if self.companion_record(character_id) is not None:
            return MemberKind.COMPANION
        return MemberKind.PLAYER_CHARACTER

    def controller_of(self, character_id: str) -> str | None:
        """Return who gives the orders of the member with `character_id`: a player character's id, or `None`.

        osrlib has no model of players, so control goes to a character, and that character's player gives the
        orders. A player character's controller is that character's id, because the character's player plays them. A
        retainer's or a companion's is the `controller_id` of their record: a player character's id, or `None` when
        the referee gives the member's orders.

        The session doesn't enforce control, because it can't tell who sent a command. A server that can tell calls
        [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], which returns this
        for each member a command gives orders to and says when no player may send it. The party doesn't know the
        ruleset, so with [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"` a `None` here
        means that the party has no player character to control the member, not that a referee does. The example in
        [`kind_of`][osrlib.crawl.party.Party.kind_of] asks each member of a party with a retainer and a companion for
        their controller.

        Args:
            character_id: The member's id, such as `"character-0001"`.

        Returns:
            The id of the player character whose player gives the member's orders, or `None` for the referee.

        Raises:
            ValueError: If no member has that id.
        """
        self.member(character_id)
        retainer = self.retainer_record(character_id)
        if retainer is not None:
            return retainer.controller_id
        companion = self.companion_record(character_id)
        if companion is not None:
            return companion.controller_id
        return character_id

    def retainers_of(self, employer_id: str) -> list[Character]:
        """Return every retainer the member with `employer_id` employs, living or dead, in marching order.

        Use [`living_retainers_of`][osrlib.crawl.party.Party.living_retainers_of] for the retainers that count
        against the employer's limit.

        Args:
            employer_id: The employer's member id.

        Returns:
            The members whose retainer record names `employer_id` as their employer. Empty for a member who employs
                nobody and for an id that names no member.
        """
        hired = {record.member_id for record in self.retainers if record.employer_id == employer_id}
        return [member for member in self.members if member.id in hired]

    def living_retainers_of(self, employer_id: str) -> list[Character]:
        """Return the living retainers the member with `employer_id` employs, in marching order.

        These are the retainers that count against the employer's
        [`retainer_limit`][osrlib.crawl.party.Party.retainer_limit]. A dead retainer keeps their record and stays a
        member, but takes up none of the limit.

        Args:
            employer_id: The employer's member id.

        Returns:
            The retainers of `employer_id` without the `dead` condition. Empty for a member who employs nobody and
                for an id that names no member.
        """
        return [member for member in self.retainers_of(employer_id) if not has_condition(member, Condition.DEAD)]

    def retainer_limit(self, character_id: str) -> int:
        """Return how many living retainers the member with `character_id` can keep at once, from their Charisma.

        The OSE SRD's Retainers page says "A character’s Charisma score defines the maximum number of retainers that
        will work for them at any one time". The number is the Charisma table's, from
        [`AbilityTables.max_retainers`][osrlib.core.abilities.AbilityTables.max_retainers]: 1 at a score of 3, 4 at
        9 to 12, and 7 at 18. Compare it with the length of
        [`living_retainers_of`][osrlib.crawl.party.Party.living_retainers_of] to know whether the character can hire
        another. [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] makes that comparison and refuses an offer
        from a character at the limit. A companion counts against nobody's limit. A referee's
        [`SetRetainer`][osrlib.crawl.commands.SetRetainer] isn't bound by the limit.

        Args:
            character_id: The member's id, such as `"character-0001"`.

        Returns:
            The limit for the member's Charisma score, from 1 to 7.

        Raises:
            ValueError: If no member has that id.
        """
        return load_ability_tables().max_retainers(self.member(character_id).scores[AbilityScore.CHA])

    def xp_share_pct(self, character_id: str) -> int:
        """Return how much of an experience award the member with `character_id` keeps, as a percentage.

        A player character keeps all of it, so the answer is 100. A retainer or a companion keeps the
        `xp_share_pct` of their record. The session divides an award evenly over the living members first, and then
        gives each retainer and companion this percentage of their share, rounded down, before the class's
        experience modifier applies. The rest of the share is lost.

        Args:
            character_id: The member's id, such as `"character-0001"`.

        Returns:
            The percentage, from 0 to 100.

        Raises:
            ValueError: If no member has that id.
        """
        self.member(character_id)
        record = self.retainer_record(character_id) or self.companion_record(character_id)
        return 100 if record is None else record.xp_share_pct

    def movement_rate(self, ruleset: Ruleset) -> int:
        """Return the party's exploration rate, which is the slowest living member's rate.

        B/X moves a group at the pace of its slowest member, so one overloaded character slows
        everybody. Call [`Character.movement_rate`][osrlib.core.character.Character.movement_rate]
        for one character's rate. For the rate a running session uses, call
        [`exploration_rate`][osrlib.crawl.exploration.exploration_rate]. It takes the same minimum,
        but first slows each member as the session does: half rate while the member is `weakened`,
        and half again for a member who has gone too long without food or water, when the
        `deprivation_penalties` ruleset option is on. This method reads only the members and the
        ruleset, so it can't apply either.

        Args:
            ruleset: The ruleset whose encumbrance option applies. Encumbrance is the rule that
                turns what a character carries into a movement rate, and the options differ in what
                they count.

        Returns:
            The rate in feet per exploration turn: 120, 90, 60, 30, or 0. A rate of 0 means the party
                cannot move at all, either because its slowest living member is overloaded or because
                nobody is alive to walk.

        Examples:
            ```python
            from osrlib.core.abilities import AbilityScore
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import Character
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.party import Party

            hild = Character(
                name="Hild",
                class_id="fighter",
                race="human",
                level=1,
                xp=0,
                scores={ability: 12 for ability in AbilityScore},
                alignment=Alignment.LAWFUL,
                max_hp=8,
                current_hp=8,
            )
            party = Party(members=[hild])
            print(party.movement_rate(Ruleset()))
            # 120
            ```
        """
        rates = [member.movement_rate(ruleset) for member in self.living_members()]
        return min(rates, default=0)

    def ranks(self, width: int | None) -> list[list[Character]]:
        """Chunk the living members into combat ranks of `width`, in marching order.

        A rank is one row of the formation. The first `width` living members stand in front and
        fight in melee, and the rest stand behind them. During a battle, the session calls this
        with the width for the current location, so you rarely choose a width
        yourself. Call it to draw the formation, or to find out who is in front outside a fight.
        When the party has chosen its [`columns`][osrlib.crawl.party.Party.columns], a rank holds
        no more than that many members, whatever `width` you pass. So pass
        [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] as it is, `None` included,
        to get the marching-order ranks the session uses.

        The ranks aren't stored. Each call works them out again, so when a front-rank member dies,
        the next living member is in front from the next call on.

        Args:
            width: How many characters stand side by side, or `None` for no limit. On a hex the
                default is three abreast. In a dungeon the game measures the available space (see
                [`FIGHTER_FRONTAGE_FEET`][osrlib.crawl.battle.FIGHTER_FRONTAGE_FEET]) while the
                `formation_width_limit` ruleset option is on, and passes `None` when it's off and the
                party has no `columns`.

        Returns:
            The ranks, front first, each `width` wide, or `columns` wide when that's smaller. With
                `width` and `columns` both `None`, every living member stands in one rank. The last
                rank contains the remainder and can be shorter. Empty when nobody is alive.

        Raises:
            ValueError: If `width` is a number that is not positive.

        Examples:
            ```python
            from osrlib.core.abilities import AbilityScore
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import Character
            from osrlib.crawl.party import Party

            members = [
                Character(
                    name=name,
                    class_id="fighter",
                    race="human",
                    level=1,
                    xp=0,
                    scores={ability: 12 for ability in AbilityScore},
                    alignment=Alignment.LAWFUL,
                    max_hp=8,
                    current_hp=8,
                )
                for name in ("Hild", "Osric", "Brand")
            ]
            party = Party(members=members)
            for number, rank in enumerate(party.ranks(2), start=1):
                print(number, [member.name for member in rank])
            # 1 ['Hild', 'Osric']
            # 2 ['Brand']
            ```
        """
        if width is not None and width < 1:
            raise ValueError(f"rank width must be positive, got {width}")
        if self.columns is not None:
            width = self.columns if width is None else min(width, self.columns)
        living = self.living_members()
        if width is None:
            return [living] if living else []
        return [living[index : index + width] for index in range(0, len(living), width)]

    def reorder(self, character_ids: Sequence[str]) -> None:
        """Rewrite the marching order in place.

        The session calls this when it accepts a
        [`ReorderParty`][osrlib.crawl.commands.ReorderParty] command. Execute that command with
        [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] rather than calling this
        method yourself, so the change is logged and a replay reproduces it.

        Args:
            character_ids: Every member's id, in the new order. It must list each current member
                exactly once, with no other ids. Include the dead members, because they're still in
                the party.

        Raises:
            ValueError: If the ids aren't exactly the current members' ids, or if any member has no id
                yet because the party hasn't joined a session. The order doesn't change.
        """
        by_id = {member.id: member for member in self.members if member.id is not None}
        if len(by_id) != len(self.members) or sorted(character_ids) != sorted(by_id):
            raise ValueError("reorder must name every current member exactly once")
        self.members = [by_id[character_id] for character_id in character_ids]


def _stands(member: Character) -> bool:
    """Whether a member stands, which means they are neither dead nor petrified."""
    return not has_condition(member, Condition.DEAD) and not has_condition(member, Condition.PETRIFIED)


def _member_valuation_cp(member: Character) -> int:
    """What one member's treasure is worth, in copper pieces, as the return award values it.

    It's the member's coins and the valuables they carry at their exact value, with magic and mundane gear at zero.
    `GameSession.party_valuation_cp` is the sum of it over the party.
    """
    return member.inventory.purse.value_cp + sum(valuable.value_gp * 100 for valuable in member.inventory.valuables)


def _anyone_standing(party: Party) -> bool:
    """Whether any member stands, which means they are neither dead nor petrified.

    The session's `game_over` check and a battle's defeat check ask this, and
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember] refuses to take out the last member who
    stands. A statue still counts among [`living_members`][osrlib.crawl.party.Party.living_members]
    for every other rule, so a party turned wholly to stone has living members but nobody standing.
    """
    return any(_stands(member) for member in party.members)


def _standing_player_characters(party: Party) -> frozenset[str]:
    """The ids of the player characters who stand, which means they are neither dead nor petrified.

    It reads the records once and each player character's conditions once.
    """
    recorded = {record.member_id for record in (*party.retainers, *party.companions)}
    return frozenset(
        member.id for member in party.members if member.id is not None and member.id not in recorded and _stands(member)
    )


def _record_problems(
    members: Sequence[Character], retainers: Sequence[RetainerRecord], companions: Sequence[CompanionRecord]
) -> list[str]:
    """What's wrong with a party's retainer and companion records, one line for each broken rule, or an empty list.

    These are the rules [`Party.retainers`][osrlib.crawl.party.Party.retainers] lists. The party's own validator
    calls this, so a party that a save or a caller builds is checked as one that the commands changed. The lines come
    in the order of the records, retainers first, so the same party always reports the same lines.
    """
    member_ids = {member.id for member in members if member.id is not None}
    recorded = [record.member_id for record in (*retainers, *companions)]
    has_record = Counter(recorded)
    problems = [
        f"member {member_id!r} has more than one record" for member_id, count in has_record.items() if count > 1
    ]
    for retainer in retainers:
        subject = f"retainer {retainer.member_id!r}"
        if retainer.member_id not in member_ids:
            problems.append(f"{subject} is no member of the party")
        if retainer.employer_id == retainer.member_id:
            problems.append(f"{subject} is their own employer")
        elif retainer.employer_id not in member_ids:
            problems.append(f"{subject} has the employer {retainer.employer_id!r}, who is no member of the party")
        elif retainer.employer_id in has_record:
            problems.append(f"{subject} has the employer {retainer.employer_id!r}, who is not a player character")
        if retainer.controller_id not in (None, retainer.employer_id):
            problems.append(f"{subject} has the controller {retainer.controller_id!r}, who is not their employer")
    for companion in companions:
        subject = f"companion {companion.member_id!r}"
        if companion.member_id not in member_ids:
            problems.append(f"{subject} is no member of the party")
        if companion.controller_id is None:
            continue
        if companion.controller_id not in member_ids:
            problems.append(f"{subject} has the controller {companion.controller_id!r}, who is no member of the party")
        elif companion.controller_id in has_record:
            problems.append(f"{subject} has the controller {companion.controller_id!r}, who is not a player character")
    return problems


def _put_retainer(party: Party, record: RetainerRecord) -> None:
    """Write a member's retainer record: replace the one the member has, or add one at the end of the list.

    A member who was a companion stops being one first, so the member never has two records. The party validates
    the new list, so a record that breaks one of its rules raises `pydantic.ValidationError` and changes nothing
    beyond the companion record already deleted. A handler checks its command against the same rules first, so a
    command the session accepts never raises here.
    """
    if party.companion_record(record.member_id) is not None:
        party.companions = [other for other in party.companions if other.member_id != record.member_id]
    if party.retainer_record(record.member_id) is None:
        party.retainers = [*party.retainers, record]
    else:
        party.retainers = [record if other.member_id == record.member_id else other for other in party.retainers]


def _put_companion(party: Party, record: CompanionRecord) -> None:
    """Write a member's companion record: replace the one the member has, or add one at the end of the list.

    The member mustn't be a retainer, and the party validates the new list as `_put_retainer` describes.
    """
    if party.companion_record(record.member_id) is None:
        party.companions = [*party.companions, record]
    else:
        party.companions = [record if other.member_id == record.member_id else other for other in party.companions]


def _drop_record(party: Party, member_id: str) -> None:
    """Delete the retainer or companion record of a member, which makes the member a player character.

    A member with no record is left as they are. The lists are assigned only when they change, and the party
    validates each as it's assigned.
    """
    if party.retainer_record(member_id) is not None:
        party.retainers = [other for other in party.retainers if other.member_id != member_id]
    if party.companion_record(member_id) is not None:
        party.companions = [other for other in party.companions if other.member_id != member_id]
