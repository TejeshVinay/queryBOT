# Evidence-based memory

- Dependencies: 02.
- Existing implementation: discoveries.py, QueryArtifact, semantic.py, memory.py.
- Required changes: Index server-derived observations, source and grant provenance, catalog revision, freshness and deduplication. Expose cross-conversation retrieval.
- Acceptance and test requirements: Fresh authorized observations retrievable; stale, revoked, other-owner evidence rejected; sample semantics preserved.
- Completion evidence: Migration 0025 stores server-derived discovery metadata alongside authorized query artifacts. `search_discoveries`, `inspect_prior_evidence`, profile reuse, catalog revision checks, prior observation comparison and stale retrieval use the existing artifact owner's scope and retention. The API integration test verifies fresh reuse and owner isolation without another SQL execution. A prior artifact is historical evidence after its freshness limit; normal retrieval excludes stale observations.
