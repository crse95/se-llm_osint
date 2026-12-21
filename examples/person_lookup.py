"""Person lookup. Same as the `llm-osint` command.

$ python examples/person_lookup.py "Jeff Bezos" --anchor "founder of Amazon" --ask "Summarize his career."
"""

import sys

from llm_osint.cli import main

if __name__ == "__main__":
    sys.exit(main())
