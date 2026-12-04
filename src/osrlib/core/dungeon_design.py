"""The dungeon design tables: the dungeon setting d6 and the example room traps.

The OSE SRD's "Designing a Dungeon" page gives a referee a d6 table of dungeon settings, such as a
crypt or a temple, and six example room traps, such as a pit or a falling block. osrlib compiles both
into its data, and [`load_dungeon_design_tables`][osrlib.data.load_dungeon_design_tables] returns
them as one [`DungeonDesignTables`][osrlib.core.dungeon_design.DungeonDesignTables]. You read them
while you author a dungeon, not during play.

The members, in the order you use them:

- [`DungeonDesignTables`][osrlib.core.dungeon_design.DungeonDesignTables] holds both tables and
  looks a row up by id.
- [`DungeonSettingRow`][osrlib.core.dungeon_design.DungeonSettingRow] is one row of the setting
  table. A setting changes nothing mechanical: it is a starting point for your own descriptions.
- [`RoomTrapExample`][osrlib.core.dungeon_design.RoomTrapExample] is one example room trap, with
  its effect in fields that map onto a [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect].
  [`stock_level`][osrlib.crawl.stocking.stock_level] turns one into a room
  [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] for each trap room it stocks.

The SRD leaves some values open, such as how deep the pit is, and osrlib fills them. Each example's
`overrides_applied` lists each such value, and the adaptations register on the documentation site
explains the reason for each.

Typical usage:

```python
from osrlib.data import load_dungeon_design_tables

tables = load_dungeon_design_tables()
print([row.id for row in tables.settings][:2])
# ['crypt_or_tomb_complex', 'natural_caverns']

pit = tables.room_trap("pit")
print(pit.name, pit.affects, pit.fall_feet)
# Pit party 10
```
"""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from osrlib.core.combat import _MAX_FALL_FEET
from osrlib.core.dice import parse
from osrlib.core.frozen import _Model
from osrlib.core.spells import SaveSpec

__all__ = [
    "DungeonDesignTables",
    "DungeonSettingRow",
    "RoomTrapExample",
]


class DungeonSettingRow(_Model):
    """One row of the SRD's d6 "Dungeon Setting" table, such as a crypt or a temple.

    Read one from [`DungeonDesignTables.settings`][osrlib.core.dungeon_design.DungeonDesignTables.settings],
    or look one up by id with
    [`DungeonDesignTables.setting`][osrlib.core.dungeon_design.DungeonDesignTables.setting]. The
    setting gives a dungeon its basic form, and you use it as a theme for the names and
    descriptions you write. No rule reads it.

    The model is frozen.

    Attributes:
        roll: The d6 result that selects this row.
        id: The row's id.
        name: The setting as the SRD prints it.
    """

    model_config = ConfigDict(frozen=True)

    roll: int = Field(ge=1, le=6)
    """The d6 result that selects this row, from 1 to 6. To roll the table yourself, take the row whose
    `roll` is `stream.randbelow(6) + 1`."""
    id: str
    """The row's id: the words of `name` before any parenthesis, lowercased and joined with underscores, such as
    `"crypt_or_tomb_complex"` or `"settlement"`."""
    name: str
    """The setting as the SRD prints it, such as `"Crypt or tomb complex"` or `"Settlement (e.g. stronghold, city)"`."""


