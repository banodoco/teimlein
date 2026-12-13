# Python client sample (OCD-9)

One implementation, driven from Python through the existing CLI.
`client.py` imports no `open_timeline` logic: it sends one
Section 12 batch request as JSON to
`python -m open_timeline.edit batch PATH` and parses the JSON
response, and runs inspect queries the same way. It reimplements
no editing rule and builds no OTIO object or metadata patch.

```python
from client import batch, inspect_doc

response = batch("copy-of-cafe.json", REQUEST)  # REQUEST: Section 12.1 dict
assert response["status"] == "applied"
result = response["results"][0]
# Check both, per OCD-9d: scoped ids and the per-result windows.
assert result["changed_ids"] == ["C0/picture/gap/trailing", "C0/picture/u2"]
assert result["windows"][0]["after"]["end"] == {"num": "132", "den": "1", "unit": "frames"}

at72 = inspect_doc("copy-of-cafe.json", at=72)
```

Run the sample against a copy of the café basis (an applied batch
rewrites its argument):

    cp corpus/cafe/inputs/basis.json /tmp/cafe.json
    python3 clients/python/example.py /tmp/cafe.json

See `../DECISION.md` for the CLI-versus-bindings-versus-browser
decision and the measured costs.
