# Data notebook

Claude analyzes a CSV inside a Quiet Robot sandbox, one Python cell at a time,
like a Jupyter notebook: variables persist between cells and charts are saved
to `./figures`. The data never leaves the sandbox except as the answer and the
charts, and the sandbox can reach PyPI and nothing else.

```sh
pip install -r requirements.txt
export QR_API_KEY=qr_live_...        # Dashboard → API keys
export ANTHROPIC_API_KEY=sk-ant-...
python notebook.py sales.csv "Which region grew fastest, and why might that be?"
```

Without Claude, the same kernel is one call away:

```python
from quietrobot_sandboxes import Sandboxes

with Sandboxes().create() as sbx:
    sbx.run_code("import statistics\nxs = [3, 1, 4, 1, 5]")
    print(sbx.run_code("statistics.mean(xs)")["results"][0]["text"])   # 2.8
```

`run_code` returns printed output, the last expression's value (and its HTML
for pandas tables) and every matplotlib figure as a PNG. The code is part of
the command, so your policy rules and the audit log see each cell.
