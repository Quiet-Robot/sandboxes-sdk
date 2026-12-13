"""Step 2: run the worker. Claude's tools now run in Quiet Robot sandboxes.

    export QR_API_KEY=qr_live_...
    export ANTHROPIC_ENVIRONMENT_ID=env_... ANTHROPIC_ENVIRONMENT_KEY=sk-ant-oat01-...
    python 2_worker.py

Leave it running. Each session gets its own sandbox, and each task shows as a
live run in the Agent Playground (the worker logs the link). Ctrl+C stops it.
"""

import asyncio
import logging

from managed_agents_quietrobot import QuietRobotWorker

logging.basicConfig(level=logging.INFO, format="%(message)s")
asyncio.run(QuietRobotWorker(template="python").run())
