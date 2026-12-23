"""e2b_code_interpreter's Sandbox and AsyncSandbox, on our code-interpreter template. Switch with one line:

    - from e2b_code_interpreter import Sandbox
    + from quietrobot_sandboxes.e2b_code_interpreter import Sandbox

The same as quietrobot_sandboxes.e2b, but a sandbox with no template named starts with NumPy, pandas and Matplotlib,
as E2B's does.
"""

from __future__ import annotations

from .e2b import *  # noqa: F403 (its __all__)
from .e2b import AsyncSandbox as _AsyncSandbox
from .e2b import Sandbox as _Sandbox
from .e2b import __all__  # noqa: F401


class Sandbox(_Sandbox):
    default_template = "code-interpreter"


class AsyncSandbox(_AsyncSandbox):
    default_template = "code-interpreter"
