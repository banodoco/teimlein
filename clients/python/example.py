"""Sample: the Café trim through the Python client (OCD-9).

Run against a *copy* of a café basis document (an applied batch
rewrites it):

    python3 clients/python/example.py /tmp/cafe-copy.json

Prints the batch response, then the inspect result at frame 72.
The request below is the Section 12.1 wire shape with the values
from ``corpus/cafe/ops/trim.json``; the client sends it verbatim
and makes no editing decision of its own.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import batch, inspect_doc  # noqa: E402

REQUEST = {
    "schema_version": 0,
    "profile_id": "provisional.open-timeline/otio-profile@0",
    "basis": {"document_id": "doc/cafe-twice", "basis_id": "C0"},
    "clock_policy": {
        "fps": {"num": "24", "den": "1", "unit": "frames_per_second"},
    },
    "operations": [
        {
            "id": "op1",
            "op": "trim_use",
            "target": "C0/picture/u2",
            "expected_duration": {"num": "72", "den": "1", "unit": "frames"},
            "duration": {"num": "60", "den": "1", "unit": "frames"},
        },
    ],
    "expected_reads": [
        {
            "path": "film/tracks[0]/items[1]/duration",
            "value": {"num": "72", "den": "1", "unit": "frames"},
        },
    ],
}


def main(argv):
    if len(argv) != 2:
        print("usage: example.py COPY-OF-CAFE-BASIS.json", file=sys.stderr)
        return 2
    response = batch(argv[1], REQUEST)
    print(json.dumps(response, ensure_ascii=False, indent=2))
    print(json.dumps(inspect_doc(argv[1], at=72), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
