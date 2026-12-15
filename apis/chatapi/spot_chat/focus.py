""""show me Paris" moves the map to the place and builds no search.

The wording is read by the code, not the model: a request to look at a named place is a move of the view, which the
frontend makes (it looks the place up like any area). Only a place written with a capital letter counts, so "show me
cafes" and "show me Berlin cafes in Mitte" stay searches.

A message that is only a location is a move of the view too: coordinates alone or after "show me (where)",
"where is", "what is at" ("Show me where 50.935173, 6.953101 is at"), and "show me where <a place or an address> is".
Such a turn gets no tools, so nothing can be built for it (a 10 m circle with an invented "place" was searched).

More wordings of the same wish. Words before and after the request
("just", "and", "on the map", "auf der Karte", "sur la carte", "на карте"); the request in French, Spanish, Italian,
Russian and Ukrainian (their nouns are written in lower case, so the capital-letter test holds); "wo liegt" and the
other "where is" forms; "what is at <address>"; an address alone ("Kaiserstrasse 7, Troisdorf"); a place in a script
other than Latin ("show me Охрид"). Two wordings the code cannot tell from a search are left to the model
(`place_candidate`): a bare name typed as the first message ("Siegburg"), and German "zeig mir <Name>" (German nouns
start with a capital letter: "zeig mir Bäckereien" is a search).
"""

import re

# ---------------------------------------------------------------------------------------------------------------- #
# Words around the request
# ---------------------------------------------------------------------------------------------------------------- #

_LEAD_RE = re.compile(r"^\s*(?:(?:and|so|ok(?:ay)?|now|then|just|please|also|und|jetzt|bitte|dann|et|alors|"
                      r"maintenant|y|e|и|а|і|ну)\b[\s,:]+)+", re.IGNORECASE)
_MAP_WORDS = (r"(?:on|in) (?:the|a|my) map|auf der karte|in der karte|sur la carte|en el mapa|sulla (?:mappa|cartina)|"
              r"на карте|на мапі|στον χάρτη")
_TAIL_RE = re.compile(rf"(?:\s+(?:{_MAP_WORDS}))?(?:\s*,?\s*(?:please|bitte|s'il (?:te|vous) pla[iî]t|por favor|"
                      rf"per favore|пожалуйста|будь ласка))?\s*[.!?…]*\s*$", re.IGNORECASE)


def _bare(message: str) -> str:
    """The message without the filler words before and after the request ("and just ... on the map, please.")."""
    text = _LEAD_RE.sub("", message or "")
    return _TAIL_RE.sub("", text).strip()


def _named(text: str) -> bool:
    """Starts like a name as typed: a capital letter (any cased script), or a letter of a script without case."""
    first = text[:1]
    return first.isupper() or (first.isalpha() and not first.islower() and not first.isascii())


# ---------------------------------------------------------------------------------------------------------------- #
# Verbs: "show me X", "where is X", "what is at X"
# ---------------------------------------------------------------------------------------------------------------- #

_POLITE = (r"(?:(?:can|could|would|will) you(?: please)?\s+|(?:peux|pourrais)[- ]tu\s+|(?:pouvez|pourriez)[- ]vous\s+|"
           r"puedes\s+|puoi\s+|можешь\s+|можете\s+|можеш\s+)?")
_VERB = (rf"{_POLITE}(?:show me|show|take me to|go to|zoom (?:in )?(?:on|to)|pan to|jump to|fly to|"
         r"(?:centre|center) (?:the map )?(?:on|at)|move the map to|bring up|"
         r"montre[- ]moi|montrez[- ]moi|affiche|va à|allez à|emmène[- ]moi à|"
         r"muéstrame|muestra(?:me)?|ll[eé]vame a|ve a|"
         r"mostrami|portami a|vai a|"
         r"покажи(?:те)?(?: мне)?|покажіть(?: мені)?|покажи мені|перейди(?:те)? (?:к|на)|"
         r"δείξε μου)")
