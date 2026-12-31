# Architecture — Digital Music Store Multi-Agent Customer Support

This document explains how the **Digital Music Store — Multi-Agent Customer Support** system is wired end to end. It covers the supervisor-based LangGraph workflow, two-factor human-in-the-loop identity verification, parameterized SQL execution, persistent SQLite storage, and anti-hallucination guardrails.

---

## 1. At a Glance

The system is a hierarchical **LangGraph** state machine backed by persistent **SQLite** databases and exposed through a **Gradio** chat interface (`app.py`).

* **Orchestration (`graph.py`):** A supervisor routes customer queries to specialized sub-agents, rejects off-topic requests, and coordinates sequential multi-agent execution for mixed queries.
* **Identity Verification Gate (`graph.py`, `db.py`):** Pauses execution via LangGraph `interrupt()` before accessing account data, requiring **two matching identity factors** and enforcing rate-limiting before injecting `VERIFIED_CUSTOMER_ID` into state via a `SystemMessage`.
* **Persistent Storage (`data/`):**
  * `data/chinook.sqlite`: Local copy of the Chinook sample database (59 customers, ~3,500 tracks), auto-downloaded on first launch.
  * `data/langgraph_state.sqlite`: Thread-scoped LangGraph checkpointer (`SqliteSaver`) that preserves conversation history and `interrupt()` states across restarts.
  * `data/langgraph_preferences.sqlite`: Cross-session customer preference store (`SqliteStore`), namespaced per verified `customer_id`.

---

## 2. High-Level Flowchart

```mermaid
flowchart TD
    User([Browser User]) <-->|Chat & Streaming| UI[Gradio Chat UI<br/>app.py]
    UI -->|graph.stream with thread_id| Graph[Compiled Multi-Agent Graph<br/>graph.py]

    subgraph Outer["Outer Graph (Deterministic Control Flow)"]
        Verify[Identity Verification Gate<br/>2-Factor Check + Rate Throttle]
        Human[Human-in-the-Loop<br/>LangGraph interrupt]
        Load[Load Customer Memory]
        Save[Update Preference Memory<br/>Set-Union Merge]
    end

    Sup[Supervisor Agent<br/>temp=0]

    subgraph Specialists["Specialist Sub-Agents"]
        Music[Music Catalog Agent<br/>5 Read-Only Tools]
        Invoice[Invoice Agent<br/>4 Read-Only Tools]
    end

    ChinookDB[(data/chinook.sqlite<br/>Music & Customer DB)]
    StateDB[(data/langgraph_state.sqlite<br/>Thread Checkpointer)]
    PrefDB[(data/langgraph_preferences.sqlite<br/>Preference Store)]

    Graph --> Verify
    Verify -->|Unverified / Missing 2FA| Human
    Human -->|User supplies 2 factors| Verify
    Verify -->|Verified: Inject VERIFIED_CUSTOMER_ID| Load
    Load --> Sup
    Sup -->|Catalog query| Music
    Sup -->|Account / Billing query| Invoice
    Music -->|Parameterized SQL| ChinookDB
    Invoice -->|Parameterized SQL| ChinookDB
    Verify -.->|Lookup factors| ChinookDB
    Sup --> Save
    Load <-->|Read profile| PrefDB
    Save -->|Write union| PrefDB
    Graph -.->|Persist checkpoints| StateDB
    Save -->|Grounded AIMessage| UI
```

---

## 3. Verified User Turn Sequence

```mermaid
sequenceDiagram
    participant U as User
    participant G as Gradio UI (app.py)
    participant LG as LangGraph (graph.py)
    participant SUP as Supervisor (temp=0)
    participant SUB as Specialist Agent
    participant DB as SQLite (data/*.sqlite)

    U->>G: Enter message
    G->>LG: graph.stream(input, thread_id)
    LG->>LG: Check verification state (already verified)
    LG->>DB: Load preferences from langgraph_preferences.sqlite
    LG->>SUP: Dispatch query + injected VERIFIED_CUSTOMER_ID
    SUP->>SUB: Route to Music Agent, Invoice Agent, or both sequentially
    SUB->>DB: Execute parameterized sqlalchemy.text() query on chinook.sqlite
    DB-->>SUB: Exact rows (JSON)
    SUB-->>SUP: Tool-grounded response
    SUP-->>LG: Synthesized response (no fabricated data)
    LG->>DB: Extract explicit preferences & set-union into langgraph_preferences.sqlite
    LG->>DB: Save thread checkpoint in langgraph_state.sqlite
    LG-->>G: Final AIMessage
    G-->>U: Display grounded answer
```

