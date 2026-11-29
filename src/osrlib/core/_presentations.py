"""Checks for a value that a model states in two presentations, descending and ascending.

The SRD prints armour class in both presentations, like `AC 9 [10]`, and every pair adds up to 19. It prints an
attack in both too, like `THAC0 19 [0]`, and the attack bonus is 19 minus THAC0. Combat rolls against the descending
values, and a client that shows ascending values reads the others, so a model that carries both refuses a pair that
disagrees.
"""

_PRESENTATION_SUM = 19
"""What a descending value and its ascending presentation add up to, for armour class and for an attack."""


def _armour_class_disagreement(
    ac: int | None, ac_ascending: int | None, *, names: tuple[str, str] = ("ac", "ac_ascending")
) -> str:
    """Return what is wrong when both armour classes are set and they disagree, or an empty string."""
    if ac is None or ac_ascending is None or ac + ac_ascending == _PRESENTATION_SUM:
        return ""
    descending, ascending = names
    return (
        f"{descending} {ac} and {ascending} {ac_ascending} disagree: "
        f"{descending} {ac} is {ascending} {_PRESENTATION_SUM - ac}, because the two add up to {_PRESENTATION_SUM}"
    )


def _attack_bonus_disagreement(thac0: int, attack_bonus: int) -> str:
    """Return what is wrong when an attack bonus isn't 19 minus THAC0, or an empty string."""
    if thac0 + attack_bonus == _PRESENTATION_SUM:
        return ""
    return (
        f"thac0 {thac0} and attack_bonus {attack_bonus} disagree: "
        f"thac0 {thac0} is attack_bonus {_PRESENTATION_SUM - thac0}, "
        f"because attack_bonus is {_PRESENTATION_SUM} minus thac0"
    )