_PLACE = r"(?:the map (?:of|at)\s+|la carte (?:de|d')\s*)?(?P<place>\S.{0,59}?)"
_FOCUS_RE = re.compile(rf"^{_VERB}\s+{_PLACE}$", re.IGNORECASE)
# words that make it a search, not a place: a relation, a link to an object, a question about objects
_NOT_PLACE = re.compile(r"\b(?:in|near|with|within|around|next|close|and|or|from|of the|where|that|which|"
                        r"à côté|près|avec|autour|dans|cerca|con|junto|vicino|рядом|возле|около|с|в|біля|поруч)\b",
                        re.IGNORECASE)

_WHERE = (r"(?:(?:can you |could you )?show me where|where is|where[’']s|where are|where lies|"
          r"wo (?:liegt|befindet sich)|où (?:est|se trouve|sont|se situe)|"
          r"d[oó]nde (?:est[aá]|queda|se encuentra)|dov'è|dove (?:si trova|è)|"
          r"где(?: находится| находятся)?|де(?: знаходиться)?|πού (?:είναι|βρίσκεται))")
_WHERE_IS_RE = re.compile(rf"^{_WHERE}\s+(?P<place>.{{2,80}}?)(?:\s+(?:is|lies|are)(?:\s+(?:at|located))?)?$",
                          re.IGNORECASE)
_WHAT_AT = (r"(?:(?:can you |could you )?(?:tell me |show me )?(?:what is|what[’']s|what is there|whats) (?:at|on)|"
            r"was ist (?:an|in|bei|auf)|was befindet sich (?:an|in|bei)|"
            r"qu'est-ce qu'il y a (?:à|au)|qu'y a-t-il (?:à|au)|"
            r"qué hay en|cosa c'è (?:a|in)|что (?:находится )?(?:на|по адресу))")
_WHAT_AT_RE = re.compile(rf"^{_WHAT_AT}\s+(?P<place>.{{2,80}}?)$", re.IGNORECASE)

# a place named with a capital letter (also after "the"), or an address (a street with a house number)
_NAMED = re.compile(r"^(?:the\s+)?[A-ZÀ-Þ0-9]|\d+\s*[a-z]?\s*,|\b\d{4,5}\b")
# words that make it a search, not a place: an object to find, a relation, a question about objects
_SEARCHY = re.compile(r"\b(?:near|nearby|within|around|next to|close to|with|any|all|some|every|nearest|closest|"
                      r"the best|good|can I|I can|to (?:eat|buy|drink|park|sleep|stay)|nächste[nrs]?|beste[nrs]?|"
                      r"plus proche|meilleur|ближайш\w*)\b", re.IGNORECASE)

# ---------------------------------------------------------------------------------------------------------------- #
# Coordinates and addresses
# ---------------------------------------------------------------------------------------------------------------- #

# A latitude and a longitude in decimal degrees: "50.935173, 6.953101", "50.93 6.95", "-33.86;151.21".
_NUMBER = r"[-+]?\d{1,3}(?:\.\d+)?"
_COORDS = rf"(?P<lat>{_NUMBER})\s*[,; ]\s*(?P<lon>{_NUMBER})"
_ASK = (rf"(?:{_VERB}|{_WHERE}|{_WHAT_AT}|tell me|find|locate|zeig(?:e)? mir|geh(?:e)? zu|was ist (?:bei|an)|"
        r"go to)")
_POINT = r"(?:\s+(?:the (?:point|location|place|coordinates?)|die (?:koordinaten?|position|stelle)|les coordonnées))?"
_TAIL = r"(?:\s+(?:is|lies|are|liegt|ist))?(?:\s+(?:at|located))?"
_COORDS_RE = re.compile(rf"^(?:{_ASK}(?:\s+(?:where|what)(?:'s|\s+is)?)?{_POINT}\s+(?:at\s+|bei\s+)?)?\(?{_COORDS}\)?"
                        rf"{_TAIL}$", re.IGNORECASE)

