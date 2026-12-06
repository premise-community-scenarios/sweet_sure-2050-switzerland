"""Build a conventional gasoline hybrid recipe."""

import sys

from build_conventional_hybrid import main

if __name__ == "__main__":
    main(["gasoline", *sys.argv[1:]])
