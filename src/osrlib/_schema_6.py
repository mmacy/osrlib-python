"""Upgrade the JSON in a flat save. Only play state changes. Authored content and the logs keep their ids."""

import re
from collections.abc import Iterator

from osrlib.core.items import COIN_VALUES_CP
from osrlib.crawl.states import _adventure_key
from osrlib.errors import ContentValidationError
from osrlib.versioning import _win_on_completion

__all__ = []


def _worth(member: dict) -> int:
    """Return the value of the member's coins and valuables in copper pieces."""
    pack = member.get("inventory", {})
    purse = pack.get("purse", {})
    coins = 0
    for coin, value in COIN_VALUES_CP.items():
        count = purse.get(coin, 0)
        if not isinstance(count, int):
            raise ContentValidationError(f"save purse {coin} must be a whole number")
        coins += count * value
    return coins + 100 * sum(piece["value_gp"] for piece in pack.get("valuables", ()))


def _baselines(party: dict, snapshot: int, written: dict) -> dict:
    """Recover omitted shares as schema 5 did, counting retainers' records before what everyone else carries."""
    records = {r["member_id"]: r.get("treasure_baseline_cp") for r in party.get("retainers", ())}
    known = {}
    carried = {}
    for member in party["members"]:
        key = member["id"]
        if records.get(key) is None:
            carried[key] = _worth(member)
        else:
            known[key] = records[key]
    room = max(0, snapshot)
    for shares in (known, carried):
        total = sum(shares.values())
        if total > room:
            for key, value in shares.items():
                shares[key] = value * room // total
        room -= sum(shares.values())
    # Recorded exceptions take precedence, even when the member carries less than they brought.
    inferred = known | carried
    return {member["id"]: inferred[member["id"]] for member in party["members"]} | written


def _expedition(old: dict) -> dict | None:
    """Open a missing trip at today's valuation and keep any defeats since the placement.

    Count all current members as participants because older saves don't record who joined in town.
    """
    snapshot = old.get("treasure_snapshot_cp")
    wages = old.get("adventure_wages_cp", 0)
    written = old.get("treasure_baselines_cp", {})
    defeated = old["defeated_monsters"]
    if not isinstance(defeated, list) or not isinstance(written, dict) or not isinstance(wages, int):
        raise ContentValidationError("invalid defeated_monsters, treasure_baselines_cp or adventure_wages_cp")
    if snapshot is None:
        if written or wages:
            raise ContentValidationError(
                "save has treasure_baselines_cp or adventure_wages_cp with no treasure_snapshot_cp"
            )
        if not defeated and old["dungeon_state"].get("location", {}).get("kind") != "dungeon":
            return None
        baselines = {member["id"]: _worth(member) for member in old["party"]["members"]}
        snapshot = sum(baselines.values())
    else:
        baselines = _baselines(old["party"], snapshot, written)
    return {
        "members": [member["id"] for member in old["party"]["members"]],
        "treasure_snapshot_cp": snapshot,
        "treasure_baselines_cp": baselines,
        "wages_cp": wages,
        "defeated_monsters": defeated,
    }


def _inventory(pack: dict) -> Iterator[tuple[str, dict, bool]]:
    """Yield the items in Inventory.all_instances order and the valuables, marking equipped items."""
    for item in pack.get("items", ()):
        if item.get("instance_type") == "magic_item":
            yield "magic-item", item, False
    for slot in ("worn_armour", "shield"):
        item = pack.get(slot)
        if item is not None and item.get("instance_type") == "magic_item":
            yield "magic-item", item, True
    for item in pack.get("wielded", ()):
        if item.get("instance_type") == "magic_item":
            yield "magic-item", item, True
    for item in pack.get("rings", ()):
        yield "magic-item", item, True
    for piece in pack.get("valuables", ()):
        yield "valuable", piece, False


