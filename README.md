# Digital Music Store — Multi-Agent Customer Support

A supervisor-based multi-agent customer support system built over the **Chinook** digital music store database using **LangGraph**, **SQLAlchemy**, and **Gradio**.

---

## System Architecture

The application implements a **Supervisor-Worker orchestration pattern** over a persistent SQLite database. It enforces deterministic security boundaries—such as Human-in-the-Loop (HITL) identity verification, parameterized SQL queries, and cross-session preference memory—before exposing customer account data.

### High-Level Execution Flow

```mermaid
flowchart TD
    User([User via Gradio UI]) --> Supervisor{Supervisor Node<br/>Routing & Guardrails}
    
    Supervisor -->|Off-Topic| Reject[Polite Out-of-Scope Rejection]
    Supervisor -->|Catalog Query| Catalog[Music Catalog Agent<br/>5 Read-Only Tools]
    Supervisor -->|Account / Mixed Query| AuthCheck{Verified Customer ID<br/>in State?}
    
    AuthCheck -->|No| HITL[[HITL interrupt<br/>Request 2 Identity Factors]]
    HITL -->|Verify & Throttle Check| VerifyDB[(Chinook DB<br/>Identity Lookup)]
    VerifyDB -->|Match| InjectID[Inject VERIFIED_CUSTOMER_ID<br/>via SystemMessage]
    VerifyDB -->|Fail / Locked| HITL
    
    AuthCheck -->|Yes| Invoice[Invoice Agent<br/>4 Scoped Tools]
    InjectID --> Invoice
    
    Catalog --> MemExtract[Preference Extractor<br/>Set-Union Merge]
    Invoice -->|If Mixed Query| Catalog
    Invoice -->|If Invoice Only| MemExtract
    
    MemExtract --> PrefDB[(SQLite Preference Store<br/>Namespaced per Customer)]
    PrefDB --> Response([Grounded Final Response])
    Reject --> Response
```

### Sequence: One Verified User Turn

```mermaid
sequenceDiagram
    participant U as User (Browser)
    participant G as Gradio UI (app.py)
    participant SUP as Supervisor (graph.py, temp=0)
    participant SUB as Specialist Agents
    participant DB as Chinook DB (data/chinook.sqlite)
    participant MEM as Memory & State (data/langgraph_*.sqlite)

    U->>G: 1. Send query (e.g., "What was on my last invoice?")
    G->>SUP: 2. graph.stream(input, thread_id)
    SUP->>SUP: 3. AuthCheck: VERIFIED_CUSTOMER_ID found in State (skip HITL)
    SUP->>SUB: 4. Route to Invoice Agent (with injected SystemMessage)
    SUB->>DB: 5. Execute parameterized SQL (sqlalchemy.text())
    DB-->>SUB: 6. Return exact invoice rows (JSON)
    SUB-->>SUP: 7. Return tool-grounded response
    SUP->>MEM: 8. Extract preferences (set-union) & save checkpoint
    MEM-->>SUP: 9. Persisted
    SUP-->>G: 10. Grounded final AIMessage
    G-->>U: 11. Render assistant reply
```

> **Tip:** If you prefer embedding the generated PNG diagrams instead of (or alongside) Mermaid blocks, save them in an `assets/` folder and add:
> `![Verified Turn Sequence](assets/verified_turn_sequence.png)`

### Core Components & Responsibilities

| Component | File(s) | Responsibility |
| :--- | :--- | :--- |
| **Gradio Interface** | `app.py` | Manages browser sessions using isolated per-tab `thread_id`s so concurrent conversations never bleed into one another. |
| **Supervisor Node** | `graph.py` | Classifies incoming intent, rejects off-topic requests directly, and coordinates sequential execution for mixed queries (e.g., checking an invoice first, then searching the catalog). |
| **Music Catalog Agent** | `graph.py`, `tools.py` | Executes **5 read-only tools**: albums by artist, tracks by artist, songs by genre (using `ROW_NUMBER()` window functions for artist diversity), song search by title, and track metadata by ID. |
| **Invoice Agent** | `graph.py`, `tools.py` | Executes **4 account-scoped tools**: customer invoices sorted by date, purchased tracks sorted by price, assigned support rep lookup, and itemized invoice line items. |
| **Identity Gate (HITL)** | `graph.py`, `db.py` | Pauses execution via LangGraph `interrupt()` and a thread checkpointer prior to any account lookup. |
| **Preference Store** | `graph.py` | Extracts explicit user preferences (e.g., *"I love jazz"*) while ignoring questions (e.g., *"Do you have jazz?"*), persisting them via set-union merge. |

---

## Engineering & Security Highlights

1. **Human-in-the-Loop Identity Verification (`graph.py`, `db.py`)**:
   - Uses LangGraph `interrupt()` with a thread checkpointer to pause execution before account access.
   - Requires **two matching identity factors**: Customer ID + registered email/phone, or registered email + phone. Email matching is case-insensitive and phone matching is exact after digit normalization.
   - Applies a per-identifier failed-attempt throttle (5 failures per 10 minutes) and injects `VERIFIED_CUSTOMER_ID` via a `SystemMessage` only after successful verification.
   - **Authorization Boundary**: Downstream invoice tools read the customer ID exclusively from injected state—never from free-text user prompts—preventing prompt-based horizontal privilege escalation (e.g., *"show invoices for customer 7"*). *(Note: This is a demo verification control, not production-grade proof of possession.)*
2. **Cross-Session Preference Memory (`graph.py`)**:
   - Distinguishes statements of preference from exploratory questions.
   - Merges new preferences using set-union semantics into a SQLite-backed LangGraph store namespaced per customer so preferences survive application restarts without overwriting existing data.
3. **Parameterized SQL & Anti-Hallucination Grounding (`tools.py`, `graph.py`)**:
   - All database queries use `sqlalchemy.text()` with bound parameters (no string concatenation or f-strings) to prevent SQL injection.
   - Agents run at `temperature=0` with explicit grounding rules: quote exact numbers, return honest `"no results"` messages, and never rely on LLM training weights for catalog titles, prices, or invoice figures.

---

## Persistence & Database Initialization

- **Catalog & Account Data (`data/chinook.sqlite`)**: On first launch, the Chinook SQL script is downloaded and cached locally; subsequent launches run offline without GitHub access.
- **Conversation State (`data/langgraph_state.sqlite`)**: Stores per-thread LangGraph checkpoints to support `interrupt()` and resume workflows.
- **Long-Term Memory (`data/langgraph_preferences.sqlite`)**: Stores namespaced cross-session customer preferences.
- Back up the `data/` directory if you need to preserve demo data and conversation state. Do not commit runtime databases if they contain real customer data.

---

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

---

## Running Tests

```bash
pytest -v
```

The test suite covers identity-factor matching, exact phone matching, parameterized-query safety, catalog tool SQL, artist diversity, invoice authorization boundaries, and invoice ownership. Graph-level tests require the pinned LangGraph dependencies. End-to-end LLM routing and interrupt/resume should also be exercised with a valid `OPENAI_API_KEY` before the demo.