class RoomTrapExample(_Model):
    """One of the SRD's six example room traps, with its effect as data.

    Read one from [`DungeonDesignTables.room_traps`][osrlib.core.dungeon_design.DungeonDesignTables.room_traps],
    or look one up by id with
    [`DungeonDesignTables.room_trap`][osrlib.core.dungeon_design.DungeonDesignTables.room_trap].
    [`stock_level`][osrlib.crawl.stocking.stock_level] picks one for each trap room and turns it into a
    [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] that springs when the party enters the room. To place
    one yourself, copy `damage_dice`, `save`, `kills`, `poison`, and `fall_feet` into a
    [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect], and set `affects` on the `TrapSpec`.

    The effect fields mean what the `TrapEffect` fields of the same names mean. An example with no
    effect fields set, the mist, springs and harms no one. The slide's effect is a move to a lower
    level, which the example can't specify, because only the dungeon you put it in has a level below.
    You supply that landing.

    The SRD's scything blade attacks, but a trap makes no attack roll in osrlib, so its 1d8 damage is
    automatic, under the SRD's rule that "Damage inflicted by a triggered trap is usually automatic,
    without an attack roll".

    The model is frozen.

    Attributes:
        roll: The example's number in the SRD's list.
        id: The example's id.
        name: The example's name as the SRD prints it.
        affects: Whom the trap hits.
        damage_dice: The damage the trap deals.
        save: The saving throw a victim rolls.
        kills: Whether the trap kills a victim who fails the save.
        poison: Whether the trap's kill is a death by poison.
        fall_feet: How far a victim falls.
        slide: Whether the trap sends the party to a lower level.
        overrides_applied: The fields whose values are osrlib's, not the SRD's.

    Raises:
        ContentValidationError: If `damage_dice` isn't a valid dice expression.
        ValueError: If `poison` is set without `kills`.
    """

    model_config = ConfigDict(frozen=True)

    roll: int = Field(ge=1, le=6)
    """The example's number in the SRD's list, from 1 to 6, so a d6 can pick one."""
    id: str
    """The example's id: `"falling_block"`, `"gas"`, `"mist"`, `"pit"`, `"scything_blade"`, or `"slide"`. Pass it in
    the `trap_examples` argument of [`stock_level`][osrlib.crawl.stocking.stock_level], and read it back from
    [`StockedRoom.trap_example`][osrlib.crawl.stocking.StockedRoom.trap_example]."""
    name: str
    """The example's name as the SRD prints it, such as `"Falling block"`."""
    affects: Literal["triggerer", "party"]
    """Whom the trap hits, the value for [`TrapSpec.affects`][osrlib.crawl.dungeon.TrapSpec.affects]:
    `"party"` for every living member, such as gas that fills the room, or `"triggerer"` for the first
    living member in marching order, such as a block that falls on one character."""
    damage_dice: str | None = None
    """The damage the trap deals, as a dice expression such as `"1d10"`, or `None` for a trap that deals none.
    Falling damage isn't here: it comes from `fall_feet`."""
    save: SaveSpec | None = None
    """The saving throw a victim rolls, with what passing it does, or `None` for a trap that allows none."""
    kills: bool = False
    """Whether the trap kills a victim who fails the save, such as the gas."""
    poison: bool = False
    """Whether the trap's kill is a death by poison. It is set only with `kills`."""
    fall_feet: Annotated[int, Field(ge=1, le=_MAX_FALL_FEET)] | None = None
    """How far a victim falls, in feet, or `None` for a trap with no fall. The fall deals 1d6 for each full
    10 feet, the SRD's falling rule."""
    slide: bool = False
    """Whether the trap sends the party to a lower level. Such a trap needs a landing on a level below, which
    you supply, so [`stock_level`][osrlib.crawl.stocking.stock_level] leaves it out when you pass no
    [`SlideLanding`][osrlib.crawl.stocking.SlideLanding]."""
    overrides_applied: tuple[str, ...] = ()
    """The fields whose values osrlib chose because the SRD's words leave them open, such as `("fall_feet",)`
    on the pit. Empty when every value comes from the SRD."""

    @field_validator("damage_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _poison_needs_kills(self) -> RoomTrapExample:
        if self.poison and not self.kills:
            raise ValueError("poison marks a trap's kill, so it needs kills=True")
        return self


class DungeonDesignTables(_Model):
    """The SRD's dungeon setting table and its example room traps, as one catalog.

    [`load_dungeon_design_tables`][osrlib.data.load_dungeon_design_tables] returns the compiled
    tables. Read [`settings`][osrlib.core.dungeon_design.DungeonDesignTables.settings] to offer a
    dungeon's theme, and [`room_traps`][osrlib.core.dungeon_design.DungeonDesignTables.room_traps]
    to see the traps that [`stock_level`][osrlib.crawl.stocking.stock_level] can place.

    The model is frozen, and the loader returns the same instance on every call.

    Attributes:
        settings: The rows of the "Dungeon Setting" table.
        room_traps: The example room traps.

    Raises:
        ValueError: If either table's rolls aren't 1 to 6 in order, or two rows of one table share an id.
    """

    model_config = ConfigDict(frozen=True)

    settings: tuple[DungeonSettingRow, ...]
    """The rows of the "Dungeon Setting" table, in d6 order, so `settings[roll - 1]` is the row for a roll."""
    room_traps: tuple[RoomTrapExample, ...]
    """The example room traps, in the SRD's order, so `room_traps[roll - 1]` is the example for a d6 roll."""

    @model_validator(mode="after")
    def _tables_cover_the_d6(self) -> DungeonDesignTables:
        for label, rows in (("settings", self.settings), ("room_traps", self.room_traps)):
            if [row.roll for row in rows] != list(range(1, 7)):
                raise ValueError(f"{label} rows must cover d6 rolls 1-6 in order")
            ids = [row.id for row in rows]
            if len(set(ids)) != len(ids):
                raise ValueError(f"{label} ids must be unique")
        return self

    def setting(self, setting_id: str) -> DungeonSettingRow:
        """Return the setting row with `setting_id`.

        Args:
            setting_id: A setting id, such as `"temple"`. Each row's
                [`id`][osrlib.core.dungeon_design.DungeonSettingRow.id] is one.

        Returns:
            The row.

        Raises:
            ValueError: If no row has that id.

        Examples:
            ```python
            from osrlib.data import load_dungeon_design_tables

            temple = load_dungeon_design_tables().setting("temple")
            print(temple.roll, temple.name)
            # 5 Temple
            ```
        """
        for row in self.settings:
            if row.id == setting_id:
                return row
        raise ValueError(f"unknown dungeon setting id {setting_id!r}")

    def room_trap(self, example_id: str) -> RoomTrapExample:
        """Return the example room trap with `example_id`.

        Use it to read what a trap that [`stock_level`][osrlib.crawl.stocking.stock_level] placed does,
        from the id in [`StockedRoom.trap_example`][osrlib.crawl.stocking.StockedRoom.trap_example].

        Args:
            example_id: An example id, such as `"gas"`. Each example's
                [`id`][osrlib.core.dungeon_design.RoomTrapExample.id] is one.

        Returns:
            The example.

        Raises:
            ValueError: If no example has that id.

        Examples:
            ```python
            from osrlib.data import load_dungeon_design_tables

            gas = load_dungeon_design_tables().room_trap("gas")
            print(gas.affects, gas.kills, gas.save.category)
            # party True death
            ```
        """
        for example in self.room_traps:
            if example.id == example_id:
                return example
        raise ValueError(f"unknown room trap example id {example_id!r}")
