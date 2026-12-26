"""Readable names for the sim's short keys of cars and tracks: "algarve gp" is Algarve, Grand Prix."""
import re

SCHEMA = "CREATE TABLE IF NOT EXISTS names (kind TEXT, key TEXT, name TEXT, layout TEXT, PRIMARY KEY(kind,key));"
BEFORE = re.compile(r"^(Circuit (de|of|Park) |Circuito de |Circuit |Aut[oó]dromo (Nazionale|Internacional do) |"
                    r"Motorsport Arena |WeatherTech Raceway (at )?)", re.I)
AFTER = re.compile(r"( International)?( Motor| Motorsports?)?( Racing)?( Circuit| Raceway| Racing Course| Course)$"
                   r"| Baden-Württemberg$", re.I)
MODES = {"Race": "Rennen", "Qualify": "Qualifying", "Open Qualify": "Qualifying", "Lone Qualify": "Qualifying",
         "Practice": "Training", "Open Practice": "Training", "Lone Practice": "Training",
         "Offline Testing": "Testfahrt", "Warmup": "Warm-up"}


def index(db):
    """Look the names up in the recordings, where a car or track has none yet."""
    for kind, column, name, layout in (
            ("car", "car", "'$.meta.CarScreenName'", "''"),
            ("track", "track", "'$.meta.TrackDisplayName'", "'$.meta.TrackConfigName'")):
        layout = layout if layout == "''" else f"MAX(json_extract(payload,{layout}))"
        with db:
            db.execute(f"""INSERT OR REPLACE INTO names SELECT ?, {column}, MAX(json_extract(payload,{name})), {layout}
                FROM files WHERE kind='IBT' AND error='' AND {column} NOT IN (SELECT key FROM names WHERE kind=? AND name!='')
                GROUP BY {column}""", (kind, kind))


def short(track):
    """The part of a track's name people say: Spa-Francorchamps, not Circuit de Spa-Francorchamps."""
    name = AFTER.sub("", BEFORE.sub("", track.strip())).strip()
    return name if len(name) > 3 else track.strip()


class Names:
    def __init__(self, db=None):
        self.known = {(kind, key): (name, layout or "") for kind, key, name, layout in
                      (db.execute("SELECT kind,key,name,layout FROM names") if db else ()) if name}

    def car(self, key):
        return self.known.get(("car", key), (key,))[0]

    def full(self, key):
        """The name of a track the way its layout is filed, see track_db.get_track_key()."""
        return " - ".join(part for part in self.known.get(("track", key), (key,)) if part)

    def track(self, key):
        """Name and layout. The app's own recordings have both in their key already."""
        if ("track", key) in self.known:
            name, layout = self.known["track", key]
        else:
            name, _, layout = key.replace("_", " ").partition(" - ")
            name = name.title() if name.islower() else name
        return short(name), layout