# A street with a house number, alone or with its town: "Kaiserstrasse 7, Troisdorf", "Hohe Straße 1 Köln",
# "Poppelsdorfer Allee 1, 53115 Bonn", "12 Baker Street, London".
_STREET = (r"(?:stra(?:ß|ss)e|str\.?|weg|platz|allee|gasse|ring|damm|ufer|markt|wall|graben|pfad|steig|chaussee|"
           r"promenade|street|st\.?|road|rd\.?|avenue|ave\.?|lane|boulevard|blvd\.?|drive|square|rue|avenida|calle|"
           r"via|viale|piazza|plaza|улица|ул\.?|вулиця|вул\.?)")
# a house number first: English forms only ("2 Spielplätze am Ring" is a search)
_STREET_EN = r"(?:street|st\.?|road|rd\.?|avenue|ave\.?|lane|boulevard|blvd\.?|drive|square)\b"
_WORD = r"[^\W\d_][\w'.-]*"
_TOWN = rf"(?:\s*,\s*|\s+)(?:\d{{4,5}}\s+)?(?P<town>{_WORD}(?:[ -]{_WORD}){{0,3}})"
# 'Hauptstr. 5, Bonn' or '12 Baker Street, London'; the groups differ (street2, town2)
# because a name cannot repeat in one regex.
_ADDRESS_RE = re.compile(
    rf"^(?P<street>(?:{_WORD}\s+){{0,3}}(?:[^\W\d_][\w'.-]*?)?{_STREET})\s+\d{{1,4}}\s?[a-zA-Z]?(?:{_TOWN})?$"
    rf"|^\d{{1,4}}[a-zA-Z]?,?\s+(?P<street2>(?:{_WORD}\s+){{0,3}}{_STREET_EN})(?:{_TOWN.replace('town', 'town2')})?$",
    re.IGNORECASE)


def _coordinates(message: str) -> str | None:
    match = _COORDS_RE.match(message or "")
    if not match:
        return None
    lat, lon = float(match.group("lat")), float(match.group("lon"))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < 1e-9 and abs(lon) < 1e-9):
        return None
    if "." not in match.group("lat") + match.group("lon"):      # "show me 3 4" is no position
        return None
    return f"{match.group('lat').lstrip('+')}, {match.group('lon').lstrip('+')}"


def _plural_object(word: str) -> bool:
    """A word that is the plural of an object SPOT knows ("Restaurants", "cafes"): no part of a street's name."""
    from .descriptors import get_descriptors
    descriptors = get_descriptors()
    if not descriptors:
        return False
    return any(wrote.casefold() != name.casefold() and wrote.casefold().endswith("s")
               for name, wrote in descriptors.scan(word).objects)


def _address(text: str) -> str | None:
    """A street with a house number (and the town), as typed; None for anything else."""
    match = _ADDRESS_RE.match(text)
    if not match:
        return None
    street = match.group("street") or match.group("street2") or ""
    if not _named(street) or _SEARCHY.search(text) or _NOT_PLACE.search(street):
        return None
    # The words before the street's own word are part of its name ("Hohe Straße", "Poppelsdorfer
    # Allee"), each written as a name: a verb ("Show me Hauptstraße 5") or an object to find ("Restaurants
    # Kaiserstrasse 7") makes it something else
    if any(not _named(word) or _plural_object(word) for word in street.split()[:-1]):
        return None
    town = match.group("town") or match.group("town2")
    if town and (not _named(town) or _NOT_PLACE.search(town) or any(_plural_object(w) for w in town.split())):
        return None
    return " ".join(text.replace(" ,", ",").split())


def _place_text(raw: str) -> str:
    place = " ".join(raw.replace(",", ", ").split()).replace(" ,", ",").strip(" ,.")
    return re.sub(r"^the\s+", "", place, flags=re.IGNORECASE) if place[:4].lower() == "the " and \
        place[4:5].isupper() else place


