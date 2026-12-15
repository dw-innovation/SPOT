export const STRINGS = {
  noResultsTitle: "No results in search area",
  noResults: `No matching results in OpenStreetMap data within the search area. Try the following fixes:

((1)) Use different words and search again. For example, change 'restaurant' to 'pub' or specify the distance different, e.g. from 'within' to 'nearby'.

[[PROMPT_AGAIN_BUTTON]]

((2)) If you need help with finding relevant search terms, or want to propose new search terms use our [Tag Editor](https://tags.findthatspot.io)

((3)) If you know your ways with OSM tags, edit the search tags here:

[[DETECTED_ENTITIES]]`,
  areaExceedsLimitTitle: "Search area too large",
  areaExceedsLimit: "The search area is too large for this search: name a smaller area or zoom in.",
  noLocationsTitle: "Geocoding failed",
  noLocations:
    "We couldn't find any locations when geocoding the area you provided",
  spotQueryInvalidTitle: "System hick-up",
  spotQueryInvalid:
    "The model created incorrect output, please rephrase your search.",
  timeoutTitle: "Time out",
  timeout:
    "Sorry, we took too long, the system timed out. Try and reduce your search area.",
  terraIncognitaTitle: "Patience please",
  terraIncognita:
    "You are searching in an area that is not frequently searched, this search may take a little longer.",
  unauthenticatedTitle: "Unauthenticated",
  unauthenticated: `Unauthenticated. Please log in. 
    
  [[LOGIN_BUTTON]]`,
  unknownErrorTitle: "Something went wrong",
  unknownError:
    "The search could not be completed. Please try again; if it keeps failing, tell us with the feedback button.",
};
