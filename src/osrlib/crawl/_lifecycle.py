"""The handlers of the commands that change who plays in town, and the checks they share with the player view.

`LeaveBehind` takes a dead or petrified member out of the party, or retires a player character. `RollRecruit` rolls
the ability scores of a new player character, and `EnrolRecruit` makes the character from them and adds them to the
party. All three are the players' own decisions, so a table with no referee can go on after a character dies.

The player view imports the checks, and the session module imports the view, so this module imports nothing from the
session module at its top: the handlers that need its helpers import them when they run.
"""

from osrlib.core.abilities import AbilityScore, apply_adjustment, validate_adjustment
from osrlib.core.character import (
    create_character,
    roll_ability_scores,
    validate_class_choice,
    validate_extra_languages,
    validate_starting_spells,
)
from osrlib.core.classes import ClassDefinition
from osrlib.core.clock import TURNS_PER_DAY
from osrlib.core.events import Event
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.core.validation import Rejection
from osrlib.crawl import _control
from osrlib.crawl._class_choice import _adventuring_classes
from osrlib.crawl._member_facts import _player_character_stands
from osrlib.crawl._party_members import _party_full
from osrlib.crawl.commands import EnrolRecruit, LeaveBehind, RollRecruit
from osrlib.crawl.events import MemberAddedEvent, RecruitRolledEvent
from osrlib.crawl.party import MemberKind, MemberLeaveReason, Party, _stands

# ---------------------------------------------------------------------------- leaving a member behind


def _leave_behind_rejections(session, member_id: str) -> list[Rejection]:
    """Why the session would refuse to leave a member behind in town now, or an empty list.

    The checks, in order: an unknown member, a retainer or a companion who stands, a member who employs a retainer
    in the party, and a party in which no player character would stand afterwards. The handler and the player view's
    `town_leave_behind_rejections` both ask this. The check reads state and takes no draw.
    """
    party: Party = session.party
    if not _control._is_member(party, member_id):
        return _control._unknown_member(member_id)
    kind = party.kind_of(member_id)
    if kind is not MemberKind.PLAYER_CHARACTER and _stands(party.member(member_id)):
        return [
            Rejection(code="party.leave_behind.still_standing", params={"character": member_id, "kind": kind.value})
        ]
    retainers = tuple(_control._member_id(retainer) for retainer in party.retainers_of(member_id))
    if retainers:
        return [
            Rejection(
                code="party.leave_behind.employs_retainers", params={"character": member_id, "retainers": retainers}
            )
        ]
    if not _player_character_stands(session, without=member_id):
        return [Rejection(code="party.leave_behind.last_player_character", params={"character": member_id})]
    return []


def _town_leave_behind_rejections(session) -> dict[str, tuple[Rejection, ...]]:
    """The view's `town_leave_behind_rejections`: what a `LeaveBehind` of each member would get now.

    Every member has an entry, a companion the referee controls included. The answer reads each member's kind,
    whether they're dead or turned to stone, who they employ, and who else stands, all of which the players see.
    """
    if session.mode not in LeaveBehind.allowed_modes:
        return {}
    ids = [_control._member_id(member) for member in session.party.members]
    return {member_id: tuple(_leave_behind_rejections(session, member_id)) for member_id in ids}


def _handle_leave_behind(session, command: LeaveBehind) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import _remove_one_member

    rejections = _leave_behind_rejections(session, command.character_id)
    if rejections:
        return rejections, []
    party: Party = session.party
    member = party.member(command.character_id)
    reason = MemberLeaveReason.RETIRED if _stands(member) else MemberLeaveReason.LEFT_BEHIND
    passed_on = _control._pass_on_companions(session, command.character_id)
    events = _remove_one_member(session, member, None, removed_with=None, reason=reason)
    return [], [*events, *passed_on]


# ---------------------------------------------------------------------------- the recruit


def _roll_recruit_rejections(session) -> list[Rejection]:
    """Why the session would refuse to roll a recruit in town now, or an empty list.

    The checks, in order: a party that already has as many living player characters as the adventure's
    `PartySpec.max_size`, and a party at the session's limit on members (`_party_full`). An enrolment asks the same
    checks first. It reads state and takes no draw.
    """
    full = _player_characters_full(session) or _party_full(session)
    return [] if full is None else [full]


def _player_characters_full(session) -> Rejection | None:
    """The refusal of a living player character more than the adventure's `PartySpec.max_size`, or `None`."""
    party: Party = session.party
    spec = session.adventure.party
    if spec is None or spec.max_size is None:
        return None
    kinds = [party.kind_of(_control._member_id(member)) for member in party.living_members()]
    living = kinds.count(MemberKind.PLAYER_CHARACTER)
    if living < spec.max_size:
        return None
    return Rejection(code="town.recruit.party_full", params={"player_characters": living, "limit": spec.max_size})


