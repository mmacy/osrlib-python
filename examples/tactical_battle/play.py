"""The player's side of the battle, which turns typed commands into session commands.

Every choice the player is offered comes from the tactical previews, and every command sent is built from an option
the preview gave. The app never judges a choice itself. When the preview has no option for what the player typed, the
app prints the reason and suggests `opts`, and when the session refuses a command, the app prints the rejection codes.
"""

from collections.abc import Callable

from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    Command,
    CommandResult,
    DeclareTacticalRound,
    EndTacticalTurn,
    MoveCombatant,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import (
    TacticalMagicOption,
    TacticalTurnPreview,
    preview_tactical_area,
    preview_tactical_declaration,
    preview_tactical_turn,
)
from osrlib.crawl.views import TacticalView
from osrlib.messages import format_message

from .draw import draw, member_handles, monster_handle

HELP = """Commands (N is a member's number, T a monster's letter, X,Y a square):
  map                     draw the battlefield again
  opts [N]                list what N, or everyone, may declare or do now
  declare N WHAT          before a round: a spell (add reversed for its reversed form), a scroll, a slow weapon,
                          withdraw, retreat, avert, or mirror
  round                   open the round with the declarations made
  move N X,Y              move N to a square
  attack N T [WEAPON]     attack a monster, or strike or shoot at a body
  stab N T                back-stab a monster
  open N [SIDE]           open the door on that side of N's square (n, e, s, or w)
  close N [SIDE]          close it
  leave N EXIT            leave the battle by an exit, such as 10,2:north
  hide N                  hide in shadows
  cast N [USAGE] [T | X,Y [X,Y]]
                          cast the declared spell at a creature, or aim it at a square; name the usage
                          when the spell has more than one, such as hd_budget for sleep
  use N ITEM [T | X,Y]    use a magic item, scroll, or flask
  turn N                  turn undead
  give N ITEM M           hand an item to member M
  wake N M                wake member M
  end [N]                 end N's turn, or the turn of everyone who may act
  delay N                 delay N's turn (individual initiative only)
  quit                    stop playing"""

_VERBS = {line.split()[0] for line in HELP.splitlines()[1:] if not line.startswith("    ")}
_SIDES = {"n": "north", "e": "east", "s": "south", "w": "west"}
_DECLARE_WORDS = {"withdraw": "fighting_withdrawal", "retreat": "retreat", "avert": "avert_eyes", "mirror": "mirror"}


class Refusal(Exception):
    """A line the app can't turn into a command, with the reason to print."""


# --8<-- [start:run]
def run(session: GameSession, command: Command) -> CommandResult:
    """Executes a command and prints the players' copy of every event it returns, or its rejection codes.

    The monsters' turns run inside the party's commands, so their moves and attacks come back in the same result.
    """
    result = session.execute(command)
    if not result.accepted:
        print("  (refused: " + ", ".join(rejection.code for rejection in result.rejections) + ")")
    for event in result.events:
        copy = player_copy(event)
        if copy is not None:
            print("  " + format_message(copy))
    return result


# --8<-- [end:run]


