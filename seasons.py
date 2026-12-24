"""The playlists of a group. One playlist is in use. A playlist can have dates, so it starts each year."""
import datetime
import re
import uuid

from captures import item_capture

# A show that continues after midnight keeps its playlist until this hour.
DAY_START_HOUR = 4


def show_day(now=None):
    return ((now or datetime.datetime.now()) - datetime.timedelta(hours=DAY_START_HOUR)).date()


def new_playlist(name):
    return {"id": uuid.uuid4().hex, "name": name}


def holders(group):
    """The dictionaries that hold playlist items: the group for the playlist in use, then the other playlists."""
    return [group, *(p for p in group["playlists"] if p["id"] != group["playlist_id"])]


def all_items(group):
    return [item for holder in holders(group) for item in holder["playlist"]]


def find(group, playlist_id):
    playlist = next((p for p in group["playlists"] if p["id"] == playlist_id), None)
    if not playlist:
        raise ValueError("Unknown playlist")
    return playlist


def items_of(group, playlist_id):
    return (group if playlist_id == group["playlist_id"] else find(group, playlist_id))["playlist"]


def set_items(group, playlist_id, items):
    if playlist_id == group["playlist_id"]:
        group["playlist"] = items
    else:
        group["playlists"] = [{**p, "playlist": items} if p["id"] == playlist_id else p for p in group["playlists"]]


def edit_playlists(group, edit, day):
    """Add, change, remove or use a playlist."""
    if not isinstance(edit, dict):
        raise ValueError("Invalid playlist edit")
    op = edit.get("op")
    if op == "add":
        group["playlists"] = [*group["playlists"], {**new_playlist(_name(edit)), **_dates(edit),
                                                    "playlist": _copies(group, edit.get("copy"))}]
    elif op in ("update", "remove", "use"):
        playlist = find(group, edit.get("id"))
        if op == "use":
            if not _can_play(group, playlist):
                raise ValueError(f"Add or turn on a scene in {playlist['name']} first")
            _use(group, playlist["id"])
            # The user's choice stays until the dates select a different playlist.
            group["season"] = _due(group, day)
            return
        if op == "remove" and playlist["id"] == group["playlist_id"]:
            raise ValueError("This playlist is in use. Use a different playlist before you delete it.")
        changed = [] if op == "remove" else [
            {**{k: v for k, v in playlist.items() if k not in ("start", "end")}, "name": _name(edit), **_dates(edit)}]
        index = group["playlists"].index(playlist)
        group["playlists"] = [*group["playlists"][:index], *changed, *group["playlists"][index + 1:]]
    else:
        raise ValueError("Invalid playlist operation")
    _check_overlap(group["playlists"])
    follow_dates(group, day)


def follow_dates(group, day):
    """Use the playlist that the date selects. Do nothing until the date selects a different playlist, so that
    a playlist that the user selects by hand stays in use. Wait while the selected playlist has no scenes."""
    season = _due(group, day)
    if season == group.get("season") or (season and not _can_play(group, find(group, season))):
        return
    group["season"] = season
    if season:
        _use(group, season)
    elif "start" in find(group, group["playlist_id"]):
        always = next((p["id"] for p in group["playlists"] if "start" not in p and _can_play(group, p)), None)
        if always:
            _use(group, always)


def _use(group, playlist_id):
    current = group["playlist_id"]
    if playlist_id == current:
        return
    items = items_of(group, playlist_id)
    group["playlists"] = [{k: v for k, v in p.items() if k != "playlist"} if p["id"] == playlist_id
                          else {**p, "playlist": group["playlist"]} if p["id"] == current else p
                          for p in group["playlists"]]
    group["playlist_id"], group["playlist"] = playlist_id, items


def _can_play(group, playlist):
    return any(item["enabled"] for item in items_of(group, playlist["id"]))


def _due(group, day):
    return next((p["id"] for p in group["playlists"] if _includes(p, f"{day:%m-%d}")), None)


def _includes(playlist, day):
    """True if the yearly dates include the MM-DD day. The dates can continue into the new year."""
    if "start" not in playlist:
        return False
    start, end = playlist["start"], playlist["end"]
    return start <= day <= end if start <= end else day >= start or day <= end


def _check_overlap(playlists):
    dated = [p for p in playlists if "start" in p]
    for index, first in enumerate(dated):
        for second in dated[index + 1:]:
            if _includes(first, second["start"]) or _includes(second, first["start"]):
                raise ValueError(f"The dates of {first['name']} and {second['name']} overlap")


def _name(edit):
    name = edit.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Give the playlist a name")
    return name.strip()[:40]


def _dates(edit):
    dates = {key: edit.get(key) for key in ("start", "end")}
    if not any(dates.values()):
        return {}
    for value in dates.values():
        if not isinstance(value, str) or not re.fullmatch(r"\d\d-\d\d", value):
            raise ValueError("Pick a start date and an end date")
        try:
            datetime.date.fromisoformat(f"2024-{value}")  # a leap year, so that February 29 is valid
        except ValueError:
            raise ValueError("Pick dates that are in the calendar") from None
    return dates


def _copies(group, playlist_id):
    """New items for a copied playlist. A copy uses the same video until the user records a new one."""
    copies = []
    for item in items_of(group, playlist_id) if playlist_id else []:
        video = item_capture(item)
        copies.append({**{k: v for k, v in item.items() if k not in ("capture", "legacy_capture")},
                       "id": uuid.uuid4().hex, **({"capture": video.name} if video else {})})
    return copies
