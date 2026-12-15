"""python -m reviewsplit <command>: lines (the line classifier), changes (the change map). Later sessions add check, build and equal."""
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "lines":
        from . import lines
        return lines.main(rest)
    if cmd == "changes":
        from . import changes
        return changes.main(rest)
    print("unknown command: " + cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
