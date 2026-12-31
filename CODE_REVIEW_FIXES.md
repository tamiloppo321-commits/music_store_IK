# Code correction summary

This revision applies the review checklist to the original Music Store Support project.

## Applied

- Fixed `get_track_details_by_id`: Artist is joined through `Album.ArtistId`, the Chinook schema relationship.
- Strengthened demo identity verification to require two matching factors: Customer ID + registered email/phone, or registered email + phone. Phone comparison is exact after digit normalization; substring matches are rejected.
- Added a per-identifier failed-attempt throttle (5 failed attempts within 10 minutes).
- Replaced in-memory LangGraph checkpointing and preference storage with SQLite-backed `SqliteSaver` and `SqliteStore`.
- Changed Chinook initialization to cache a local SQLite database after first download; subsequent launches use the cache.
- Added user-safe Gradio error handling and corrected the account-verification instructions.
- Expanded tests for all nine tools, authorization boundaries, exact identity matching, preference set-union, question-vs-preference extraction, and trusted context injection.
- Pinned dependency versions. `langgraph-checkpoint-sqlite` is pinned to 2.0.11 or later than the vulnerable 2.0.10 release.
- Added runtime SQLite files and Python caches to `.gitignore`.

## Remaining validation before the capstone demo

- Install dependencies using Python 3.12 and run `pytest -v`.
- Set a valid `OPENAI_API_KEY` and exercise live supervisor routing, mixed catalog/invoice requests, and interrupt/resume in Gradio.
- Confirm that the first-run Chinook download succeeds, then restart offline to verify the local cache.
- The two-factor check is a stronger demonstration safeguard, not production-grade authentication: Chinook sample data is public and has no secret credential/OTP. A real customer deployment needs a verified out-of-band factor, secure secret handling, rate limiting at the service boundary, and a production-grade persistent database/checkpointer.
- SQLite checkpointing is suitable for this capstone/demo scale. For concurrent production traffic, use a server database/checkpointer and managed secret storage.