def _treasure(old: dict) -> Iterator[dict]:
    """Yield loose treasure in a fixed order, including that of live and resting encounter groups."""
    dungeon = old["dungeon_state"]
    for field in ("piles", "generated_caches"):
        stores = dungeon.get(field, {})
        for key in sorted(stores):
            yield stores[key]
    keyed = dungeon.get("keyed_groups", {})
    groups = [group for key in sorted(keyed) for group in keyed[key]]
    if old.get("encounter") is not None:
        groups.extend(old["encounter"]["groups"])
    for group in groups:
        shares = group.get("member_treasure", {})
        for key in sorted(shares):
            yield shares[key]
        if group.get("group_treasure") is not None:
            yield group["group_treasure"]


def _items(old: dict, people: list[dict]) -> Iterator[tuple[str | None, str, dict, bool]]:
    """Yield each instance with its holder, kind and equipment status, the party first."""
    for person in people:
        for prefix, item, worn in _inventory(person.get("inventory", {})):
            yield person.get("id"), prefix, item, worn
    for bundle in _treasure(old):
        for item in bundle.get("magic_items", ()):
            yield None, "magic-item", item, False
        for piece in bundle.get("valuables", ()):
            yield None, "valuable", piece, False


_ALLOCATED = re.compile(
    r"(character|applicant|monster|npc|group|cache|effect|player-effect|magic-item|valuable)-([0-9]{4,13})"
)


def _reserve(counters: dict, key: str | None) -> None:
    """Advance the counter for an id the engine can issue, including one brought from another game."""
    if key and (match := _ALLOCATED.fullmatch(key)):
        prefix, digits = match.groups()
        if int(digits) > counters.get(prefix, 0):
            counters[prefix] = int(digits)


def _allocate(counters: dict, prefix: str) -> str:
    """Issue the next id in this namespace."""
    counters[prefix] = counters.get(prefix, 0) + 1
    return f"{prefix}-{counters[prefix]:04d}"


def _repair_references(old: dict, first: dict[tuple[str, str], str]) -> None:
    """Keep sword flames and declarations with the first matching item on their own bearer."""
    for effect in old["ledger"]["effects"]:
        definition = effect["definition"]
        params = definition.get("params", {})
        if definition["kind"] == "light" and params.get("source") == "sword":
            key = (effect["target_ref"], params.get("instance_id"))
            if key in first:
                params["instance_id"] = first[key]
    grid = (old.get("battle") or {}).get("grid")
    if grid and (current := grid.get("round")):
        for member, declaration in current.get("declarations", {}).items():
            key = (member, declaration.get("item_id"))
            if key in first:
                declaration["item_id"] = first[key]


def _worn_effects(item: dict, wearer: str | None, effects: dict, claimed: set[str]) -> None:
    """Keep only an equipped item's unclaimed effects on its wearer."""
    state = item.get("state", {})
    if "effect_ids" not in state:
        return
    kept = []
    keys = state.pop("effect_ids")
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        raise ContentValidationError("save item effect_ids must be a list of ids")
    for key in keys:
        effect = effects.get(key)
        if wearer is None or not effect or effect["target_ref"] != wearer or key in claimed:
            continue
        if effect["definition"]["kind"] in ("regeneration", "ring_of_weakness_onset"):
            kept.append(key)
            claimed.add(key)
    if kept:
        state["effect_ids"] = kept


def _repair_items(old: dict, people: list[dict], counters: dict, effects: dict) -> None:
    """Give repeated instances fresh ids without changing which item a member's reference selects."""
    seen: dict[str, set[str]] = {"magic-item": set(), "valuable": set()}
    first: dict[tuple[str, str], str] = {}
    claimed: set[str] = set()
    for holder, prefix, item, worn in _items(old, people):
        key = item["instance_id"]
        if key in seen[prefix]:
            item["instance_id"] = _allocate(counters, prefix)
        seen[prefix].add(item["instance_id"])
        if prefix == "magic-item":
            if holder is not None:
                first.setdefault((holder, key), item["instance_id"])
            _worn_effects(item, holder if worn else None, effects, claimed)
    _repair_references(old, first)