def focus_place(message: str) -> str | None:
    """The place a message only asks to look at, or None."""
    text = _bare(message)
    coordinates = _coordinates(text)
    if coordinates:
        return coordinates
    for pattern in (_WHERE_IS_RE, _WHAT_AT_RE):
        match = pattern.match(text)
        if match:
            place = " ".join(match.group("place").split()).strip(" ,.")
            inner = _coordinates(place) or _address(place)
            if inner:
                return inner
            if pattern is _WHAT_AT_RE:                          # "what is at the station": a question, not a place
                return None
            if (_NAMED.search(place) or _named(place)) and not _SEARCHY.search(place) and 2 <= len(place) <= 80:
                return _place_text(place)
            return None
    match = _FOCUS_RE.match(text)
    if not match:
        return _address(text)      # an address alone, after the verbs ("show me <address>" is read by them)
    inner = _address(match.group("place").strip(" ,."))
    if inner:
        return inner
    place = _place_text(match.group("place"))
    # the capital letter is checked on the text as typed (the pattern ignores case for the verb)
    if not _named(place) or _NOT_PLACE.search(place) or not 2 <= len(place) <= 60 or len(place.split()) > 5:
        return None
    # "show me Bars", "Show me Italian restaurants" ask for objects
    # written with a capital letter, not for a place; the plural of an object SPOT knows makes it a search ("show
    # me Central Park" names one park and stays a place). Only a plural alone ("Bars") or written in
    # lower case ("Italian restaurants"); a name whose words are all capitalised stays a place ("Beverly Hills",
    # "Kew Gardens", "Parks Road")
    words = place.split()
    if any(_plural_object(word) and (len(words) == 1 or not _named(word)) for word in words):
        return None
    return place


# ---------------------------------------------------------------------------------------------------------------- #
# Left to the model: a bare name, German "zeig mir <Name>"
# ---------------------------------------------------------------------------------------------------------------- #

_CONNECT = r"(?:am|an der|im|in der|bei|upon|on|sur|de|del|di|la|le|an|ob der|vor der|-)"
_NAME_WORD = r"[^\W\d_][\w'.-]*"
_BARE_NAME_RE = re.compile(rf"^(?P<place>{_NAME_WORD}(?:(?:\s+{_CONNECT})?[\s-]+{_NAME_WORD}){{0,3}})$")
_GERMAN_SHOW_RE = re.compile(r"^(?:kannst du (?:mir )?)?(?:zeig(?:e)?|zeigen sie)(?: mir| uns)?\s+(?P<place>.{2,60}?)"
                             r"(?:\s+(?:an|her))?$", re.IGNORECASE)


# a greeting, thanks or a yes is no place
_NO_PLACE_WORDS = re.compile(r"^(?:hello|hi|hey|hallo|moin|servus|thanks?|thank you|danke(?: schön)?|merci|yes|no|ja|"
                             r"nein|ok(?:ay)?|help|hilfe|bonjour|salut|ciao|hola|gracias|grazie|oui|non|sí|"
                             r"привет|спасибо|да|нет|дякую|так|ні|γεια|ευχαριστώ)$", re.IGNORECASE)


def place_candidate(message: str, query_empty: bool) -> str | None:
    """A name the message may only ask to look at, which the code cannot tell from an object: a bare name as the
    message while there is no search yet ("Siegburg"; "Apotheken" is a search), or German "zeig mir <Name>".
    The model decides with the `show_on_map` tool; None when the code already knows (`focus_place`) or it is no
    name at all."""
    if focus_place(message):
        return None
    text = _bare(message)
    german = _GERMAN_SHOW_RE.match(text)
    if german:
        place = german.group("place").strip(" ,.")
        if _named(place) and not _NOT_PLACE.search(place) and not re.search(r"\b(?:alle|die|der|das|ein|eine)\b",
                                                                             place, re.IGNORECASE):
            return place
        return None
    if not query_empty or len(text) > 40:
        return None
    match = _BARE_NAME_RE.match(text)
    if not match or _NO_PLACE_WORDS.match(text):
        return None
    words = [w for w in re.split(r"[\s-]+", match.group("place")) if not re.fullmatch(_CONNECT, w, re.IGNORECASE)]
    # a script without capital letters says nothing about a name: then only a single word counts
    if not all(w[:1].isupper() for w in words) and not (len(words) == 1 and _named(words[0])):
        return None
    return match.group("place")


