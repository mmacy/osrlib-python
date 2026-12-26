"""The text the players read for an area, a feature, a keyed encounter, and the town, as the state makes it right now.

An area, a feature, a keyed encounter, and the town each have one authored `description` and, in `description_when`,
variants that replace it while a condition holds. A treasure cache can also have a `description_emptied`. Every reader
that shows one of these texts to the players goes through `_current_description`, so two surfaces can't show different
text for the same thing at the same moment.
"""

from osrlib.crawl._feature_handles import _setting_feature
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.dungeon import AreaSpec, FeatureSpec, KeyedEncounter


def _current_description(
    session, spec: AreaSpec | FeatureSpec | KeyedEncounter | TownSpec, feature_ref: str | None = None
) -> str:
    """Return the text the players read for an area, a feature, a keyed encounter, or the town, as the state stands now.

    A treasure cache that the party has emptied and that has a `description_emptied` reads that text, whatever else
    holds. Otherwise the text is the first variant of `description_when`, in the order written, whose condition
    holds, and when none does it is `description`. The function reads state: it draws nothing, spends no time, and
    changes nothing.

    Args:
        session (osrlib.crawl.session.GameSession): The running session, which evaluates each condition.
        spec: The area, feature, keyed encounter, or town to read.
        feature_ref: For a feature, its reference in `DungeonState.emptied_caches`, `"<dungeon>:<level>:<feature id>"`.
            It's ignored for everything else.

    Returns:
        The text for the players, which is empty when the author wrote none.
    """
    if (
        isinstance(spec, FeatureSpec)
        and spec.description_emptied
        and spec.kind == "treasure_cache"
        and feature_ref in session.dungeon_state.emptied_caches
    ):
        return spec.description_emptied
    setting = isinstance(spec, TownSpec) or (isinstance(spec, FeatureSpec) and _setting_feature(session, spec))
    for variant in spec.description_when:
        if session._condition_holds(variant.condition, setting=setting):
            return variant.text
    return spec.description