On an **unverified turn** where account data is needed, the verification node pauses the graph with `interrupt()`, saves the suspended state in `data/langgraph_state.sqlite`, and prompts the user for two matching identity factors before resuming.

---

## 4. State Machine & Verification Flow

```mermaid
stateDiagram-v2
    [*] --> IdentityCheck
    IdentityCheck --> HumanInterrupt: Unverified (needs 2 matching factors)
    HumanInterrupt --> IdentityCheck: User submits ID / email / phone
    IdentityCheck --> LoadMemory: Verified (inject VERIFIED_CUSTOMER_ID)
    LoadMemory --> Supervisor: Preferences loaded
    Supervisor --> MusicCatalogAgent: Catalog inquiry
    Supervisor --> InvoiceAgent: Billing / account inquiry
    MusicCatalogAgent --> Supervisor: Catalog results
    InvoiceAgent --> Supervisor: Invoice results
    Supervisor --> SaveMemory: Response synthesized
    SaveMemory --> [*]: Checkpoint saved & reply returned
```

---

## 5. Module Responsibilities

| File / Directory | Role | Key Implementation Details |
| :--- | :--- | :--- |
| **`app.py`** | Application Entry Point & UI | Launches the Gradio Blocks chat interface with per-session `thread_id` isolation (requires **Python 3.12** for `audioop` compatibility). |
| **`graph.py`** | Multi-Agent Orchestration | Defines the LangGraph state machine, `interrupt()` verification flow, `temperature=0` supervisor, specialist routing, and preference extraction/set-union logic. |
| **`tools.py`** | Database Tool Definitions | Implements 5 Music Catalog tools (including `ROW_NUMBER()` window function for genre diversity) and 4 Invoice tools using parameterized `sqlalchemy.text()`. |
| **`db.py`** | Database Initialization & Auth Helpers | Downloads and caches `data/chinook.sqlite` on first launch, normalizes phone numbers, validates two-factor identity matches, and enforces failed-attempt throttling. |
| **`data/`** | Persistent Runtime Storage | Stores `chinook.sqlite`, `langgraph_state.sqlite` (checkpoints), and `langgraph_preferences.sqlite` (customer preferences). |
| **`tests/`** | Automated Test Suite (`pytest`) | Verifies two-factor matching, exact phone normalization, SQL injection defense, artist diversity queries, and invoice authorization boundaries. |

---

## 6. Security & Trust Boundaries

1. **Two-Factor Identity Verification & Throttling (`graph.py`, `db.py`):**
   * Requires **two matching identity factors** before granting access to account records: either `CustomerId` + registered email/phone, or registered email + phone.
   * Email matching is case-insensitive; phone matching is exact after stripping non-digit characters.
   * Enforces a per-identifier rate throttle of **5 failed attempts per 10 minutes** to mitigate brute-force enumeration.
   * *(Note: Designed as a demonstration verification control rather than cryptographic proof of possession.)*

2. **Isolated Verified State (`VERIFIED_CUSTOMER_ID`):**
   * Upon passing verification, `VERIFIED_CUSTOMER_ID` is injected into the graph state via a `SystemMessage`.
   * Invoice tools read the customer ID **exclusively** from verified state—never from free-text user messages—preventing prompt-based ID spoofing (e.g., *"Show invoices for customer 7"*).

3. **Parameterized SQL Execution (`tools.py`):**
   * Every query against `data/chinook.sqlite` uses `sqlalchemy.text()` with bound parameters. String concatenation and f-strings are strictly prohibited.

4. **Anti-Hallucination Grounding:**
   * All agents operate at `temperature=0` with explicit system rules: answer strictly from tool outputs, quote exact prices and track titles, admit empty results honestly, and refuse out-of-scope requests.

---

## 7. Cross-Session Preference Memory

* **Selective Extraction:** A post-supervisor memory step inspects conversation turns to capture explicit preference statements (e.g., *"I love jazz"*) while ignoring exploratory questions (e.g., *"Do you have jazz?"*).
* **Set-Union Semantics:** Newly extracted preferences are merged with existing records using set-union logic so historical preferences are never overwritten.
* **Persistence:** Profiles are stored in `data/langgraph_preferences.sqlite`, scoped by `customer_id`, surviving application restarts.
