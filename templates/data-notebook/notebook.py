"""A data notebook: Claude analyzes a CSV in a sandbox, notebook-style.

    export QR_API_KEY=qr_live_... ANTHROPIC_API_KEY=sk-ant-...
    python notebook.py sales.csv "Which region grew fastest, and why might that be?"

The CSV is copied into a sandbox with pandas and matplotlib. Claude runs
Python cells there; variables persist between cells like in Jupyter. Charts
are saved to ./figures and the answer is printed at the end. Your data stays
in the sandbox, which has no network access beyond package installs.
"""

import base64
import os
import sys

import anthropic
from anthropic import beta_tool
from quietrobot_sandboxes import Sandboxes

path = sys.argv[1] if len(sys.argv) > 1 else "data.csv"
question = " ".join(sys.argv[2:]) or "Describe this dataset and its most interesting patterns, with a chart or two."
os.makedirs("figures", exist_ok=True)

qr = Sandboxes()
sbx = qr.create(
    timeout_sec=1800,
    egress={"mode": "allowlist", "allow": ["pypi.org", "files.pythonhosted.org"]},
    metadata={"template": "data-notebook"},
)
print(f"sandbox {sbx.id}", file=sys.stderr)
figures = 0

try:
    name = os.path.basename(path)
    sbx.files.write(f"data/{name}", open(path, "rb").read())
    setup = sbx.exec("python3 -c 'import pandas, matplotlib' 2>/dev/null || pip install --quiet --user pandas matplotlib", timeout_ms=300_000)
    if setup["exitCode"] != 0:
        sys.exit("could not install pandas and matplotlib: " + (setup.get("stderr") or "")[-500:])

    @beta_tool
    def run_python(code: str) -> str:
        """Run a Python cell in the notebook. Variables persist between cells.
        The data is in /home/sandbox/data. pandas and matplotlib are installed;
        figures you draw are captured automatically (no need to call show or savefig).

        Args:
            code: The Python code to run.
        """
        global figures
        print(f"--- cell ---\n{code}\n", file=sys.stderr)
        r = sbx.run_code(code)
        parts = []
        if r["stdout"]:
            parts.append(r["stdout"][-10_000:])
        if r["stderr"]:
            parts.append("[stderr]\n" + r["stderr"][-4_000:])
        for x in r["results"]:
            if x.get("png"):
                figures += 1
                out = f"figures/figure-{figures}.png"
                with open(out, "wb") as f:
                    f.write(base64.b64decode(x["png"]))
                parts.append(f"[figure saved as {out}]")
            elif x.get("text"):
                parts.append("[result]\n" + x["text"][-10_000:])
        if r.get("error"):
            parts.append("[error]\n" + (r["error"]["traceback"] or r["error"]["value"])[-4_000:])
        return "\n".join(parts) or "(no output)"

    client = anthropic.Anthropic()
    runner = client.beta.messages.tool_runner(
        model="claude-opus-5-5",
        max_tokens=16000,
        output_config={"effort": "medium"},
        # If the model declines, the API reruns the turn on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        max_iterations=30,
        # Cache the conversation so far: each turn pays full price only for what is new.
        cache_control={"type": "ephemeral"},
        system=(
            "You are a data analyst working in a Python notebook. "
            f"The file is /home/sandbox/data/{name}. Load it, check its shape and types, then answer the question. "
            "Prefer short cells. Draw a chart when it helps. End with a plain-language answer of a few paragraphs, "
            "citing the numbers you found and naming the figure files you made."
        ),
        tools=[run_python],
        messages=[{"role": "user", "content": question}],
    )
    final = runner.until_done()
    if final.stop_reason == "refusal":
        print("The model declined this request.", file=sys.stderr)
    for block in final.content:
        if block.type == "text":
            print(block.text)
finally:
    sbx.destroy()
