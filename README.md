# Digital Music Store — Multi-Agent Customer Support

A supervisor-based multi-agent customer support system built over the **Chinook** digital music store database using **LangGraph**, **SQLAlchemy**, and **Gradio**.

## Architecture & Engineering Highlights

1. **Supervisor + Specialist Routing (`graph.py`)**:
   - **Supervisor**: Classifies queries, rejects off-topic requests, and coordinates sequential execution for mixed queries.
   - **Music Catalog Agent (5 tools)**: Queries albums, artist tracks, genre-diverse tracks (`ROW_NUMBER()` window function), track title search, and track metadata.
   - **Invoice Agent (4 tools)**: Queries customer invoices, purchased tracks, support representative info, and itemized invoice line items.
2. **Human-in-the-Loop Identity Verification (`graph.py`, `db.py`)**:
   - Uses LangGraph `interrupt()` with a thread checkpointer to pause execution before account access.
   - Requires TWO matching identity factors: Customer ID + registered email/phone, or registered email + phone. Email matching is case-insensitive and phone matching is exact after digit normalization.
   - Applies a per-identifier failed-attempt throttle (5 failures per 10 minutes) and injects `VERIFIED_CUSTOMER_ID` via a `SystemMessage` only after successful verification.
   - Downstream invoice tools read the ID exclusively from injected state—never from free-text user prompts. This is a demo verification control, not production-grade authentication or proof of possession.
3. **Cross-Session Preference Memory (`graph.py`)**:
   - Extracts explicit statements (e.g., *"I love jazz"*) while ignoring questions (e.g., *"Do you have jazz?"*).
   - Merges preferences using set-union semantics into a SQLite-backed LangGraph store namespaced per customer. Preferences survive application restarts.
4. **Parameterized SQL & Anti-Hallucination Grounding (`tools.py`, `graph.py`)**:
   - All database queries use `sqlalchemy.text()` with bound parameters to prevent SQL injection.
   - Agents run at `temperature=0` with strict grounding rules to prevent fabricating titles, prices, or invoice figures.

## Persistence and database initialization

- On first launch, the Chinook SQL script is downloaded and cached at `data/chinook.sqlite`; later launches use the local database and do not require GitHub access.
- LangGraph checkpoints and customer preferences are persisted separately in `data/langgraph_state.sqlite` and `data/langgraph_preferences.sqlite`.
- Back up the `data/` directory if you need to preserve demo data and conversation state. Do not commit these runtime databases if they contain real customer data.

## Quickstart (Python 3.12 Required)

> **Note:** Use **Python 3.12** specifically. Python 3.13 removes the standard library `audioop` module that Gradio transitively depends on.

```bash
python3.12 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env
# Add your OPENAI_API_KEY to .env

python app.py
```

## Running Tests

```bash
pytest -v
```

The test suite covers identity-factor matching, exact phone matching, parameterized-query safety, catalog tool SQL, artist diversity, invoice authorization boundaries, and invoice ownership. Graph-level tests require the pinned LangGraph dependencies. End-to-end LLM routing and interrupt/resume should also be exercised with a valid `OPENAI_API_KEY` before the demo.
