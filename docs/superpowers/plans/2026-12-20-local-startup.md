# Local QueryBOT Startup Implementation Plan

**Goal:** Launch the local development workspace without a manual sign-in or seed step.

**Architecture:** An explicit loopback-only backend launcher provisions an idempotent demo workspace and Chinook source. The loopback Vite development UI opens that workspace through existing fixture auth. Production builds and authorization stay unchanged.

- [x] Test local auto-connect, retry, and the unchanged manual sign-in default in `frontend/src/App.test.tsx`.
- [x] Test idempotent provisioning and rejection with fixture auth disabled in `backend/tests/test_run_local.py`.
- [x] Implement the startup launcher and the Vite development UI integration.
- [x] Update Quick start and explain storage boundaries in `README.md`.
- [x] Verify frontend tests and build, fresh PostgreSQL startup, and no-login development UI in Chromium. Leave services stopped.
