# Schema relevance

- Dependencies: 03,04.
- Existing implementation: catalog.py, semantic.py, database_tools.py.
- Required changes: Add business term expansion and verified discovery retrieval; preserve exact/lexical/embedding ranking.
- Acceptance and test requirements: Large catalog and synonym mapping tests.
- Completion evidence: `test_published_terms_are_retrievable_with_provenance_and_invalidated_by_policy` verifies that the published synonym “Disposition” retrieves the physical `records.status` column. The existing 1,500-table regression tests exact, fuzzy and independent column search with no live embedding requirement. Observed categorical values can lead to source table candidates under the current grant.
