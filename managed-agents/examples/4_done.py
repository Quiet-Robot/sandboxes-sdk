"""When you're done with a session: delete its sandbox and its files.

    python 4_done.py sesn_...
"""

import sys

from managed_agents_quietrobot import close_session

print("Deleted:", ", ".join(close_session(sys.argv[1])) or "nothing")
