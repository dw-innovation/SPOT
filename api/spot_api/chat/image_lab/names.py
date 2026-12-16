"""Check object names against SPOT's descriptor table (the chat's own copy of the tag list).

For the hand lists and for mapping a model's scene: says per name whether it is a SPOT object
descriptor, which bundle it falls in (its first descriptor and tags), and the closest known names
when it is not.

Command line:
    python -m spot_api.chat.image_lab.names "cafe" "street lamp" "tram line"
"""

from __future__ import annotations

import argparse


def describe(name: str, descriptors) -> str:
    from .osm_check import bundle_tags

    if descriptors.knows_entity(name):
        return f"OK   {name!r}: {bundle_tags(descriptors, name)}"
    return f"--   {name!r} is no descriptor; closest: {', '.join(descriptors.suggest_entities(name, 6))}"


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="+")
    args = parser.parse_args(argv)
    from spot_api.chat.descriptors import get_descriptors

    descriptors = get_descriptors()
    for name in args.names:
        print(describe(name, descriptors))


if __name__ == "__main__":
    main()