def _repair_grants(creature: dict, effects: dict, old: dict, counters: dict) -> None:
    """Remove grants from a different effect or creature. A statue gets its own permanent effect."""
    target = creature.get("id")

    def source(key: str) -> dict:
        effect = effects.get(key)
        return effect["definition"] if effect and effect["target_ref"] == target else {}

    conditions = creature.get("conditions", [])
    modifiers = creature.get("stat_modifiers", [])
    if not isinstance(conditions, list) or not isinstance(modifiers, list):
        raise ContentValidationError("save conditions and stat_modifiers must be lists")
    kept = []
    for record in conditions:
        key = record.get("effect_id")
        if not isinstance(record["condition"], str) or not isinstance(key, str | None):
            raise ContentValidationError("invalid condition or effect_id in save")
        if key is not None and source(key).get("condition") != record["condition"]:
            if record["condition"] != "petrified":
                continue
            record["effect_id"] = _allocate(counters, "effect")
            old["ledger"]["effects"].append(
                {
                    "effect_id": record["effect_id"],
                    "definition": {"kind": "petrification", "condition": "petrified", "permanent": True},
                    "target_ref": target,
                    "attached_round": old["clock_rounds"],
                }
            )
        kept.append(record)
    creature["conditions"] = kept
    kept = []
    for modifier in modifiers:
        if not isinstance(modifier["kind"], str) or not isinstance(modifier["effect_id"], str):
            raise ContentValidationError("invalid stat modifier kind or effect_id in save")
        spec = {key: value for key, value in modifier.items() if key != "effect_id"}
        if spec in source(modifier["effect_id"]).get("modifiers", ()):
            kept.append(modifier)
    creature["stat_modifiers"] = kept


def _repair_identities(old: dict) -> None:
    """Reserve all live ids before assigning any, without inspecting the logs or arbitrary listener data."""
    counters = old["allocator"].setdefault("counters", {})
    if any(not isinstance(count, int) or count < 0 for count in counters.values()):
        raise ContentValidationError("save id counters must be non-negative integers")
    applicants = old.get("hiring", {}).get("applicants", ())
    people = [*old["party"]["members"], *(a["character"] for a in applicants), *old["npcs"]]
    creatures = [*people, *old["monsters"]]
    ledger = old["ledger"].setdefault("effects", [])
    if not isinstance(ledger, list):
        raise ContentValidationError("save ledger effects must be a list")
    effects = {effect["effect_id"]: effect for effect in ledger}
    if len(effects) != len(ledger):
        raise ContentValidationError("save ledger has repeated effect ids")
    for creature in creatures:
        _reserve(counters, creature.get("id"))
        for field in ("conditions", "stat_modifiers"):
            for record in creature.get(field, ()):
                _reserve(counters, record.get("effect_id"))
    for applicant in applicants:
        _reserve(counters, applicant["id"])
    for group in (old.get("encounter") or {}).get("groups", ()):
        _reserve(counters, group["id"])
    for keys in (
        old["dungeon_state"].get("generated_caches", {}),
        old.get("joined_characters", {}).values(),
        effects,
        old.get("player_effect_ids", {}),
        old.get("player_effect_ids", {}).values(),
    ):
        for key in keys:
            _reserve(counters, key)
    for _, prefix, item, _ in _items(old, people):
        _reserve(counters, item["instance_id"])
        if prefix == "magic-item":
            for key in item.get("state", {}).get("effect_ids", ()):
                _reserve(counters, key)
    _repair_items(old, people, counters, effects)
    for creature in creatures:
        _repair_grants(creature, effects, old, counters)


