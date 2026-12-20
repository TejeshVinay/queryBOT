# Analytical skill coverage

- Dependencies: 06.
- Existing implementation: skills/, skills.py, runtime.py.
- Required changes: Add missing analytical expertise and progressive loading.
- Acceptance and test requirements: All requested skills load correctly; active state survives compaction.
- Completion evidence: All thirteen requested bundled skills are present; `test_all_core_analytical_skills_are_available` checks progressive loading. Active loaded instructions are carried into subsequent model decisions and checkpoints. Existing SQL-analysis and relationship-discovery skills remain available.
