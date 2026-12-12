# Open Timeline

Open Timeline is a portable timeline format for people and tools. The first demonstration will use a shot twice, pin its first appearance, trim the second, and change the default source. Reopening the edit must show the exact placements affected and the frames and sound they request.

This repository starts with the project terms. It has no installable release yet.

## Design direction

Use a constrained OpenTimelineIO profile with one source of truth. A compact, editable text view must preserve identity, timing, notes and unknown optional data through a round trip. Tools must refuse an edit that would discard data. A Python reference implementation will expose a versioned command-line protocol to other languages.

Reading and inspecting a timeline never executes referenced code. Hosts control media access, producer admission and rendering. The first milestone covers a small local example. Later conformance work covers richer compositions, alternatives and independent Python and JavaScript producers.

## Contributing

See [project governance](GOVERNANCE.md) for the review process and [licensing](LICENSE.md) for the terms of new contributions.
