# Project governance

The project owner retains final authority over ownership, licensing, publication and appointment of permanent maintainers. During initial development the owner delegates technical decisions and verified private merges to the timeline format orchestrator. Permanent stewardship and a backup release contact must be recorded before public release.

## Changes

1. Start from the latest verified project branch. Give each change a narrow scope and a named acceptance case.
2. Keep the written contract, examples and implementation consistent. For a behavior change, identify affected clients, compatibility implications, expected diagnostics and any interchange loss.
3. Check the combined revision against the target. Preserve exact revisions, commands and results. Repeat the checks if integration changes the result. Require independent review for the integrated release candidate.
4. Merge verified changes privately. The owner separately authorizes public distribution, releases and any paid services.

A format version describes the semantics. Package versions identify implementations. Declare the supported format versions and capabilities before making a compatibility claim. Document incompatible changes and their migration path before adoption.