def _by_id(entries: list, field: str) -> dict:
    """Index a list by id without silently dropping invalid or duplicate entries."""
    if not isinstance(entries, list):
        raise ContentValidationError(f"save {field} must be a list")
    indexed = {entry["id"]: entry for entry in entries}
    if len(entries) != len(indexed) or not all(indexed):
        raise ContentValidationError(f"save {field} have a missing or repeated id")
    return indexed


def _fallen(old: dict) -> list[str]:
    """Record all member IDs if everyone is dead or petrified and the party has yet to win."""
    members = old["party"]["members"]
    down = {"dead", "petrified"}
    if old["mode"] == "victory" or not all(
        any(condition["condition"] in down for condition in member.get("conditions", ())) for member in members
    ):
        return []
    return [member["id"] for member in members]


def _conclusion(old: dict) -> dict:
    """Date an existing win to the saved round and credit the first concluding quest completed in the log."""
    if old["mode"] != "victory":
        return {}
    # `_win_on_completion` has marked the quests that conclude the adventure.
    concluding = {quest["id"] for quest in old["adventure"].get("quests", ()) if "wins_on" in quest}
    completed = (entry["quest_id"] for entry in old["command_log"] if entry.get("command_type") == "complete_quest")
    return {
        "concluded_by": next((quest_id for quest_id in completed if quest_id in concluding), None),
        "concluded_round": old["clock_rounds"],
        "won_round": old["clock_rounds"],
    }


def _party_state(old: dict) -> dict:
    """Move the starting hour and hiring reputation with the party."""
    exploration = old["exploration"]
    party = {
        "party": old["party"],
        "clock": {"rounds": old["clock_rounds"]},
        "start_hour": old["adventure"].get("start_hour", 8),
        "allocator": old["allocator"],
        "ledger": old["ledger"],
        "death_records": old["death_records"],
        "deprivation": old["deprivation"],
        "reputation": old.get("hiring", {}).get("reputation", {}),
        "expedition": _expedition(old),
        "fallen": _fallen(old),
        **{k: exploration[k] for k in ("turns_since_rest", "sleep_count", "last_prepared_sleep", "provisions_day")},
    }
    if "player_effect_ids" in old:
        party["player_effect_ids"] = old["player_effect_ids"]
    return party


def _town(old: dict) -> dict:
    """Keep the applicants, departed candidates, ill will and recruit in the adventure's town."""
    hiring = old.get("hiring", {})
    return {
        "applicants": hiring.get("applicants", []),
        "departed_candidates": hiring.get("departed_candidates", []),
        "ill_will": hiring.get("ill_will", False),
        "recruit": old.get("town_recruit"),
    }


def _adventure_state(old: dict, key: str) -> dict:
    """Index the creatures and keep local exploration and progress with this adventure."""
    exploration = old["exploration"]
    return {
        "key": key,
        "dungeon": old["dungeon_state"],
        "monsters": _by_id(old["monsters"], "monsters"),
        "npcs": _by_id(old["npcs"], "npcs"),
        "flags": old["flags"],
        "listener_state": old["listener_state"],
        **_conclusion(old),
        **{k: old[k] for k in ("flag_rounds", "fired_triggers", "journal", "quests", "joined_characters") if k in old},
        **{
            k: exploration[k]
            for k in ("odometer_thirds", "wandering_counter", "noise_since_check", "alerted_areas", "heard_areas")
        },
    }


def _blocks(old: dict) -> dict:
    """Split a private copy of the old payload into the five blocks."""
    _repair_identities(old)
    adventure = old["adventure"]
    _win_on_completion(adventure)
    key = _adventure_key(adventure["name"])
    run_fields = (
        "master_seed",
        "ruleset",
        "mode",
        "player_handle_key",
        "rng_streams",
        "command_log",
        "event_log",
        "held_commands",
        "encounter",
        "battle",
    )
    return {
        "party_state": _party_state(old),
        "setting_state": {"towns": {key: _town(old)}},
        "adventure_state": _adventure_state(old, key),
        "adventure": adventure,
        "run": {k: old[k] for k in run_fields if k in old},
    }