def _town_roll_recruit_rejections(session) -> tuple[Rejection, ...]:
    """The view's `town_roll_recruit_rejections`, empty in a mode that refuses every `RollRecruit`."""
    return tuple(_roll_recruit_rejections(session)) if session.mode in RollRecruit.allowed_modes else ()


def _handle_roll_recruit(session, command: RollRecruit) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import RECRUIT_STREAM

    rejections = _roll_recruit_rejections(session)
    if rejections:
        return rejections, []
    events, _ = session.advance_turns(TURNS_PER_DAY)
    # Every refusal is behind us, so a refused roll doesn't create the stream.
    stream = session.streams.get(RECRUIT_STREAM)
    session.town_recruit = roll_ability_scores(stream, method=session.ruleset.ability_score_method)
    events.append(RecruitRolledEvent(ability_rolls=session.town_recruit))
    return [], events


def _enrol_class_check(session, class_id: str) -> tuple[ClassDefinition | None, list[Rejection]]:
    """Return the class an enrolment names, or the reason the session refuses the recruit that class.

    The checks, in order: `_roll_recruit_rejections` for the two limits on the party, no recruit held, a class id that
    names no built-in class with a first level, and the class's ability score requirements. The class's choices play no
    part.
    """
    rejections = _roll_recruit_rejections(session)
    if rejections:
        return None, rejections
    if session.town_recruit is None:
        return None, [Rejection(code="town.recruit.none_held")]
    definition = next((known for known in _adventuring_classes() if known.id == class_id), None)
    if definition is None:
        return None, [Rejection(code="creation.class.unknown", params={"class": class_id})]
    rejections = validate_class_choice(session.town_recruit.scores, definition)
    return (None, rejections) if rejections else (definition, [])


def _town_enrol_recruit_rejections(session) -> dict[str, tuple[Rejection, ...]]:
    """The view's `town_enrol_recruit_rejections`: what an `EnrolRecruit` in each class would get now.

    It's empty while no recruit waits, because every class would have the same answer.
    """
    if session.mode not in EnrolRecruit.allowed_modes or session.town_recruit is None:
        return {}
    return {
        definition.id: tuple(_enrol_class_check(session, definition.id)[1]) for definition in _adventuring_classes()
    }


def _enrol_choice_rejections(session, command: EnrolRecruit, definition: ClassDefinition) -> list[Rejection]:
    """Return every fault in the choices the class asks for: the trade, the spell book, and the languages.

    The number of languages depends on the INT the trade leaves, so a trade the rules forbid is reported without them.
    """
    scores: dict[AbilityScore, int] = session.town_recruit.scores
    rejections: list[Rejection] = []
    if command.adjustment is not None:
        trade = (command.adjustment, definition.prime_requisites, definition.may_not_lower)
        rejections = validate_adjustment(scores, *trade)
        if not rejections:
            scores = apply_adjustment(scores, *trade)
    legal_trade = not rejections
    rejections.extend(validate_starting_spells(definition, session.effective_spells, command.starting_spell_ids))
    if legal_trade:
        rejections.extend(validate_extra_languages(definition, scores[AbilityScore.INT], command.extra_languages))
    return rejections


def _handle_enrol_recruit(session, command: EnrolRecruit) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import RECRUIT_STREAM, _join_party

    definition, rejections = _enrol_class_check(session, command.class_id)
    if definition is None:
        return rejections, []
    rejections = _enrol_choice_rejections(session, command, definition)
    if rejections:
        return rejections, []
    # Every refusal is behind us, so the hit die is the command's first draw.
    created = create_character(
        name=command.name,
        class_id=command.class_id,
        alignment=command.alignment,
        ruleset=session.ruleset,
        stream=session.streams.get(RECRUIT_STREAM),
        adjustment=command.adjustment,
        starting_spell_ids=command.starting_spell_ids,
        spell_catalog=session.effective_spells,
        extra_languages=command.extra_languages,
        ability_rolls=session.town_recruit,
    )
    ready = [MemorizedSpell(spell_id=spell_id) for spell_id in command.starting_spell_ids]
    if ready:
        # As `generate_party` does, so a new caster can cast on the first day.
        memorize_spells(created.character, definition, session.effective_spells, ready)
    session.town_recruit = None
    member = _join_party(session, created.character)
    member_id = _control._member_id(member)
    return [], [
        MemberAddedEvent(
            character_id=member_id,
            name=member.name,
            class_id=member.class_id,
            level=member.level,
            kind=MemberKind.PLAYER_CHARACTER,
            controller_id=member_id,
        )
    ]


_HANDLERS = {
    LeaveBehind: _handle_leave_behind,
    RollRecruit: _handle_roll_recruit,
    EnrolRecruit: _handle_enrol_recruit,
}
