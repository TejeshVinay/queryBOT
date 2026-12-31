---
name: rule-formulation
description: Interpret a provisional workbook rule and map stated grouping conditions to database attributes.
---
# Grouping rule formulation

Read the selected import row. Separate the stated business description from
conditions you can implement and facts you verified. Look up published business
definitions, search for physical attributes, and validate any join used.
Search the source's business documents when a term depends on a manual or
reference policy. Cite the document title and excerpt position when using it.

Identify the eligible population, record identifier, grouping attributes,
minimum group size, date boundaries, and handling of missing attributes. Ask
for clarification on any missing condition that can change group membership.
For text similarity, confirm the text column, the minimum shared-word
percentage and whether indirect matches should join a group. Transitive
linkage connects records through any chain of qualifying pairs. The threshold
uses shared distinct words divided by the distinct words across both texts.
Only propose this linkage after the user selects it.
Use stored embedding similarity only when the user identifies the approved
embedding source, column, dimensions, minimum cosine similarity and linkage.
An embedding must be a JSON array in the selected source. The rule does not
send records to an embedding provider.
Treat workbook labels such as approval and confidence as imported text. A rule
can become operational only through QueryBOT's approval process.
If the user specifies a required grouped fraction of eligible records, capture
it as minimum coverage. Keep that requirement distinct from workbook confidence
until the user defines how confidence is measured.

For agent-discovered rules, distinguish frequent population filters from membership conditions. Reserve one source execution for propose_grouping_rule, which previews the exact candidate using the deterministic governed executor. Assess coverage, unmatched reasons, group sizes, and overlap before presenting it. A preview is provisional until the saved immutable version has been validated and approved. If reviewed correction history exists, inspect_grouping_feedback and find_grouping_feedback expose reviewed reasons and approved versioned refinements; do not generalize a single removal into an exclusion without independent validation.
