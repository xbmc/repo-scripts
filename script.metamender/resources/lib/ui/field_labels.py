"""The string id of each field's name, as Details and the Choose image
picker show it.

Kept apart from ui/details_model, which imports service/details: the picker
is reached from service/details, so taking the names from details_model
would import it in a cycle.

Logging: none.
"""
from __future__ import annotations

FIELD_LABELS = {
    "plot": 32511, "title": 32512, "rating": 32513, "runtime": 32514,
    "director": 32515, "writer": 32516, "genre": 32517, "studio": 32518,
    "country": 32519, "tagline": 32520, "trailer": 32521, "firstaired": 32522,
    "mpaa": 32523, "poster": 32719, "thumb": 32720, "fanart": 32744,
    "clearlogo": 32755, "keyart": 32756, "landscape": 32757, "banner": 32758,
    "discart": 32759, "clearart": 32760, "characterart": 32761,
}