class Battle:
    """The player's half of a tactical battle: the declarations so far and the parser for typed commands.

    Args:
        session: A session in `tactical` mode.
        read: Reads the next line of input, for the confirmation an aimed area asks for.
    """

    def __init__(self, session: GameSession, read: Callable[[str], str]) -> None:
        """Starts with no declarations."""
        self.session = session
        self.read = read
        self.declarations: dict[str, TacticalDeclaration] = {}

    def tactical(self) -> TacticalView:
        """Returns the player view of the battle."""
        encounter = self.session.view(Visibility.PLAYER).encounter
        assert encounter is not None and encounter.tactical is not None
        return encounter.tactical

    def show_map(self, area: tuple[tuple[int, int], ...] = ()) -> None:
        """Prints the battlefield and its legend."""
        view = self.session.view(Visibility.PLAYER)
        assert view.encounter is not None
        print("\n".join(draw(view.encounter, view.party, area)))

    # --8<-- [start:status]
    def show_status(self) -> None:
        """Prints where the round stands: who may act, with their movement left, and the party's phase."""
        tactical = self.tactical()
        handles = member_handles(self.session.view(Visibility.PLAYER).party)
        if not tactical.round_open:
            declared = ", ".join(
                f"{handles[member_id]} {d.spell_id or d.move or d.weapon_id or d.gaze_defense or d.item_id}"
                for member_id, d in self.declarations.items()
            )
            print(f"[between rounds] declared: {declared or 'nothing'}; type round to begin")
            return
        acting = ", ".join(
            f"{handles[member_id]} ({tactical.movement_left.get(member_id, 0)} move)" for member_id in tactical.acting
        )
        phase = f", phase {tactical.phase}" if tactical.phase else ""
        print(f"[round {tactical.round}{phase}] may act: {acting or 'nobody'}")

    # --8<-- [end:status]

    def member(self, token: str) -> str:
        """Returns the id of the member whose handle is `token`."""
        view = self.session.view(Visibility.PLAYER)
        for member_id, handle in member_handles(view.party).items():
            if handle == token:
                return member_id
        raise Refusal(f"no member {token!r}")

    def creature(self, token: str) -> str:
        """Returns the id of the member or the monster whose handle is `token`, among those the party sees."""
        if token.isdigit():
            return self.member(token)
        tactical = self.tactical()
        for combatant_id in [
            *(combatant.id for combatant in tactical.combatants),
            *(body.id for body in tactical.bodies),
        ]:
            if not combatant_id.startswith("character") and monster_handle(combatant_id) == token:
                return combatant_id
        raise Refusal(f"no creature {token!r} in sight")

    def preview(self, member_id: str) -> TacticalTurnPreview:
        """Returns the member's turn preview, or refuses with the rejection any command for them would get."""
        preview = preview_tactical_turn(self.session, member_id)
        if preview.rejection is not None:
            raise Refusal(f"refused: {preview.rejection.code}")
        return preview

    def show_options(self, member_id: str) -> None:
        """Prints what a member may declare between rounds, or do now during a round."""
        handle = member_handles(self.session.view(Visibility.PLAYER).party)[member_id]
        if not self.tactical().round_open:
            option = next(
                (
                    entry
                    for entry in preview_tactical_declaration(self.session).members
                    if entry.character_id == member_id
                ),
                None,
            )
            if option is None:
                print(f"  {handle}: can't declare")
                return
            words = [spell.spell_id + (" reversed" if spell.reversed else "") for spell in option.spells]
            words += [*option.scrolls, *option.slow_weapons]
            words += [word for word, move in _DECLARE_WORDS.items() if move in (*option.moves, *option.gaze_defenses)]
            print(f"  {handle} may declare: {', '.join(words)}")
            return
        preview = preview_tactical_turn(self.session, member_id)
        if preview.rejection is not None:
            print(f"  {handle}: {preview.rejection.code}")
            return
        lines = []
        if preview.moves:
            lines.append("move to " + " ".join(f"{x},{y}" for x, y in (move.square for move in preview.moves)))
        elif preview.move_rejection is not None:
            lines.append(f"no move ({preview.move_rejection.code})")
        lines += [f"leave {option.exit} from {option.square[0]},{option.square[1]}" for option in preview.exits]
        for attack in preview.attacks:
            line = f"attack {monster_handle(attack.target_id)} with {attack.weapon_id} ({attack.kind}"
            line += f", {attack.range_band} range)" if attack.range_band else ")"
            lines.append(
                line + (f"; stab {monster_handle(attack.target_id)} ({attack.back_stab})" if attack.back_stab else "")
            )
        lines += [
            f"attack body {monster_handle(option.target_id)} with {option.weapon_id} ({option.kind})"
            for option in preview.body_attacks
        ]
        lines += [f"{door.action.removesuffix('_door')} {door.door_side.value}" for door in preview.doors]
        lines += ["hide"] if preview.can_hide else []
        lines += [_describe_magic(magic, self._name) for magic in preview.magic]
        print(f"  {handle}: " + ("\n     ".join(lines) if lines else "may only end the turn"))

    # --8<-- [start:declare]
    def declare(self, member_id: str, word: str, reversed_form: bool) -> None:
        """Adds a declaration for the next round, if the declaration preview offers it.

        A spell or a scroll replaces the member's earlier spell or scroll, and the other kinds of declaration are
        kept beside it.
        """
        preview = preview_tactical_declaration(self.session)
        if preview.rejection is not None:
            raise Refusal(f"refused: {preview.rejection.code}")
        option = next((entry for entry in preview.members if entry.character_id == member_id), None)
        if option is None:
            raise Refusal("that member can't declare anything")
        current = self.declarations.get(member_id, TacticalDeclaration(character_id=member_id))
        spell = next(
            (choice for choice in option.spells if (choice.spell_id, choice.reversed) == (word, reversed_form)), None
        )
        if spell is not None:
            update = {"spell_id": spell.spell_id, "reversed": spell.reversed, "item_id": None}
        elif word in option.scrolls:
            update = {"spell_id": None, "reversed": False, "item_id": word}
        elif word in option.slow_weapons:
            update = {"weapon_id": word}
        elif _DECLARE_WORDS.get(word) in option.moves:
            update = {"move": _DECLARE_WORDS[word]}
        elif _DECLARE_WORDS.get(word) in option.gaze_defenses:
            update = {"gaze_defense": _DECLARE_WORDS[word]}
        else:
            raise Refusal(f"{word!r} isn't something this member may declare (try opts)")
        self.declarations[member_id] = current.model_copy(update=update)

    def open_round(self) -> Command:
        """Builds the round's `DeclareTacticalRound` and clears the declarations for the next one."""
        command = DeclareTacticalRound(declarations=tuple(self.declarations.values()))
        self.declarations = {}
        return command

    # --8<-- [end:declare]

    # --8<-- [start:move]
    def move(self, member_id: str, square: tuple[int, int]) -> Command:
        """Builds a move along the path the turn preview planned to the square."""
        preview = self.preview(member_id)
        path = preview.path(square)
        if path is None:
            raise Refusal(f"{square[0]},{square[1]} isn't a square this member can move to now (try opts)")
        return MoveCombatant(character_id=member_id, path=path)

    def leave(self, member_id: str, exit_key: str) -> Command:
        """Builds a move to the cheapest square beside the exit and across it."""
        preview = self.preview(member_id)
        options = [option for option in preview.exits if option.exit == exit_key]
        if not options:
            raise Refusal(f"{exit_key} isn't an exit this member can reach now (try opts)")
        option = min(options, key=lambda entry: entry.cost)
        path = preview.path(option.square, exit=option.exit)
        if path is None:
            raise Refusal(f"{exit_key} isn't an exit this member can reach now (try opts)")
        return MoveCombatant(character_id=member_id, path=path, exit=option.exit)

    # --8<-- [end:move]

    # --8<-- [start:attack]
    def attack(self, member_id: str, target_id: str, weapon_id: str | None, back_stab: bool) -> Command:
        """Builds an attack from the turn preview's option at the target, a monster or a body."""
        preview = self.preview(member_id)
        options = [*preview.attacks, *preview.body_attacks]
        options = [option for option in options if option.target_id == target_id]
        options = [option for option in options if weapon_id is None or option.weapon_id == weapon_id]
        if back_stab:
            options = [option for option in preview.attacks if option in options and option.back_stab is not None]
        if not options:
            raise Refusal("no such attack is open to this member now (try opts)")
        option = options[0]
        action = TacticalAction(
            character_id=member_id,
            action="attack",
            targets=(option.target_id,),
            weapon_id=option.weapon_id,
            ammunition_id=option.ammunition_id,
            back_stab=back_stab,
        )
        return TakeTacticalAction(action=action)

    # --8<-- [end:attack]

    def door(self, member_id: str, action: str, side: str | None) -> Command:
        """Builds a door action from the turn preview's door options."""
        options = [option for option in self.preview(member_id).doors if option.action == action]
        options = [option for option in options if side is None or option.door_side.value == _SIDES.get(side, side)]
        if not options:
            raise Refusal("no such door action is open to this member now (try opts)")
        option = options[0]
        return TakeTacticalAction(
            action=TacticalAction(character_id=member_id, action=option.action, door_side=option.door_side)
        )

    def hide(self, member_id: str) -> Command:
        """Builds a hide action, when the turn preview allows it."""
        if not self.preview(member_id).can_hide:
            raise Refusal("this member can't hide now")
        return TakeTacticalAction(action=TacticalAction(character_id=member_id, action="hide"))

    # --8<-- [start:magic]
    def magic(self, member_id: str, action: str, item_id: str | None, args: list[str]) -> Command | None:
        """Builds a magic action from the turn preview's option, with a target or an aim from the arguments.

        A first argument that names one of the option's usages, such as *sleep*'s `hd_budget`, chooses that usage.
        Before a cast or an item's use that names a creature or aims an area is sent, the app shows what
        [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] says it would take, with the squares
        an area covers drawn on the map, and sends it only when the player confirms.
        """
        options = [option for option in self.preview(member_id).magic if option.action == action]
        options = [option for option in options if item_id is None or option.item_id == item_id]
        if args and any(option.spell_mode == args[0] for option in options):
            mode, args = args[0], args[1:]
            options = [option for option in options if option.spell_mode == mode]
        if not options:
            raise Refusal(f"no {action} is open to this member now (try opts)")
        option = options[0]
        usages = list(dict.fromkeys(entry.spell_mode for entry in options if entry.spell_mode))
        if len(usages) > 1:
            raise Refusal(f"{option.spell_id or option.item_id} has more than one usage: {', '.join(usages)}; name one")
        fields = option.model_dump(include={"action", "spell_id", "spell_mode", "reversed", "item_id"})
        if option.aim is not None and args:
            aim, toward = _square(args[0]), _square(args[1]) if len(args) > 1 else None
            chosen = TacticalAction(character_id=member_id, aim=aim, toward=toward, **fields)
        elif args:
            target_id = self.creature(args[0])
            if target_id not in option.targets:
                raise Refusal("that creature isn't one this action can name now (try opts)")
            chosen = TacticalAction(character_id=member_id, targets=(target_id,), **fields)
        elif option.accepted_untargeted:
            return TakeTacticalAction(action=TacticalAction(character_id=member_id, **fields))
        elif option.rejection is not None:
            raise Refusal(f"refused: {option.rejection.code}")
        else:
            raise Refusal("name a target or aim at a square (try opts)")
        if action in ("give_item", "wake"):
            return TakeTacticalAction(action=chosen)
        area = preview_tactical_area(self.session, chosen)
        if area.rejections:
            raise Refusal("refused: " + ", ".join(rejection.code for rejection in area.rejections))
        if area.squares:
            self.show_map(area.squares)
        covers = "cover the squares marked * and " if area.squares else ""
        taken = " ".join(self._name(creature_id) for creature_id in area.affected) or "nobody the party sees"
        print(f"  {option.spell_id or option.item_id or action} would {covers}take: {taken}")
        if self.read("confirm? [y/n] ").strip().lower() not in ("y", "yes"):
            print("  (not sent)")
            return None
        return TakeTacticalAction(action=chosen)

    # --8<-- [end:magic]

    def _name(self, creature_id: str) -> str:
        if creature_id.startswith("character"):
            return member_handles(self.session.view(Visibility.PLAYER).party)[creature_id]
        return monster_handle(creature_id)

    # --8<-- [start:parse]
    def parse(self, verb: str, args: list[str]) -> Command | None:
        """Turns one typed command into a session command, or raises `Refusal` with the reason it can't."""
        if verb not in _VERBS:
            raise Refusal("unknown command (type help)")
        who = self.member(args[0]) if args and verb != "end" else None
        rest = args[1:]
        if verb == "declare" and who and rest:
            self.declare(who, rest[0], rest[1:2] == ["reversed"])
            return None
        if verb == "round":
            return self.open_round()
        if verb == "move" and who and rest:
            return self.move(who, _square(rest[0]))
        if verb == "leave" and who and rest:
            return self.leave(who, rest[0])
        if verb in ("attack", "stab") and who and rest:
            return self.attack(who, self.creature(rest[0]), rest[1] if len(rest) > 1 else None, verb == "stab")
        if verb in ("open", "close") and who:
            return self.door(who, f"{verb}_door", rest[0] if rest else None)
        if verb == "hide" and who:
            return self.hide(who)
        if verb in ("cast", "turn", "wake") and who:
            return self.magic(who, "turn_undead" if verb == "turn" else verb, None, rest)
        if verb in ("use", "give") and who and rest:
            return self.magic(who, "use_item" if verb == "use" else "give_item", rest[0], rest[1:])
        if verb == "end":
            return EndTacticalTurn(character_id=self.member(args[0]) if args else None)
        if verb == "delay" and who:
            return EndTacticalTurn(character_id=who, delay=True)
        raise Refusal(f"{verb} needs more (type help)")

    # --8<-- [end:parse]


def _square(token: str) -> tuple[int, int]:
    """Reads a square typed as `X,Y`."""
    try:
        x, y = token.split(",")
        return int(x), int(y)
    except ValueError:
        raise Refusal(f"{token!r} isn't a square; type it as X,Y") from None


def _describe_magic(option: TacticalMagicOption, name_of: Callable[[str], str]) -> str:
    """Describes a magic option for the options list."""
    verb = {"use_item": "use", "turn_undead": "turn", "give_item": "give"}.get(option.action, option.action)
    name = " ".join(word for word in (verb, option.item_id, option.spell_id, option.spell_mode) if word)
    if option.aim is not None:
        reach = f" within {option.aim.range_feet}'" if option.aim.range_feet else ""
        return f"{name} at a square ({option.aim.kind}{reach})"
    if option.targets:
        return f"{name} at " + " ".join(name_of(target) for target in option.targets)
    if option.accepted_untargeted:
        return name
    return f"{name}: not now ({option.rejection.code if option.rejection else 'no target'})"
