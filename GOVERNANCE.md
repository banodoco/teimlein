# Project governance

The project owner retains final authority over ownership, licensing, publication and appointment of permanent maintainers. During initial development the owner delegates technical decisions to the timeline format orchestrator. On 12 December 2026 the owner authorized the orchestrator to merge verified Release 18 development changes into the public `release/18/plan-129` branch. This delegation is limited to that branch. The permanent steward is the Astrid owner, who owns the banodoco organization. The backup release contact is the sitting Release Lead of the current Astrid release, and then whoever the owner names as each later Lead. Contact goes through the banodoco/teimlein issue tracker. Both are recorded here by role, without personal details, as ruled on 13 December 2026 under the owner's delegation to the Release 18 Lead (banodoco/astrid-dev issue 4341, comment 7674480878).

## Changes

1. Start from the latest verified project branch. Give each change a narrow scope and a named acceptance case.
2. Keep the written contract, examples and implementation consistent. For a behavior change, identify affected clients, compatibility implications, expected diagnostics and any interchange loss.
3. Check the combined revision against the target. Preserve exact revisions, commands and results. Repeat the checks if integration changes the result. Require independent review for the integrated release candidate.
4. Before merging a development PR, verify the destination, scope, exact commit and passing checks. Record the evidence and recheck the merged result. Changes to `main`, package publication, releases, other distribution and paid services require separate owner authorization.

A format version describes the semantics. Package versions identify implementations. Declare the supported format versions and capabilities before making a compatibility claim. Document incompatible changes and their migration path before adoption.
