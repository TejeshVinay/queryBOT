# QueryBOT Workspace Implementation Plan

> **For agentic workers:** Use test-driven development and execute the tasks in order.

**Goal:** Make conversation the primary interface for investigating authorized data and inspecting evidence.

**Architecture:** Retain the React app and scoped request lifecycle. Extract result and investigation views; organize existing tools into dedicated workspace views.

**Tech Stack:** React, TypeScript, Vite, CSS, Lucide, Inter, JetBrains Mono.

**Spec:** User-supplied QueryBOT Frontend Design Specification.

## Global Constraints

- White `#FFFFFF`, sidebar `#F7F7F7`, ink `#171717`, border `#E5E5E5`, accent `#D92235`, dark canvas `#121212`; use mono only for technical output.
- Desktop: `260px navigation | flexible conversation | 344px optional evidence`, below a 56px header. Mobile: `header / conversation` with panels opened on demand.
- Center the new-chat prompt; left-align answers and results. Make the composer the landmark, not an array of dashboard cards.
- Use actual tool events, result data and API capabilities. Preserve authentication and existing business workflows.

## Review Focus

- Split stream frames, failed tools, interrupted runs, expired results, narrow layouts and keyboard access.

## Tasks

- [ ] Test initial navigation, analysis mode and live evidence behavior in `frontend/src/App.test.tsx`; implement shell and conversation in `App.tsx` and `workspace.css`.
- [ ] Test filtering, sorting and loading boundaries; build `ResultCard.tsx`, render SQL on demand, and attach live artifacts to their answers.
- [ ] Organize source, knowledge, grouping, review and settings views. Reuse existing features and provide an actual schema browsing path if supported safely.
- [ ] Verify with `npm test`, `npm run build`, desktop/mobile browser inspection, and independent review where available.

Ruling: work in the supplied checkout — current app and API changes are uncommitted and required for the UI; isolating from HEAD would lose the implementation baseline. Do not stage unrelated changes.