def _order_note(place: str) -> str:
    """For coordinates: which number was read as the latitude (a swapped pair is a valid point as well)."""
    found = re.fullmatch(rf"\s*({_NUMBER}), ({_NUMBER})\s*", place)
    if not found:
        return ""
    return (f" Coordinates are read as latitude {found.group(1)}, longitude {found.group(2)}: say so in a few words, "
            "so that the user notices a swapped pair.")


def focus_hint(message: str) -> str:
    """A note of the user turn: the map moves by itself, no search is built."""
    place = focus_place(message)
    if not place:
        return ""
    return (f"\n\nThe user only asks to look at \"{place}\": the map moves there by itself and marks it. Build no "
            "query and change nothing (you have no tools in this turn); answer in one short sentence, in the "
            "language of the user's message, that the map shows it, and say what they can search for there."
            f"{_order_note(place)}")


def place_hint(message: str, query_empty: bool) -> str:
    """A note of the user turn when the message may be only a place (the model decides, `show_on_map`)."""
    place = place_candidate(message, query_empty)
    if not place:
        return ""
    return (f"\n\nThe message may only name a place to look at (\"{place}\"). If it is a place (a town, district, "
            "street or address) and the chat gives no object to look for there, call show_on_map with it and no "
            "other tool: the map moves there; then say in one short sentence, in the user's language, that the map "
            "shows it and ask what to look for. If it names something to find, or answers your question about where to search, build the "
            "query as usual.")


# a place of the message's own ("... close to a tram stop in Düsseldorf" after a shown point is a new search there)
_OWN_PLACE_RE = re.compile(r"\b(?:[Ii]n|[Nn]ear|bei|à|en|von|of|from|в|у)\s+(?:the\s+|der\s+|dem\s+)?"
                           r"[A-ZÀ-ÞА-ЯЁІЇЄΑ-Ω]")
# a radius or "around there": what only makes sense around the place shown
_AROUND_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:m|km|ft|mi|metres?|meters?|feet|miles?)\b|\bnearby\b|"
                        r"\b(?:around|near|close to) (?:here|there|it|that)\b|\bin der nähe\b|\bim umkreis\b|"
                        r"\bà proximité\b|\bautour\b|\bрядом\b|\bпоблизу\b", re.IGNORECASE)


_TO_OBJECT_RE = re.compile(r"\d\s*(?:m|km|ft|mi|metres?|meters?|feet|miles?)\s+(?:of|from|to|von|vom|zum|zur|zu|"
                           r"de|du|des|от|від|di|da)\s+\w", re.IGNORECASE)


def after_focus_hint(message: str, earlier_user_messages: list[str], query_empty: bool) -> str:
    """The turn after a place was shown ("wo liegt 50.73, 7.09?" then "Bäckereien im Umkreis von 200 m"):
    a radius without a place of its own is around the place shown, which the model asked about instead."""
    if not query_empty or not earlier_user_messages or focus_place(message) or _OWN_PLACE_RE.search(message) \
            or not _AROUND_RE.search(message):
        return ""
    place = focus_place(earlier_user_messages[-1])
    # only a point: a town shown before is an area the user names ("in Aachen I mean"), and a distance to an
    # object ("within 200 m of a supermarket") is a relation, not a radius
    if not place or not re.fullmatch(rf"{_NUMBER}, {_NUMBER}", place) or _TO_OBJECT_RE.search(message):
        return ""
    return (f"\n\nThe user's previous message showed \"{place}\" on the map. If this message searches around it (a "
            "radius, 'nearby', 'around there') without naming another place, the area is a circle around it (type "
            f"circle, value \"{place}\", radius = the distance) and needs no question.")


def focus_reply(place: str) -> str:
    """The reply when the model wrote none for such a message."""
    order = re.fullmatch(rf"\s*({_NUMBER}), ({_NUMBER})\s*", place)
    read = f" (latitude {order.group(1)}, longitude {order.group(2)})" if order else ""
    return (f"The map now shows {place}{read}. Tell me what to look for there, for example \"cafes within 300 m\".")
