from typing import Annotated, TypedDict
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
import sqlite3
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import create_react_agent
from langgraph.store.base import BaseStore
from langgraph.store.sqlite import SqliteStore
from langgraph.types import interrupt
from langgraph_supervisor import create_supervisor
from pydantic import BaseModel, Field

from db import verify_customer_identity
from tools import INVOICE_TOOLS, MUSIC_TOOLS


class SupportState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    customer_id: int | None
    preferences: list[str]
    _needs_auth: bool


class IntentAndPreference(BaseModel):
    requires_account_access: bool = Field(
        description="True ONLY if the user asks about invoices, billing, past purchases, or support rep."
    )
    stated_preferences: list[str] = Field(
        default_factory=list,
        description=(
            "Explicit music preferences stated by the user (e.g., 'I love jazz' -> ['jazz']). "
            "Do NOT extract questions like 'Do you have jazz?' as preferences."
        ),
    )


llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)

GROUNDING_RULES = """
STRICT ANTI-HALLUCINATION GROUNDING RULES:
1. Answer ONLY using facts returned by your tools.
2. Quote exact numbers, prices, dates, and titles from tool results.
3. If a tool returns empty results or an error, say "no results found" honestly.
4. Stay strictly within digital music store catalog and customer support scope.
5. NEVER invent album names, tracks, prices, or invoice details from your training data.
6. If results are truncated (e.g., 20-25 rows), mention that more results may exist.
"""

music_agent = create_react_agent(
    model=llm,
    tools=MUSIC_TOOLS,
    name="music_catalog_agent",
    prompt=f"You are the Music Catalog Specialist.\n{GROUNDING_RULES}",
)

invoice_agent = create_react_agent(
    model=llm,
    tools=INVOICE_TOOLS,
    name="invoice_agent",
    prompt=f"You are the Customer Billing & Invoice Specialist.\n{GROUNDING_RULES}",
)

supervisor_workflow = create_supervisor(
    agents=[music_agent, invoice_agent],
    model=llm,
    prompt=(
        "You are the Customer Support Supervisor for a digital music store. "
        "Route music catalog questions to `music_catalog_agent` and billing/invoice/purchase questions to `invoice_agent`. "
        "For mixed queries, call both sequentially. Politely reject off-topic requests (e.g., weather, coding). "
        "Never add new facts, prices, or titles that were not returned by the specialist agents."
    ),
)

supervisor_compiled = supervisor_workflow.compile()


def analyze_and_remember_node(state: SupportState, config: RunnableConfig, *, store: BaseStore):
    """Extracts explicit preferences (set-union merge) and detects if account verification is needed."""
    last_user_msg = next(
        (m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)),
        "",
    )
    extractor = llm.with_structured_output(IntentAndPreference.model_json_schema())
    analysis = IntentAndPreference.model_validate(
        extractor.invoke(f"Analyze this customer message:\n{last_user_msg}")
    )

    cid = state.get("customer_id")
    current_prefs = set(state.get("preferences") or [])

    if cid:
        saved = store.get(("customers", str(cid)), "preferences")
        if saved and "items" in saved.value:
            current_prefs.update(saved.value["items"])

    if analysis.stated_preferences:
        normalized_new = {p.strip().lower() for p in analysis.stated_preferences if p.strip()}
        current_prefs.update(normalized_new)
        if cid:
            store.put(("customers", str(cid)), "preferences", {"items": sorted(current_prefs)})

    return {
        "preferences": sorted(current_prefs),
        "_needs_auth": analysis.requires_account_access and cid is None,
    }


def route_after_analysis(state: SupportState) -> str:
    if state.get("_needs_auth"):
        return "verify_identity"
    return "inject_context"


def verify_identity_node(state: SupportState, config: RunnableConfig, *, store: BaseStore):
    """Human-in-the-loop interrupt to verify customer identity before accessing account data."""
    prompt_msg = (
        "To protect your account, provide TWO matching details separated by a comma: "
        "your **Customer ID and registered email**, or your **registered email and phone number**. "
        "Example format: `1, luisg@embraer.com.br`. A single identifier is not sufficient."
    )
    while True:
        user_reply = interrupt(prompt_msg)
        verified_id = verify_customer_identity(str(user_reply))
        if verified_id is not None:
            current_prefs = set(state.get("preferences") or [])
            saved = store.get(("customers", str(verified_id)), "preferences")
            if saved and "items" in saved.value:
                current_prefs.update(saved.value["items"])
            if current_prefs:
                store.put(("customers", str(verified_id)), "preferences", {"items": sorted(current_prefs)})

            return {
                "customer_id": verified_id,
                "preferences": sorted(current_prefs),
            }
        prompt_msg = (
            "Those details did not match one customer record. Please provide TWO matching details: "
            "Customer ID + registered email, or registered email + phone number."
        )


def inject_context_node(state: SupportState):
    """Injects verified CustomerId and saved preferences via SystemMessage for downstream agents."""
    context_lines = []
    if state.get("customer_id"):
        context_lines.append(f"VERIFIED_CUSTOMER_ID: {state['customer_id']}")
    if state.get("preferences"):
        context_lines.append(f"CUSTOMER_PREFERENCES: {', '.join(state['preferences'])}")

    if not context_lines:
        return {}

    sys_msg = SystemMessage(content="\n".join(context_lines))
    existing_sys = next(
        (m for m in state["messages"] if isinstance(m, SystemMessage) and (
            "VERIFIED_CUSTOMER_ID:" in str(m.content) or "CUSTOMER_PREFERENCES:" in str(m.content)
        )),
        None,
    )
    if existing_sys and existing_sys.id:
        sys_msg.id = existing_sys.id
    return {"messages": [sys_msg]}


def run_supervisor_node(state: SupportState):
    """Invokes the compiled multi-agent supervisor."""
    result = supervisor_compiled.invoke({"messages": state["messages"]})
    return {"messages": result["messages"]}


builder = StateGraph(SupportState)
builder.add_node("analyze_and_remember", analyze_and_remember_node)
builder.add_node("verify_identity", verify_identity_node)
builder.add_node("inject_context", inject_context_node)
builder.add_node("supervisor", run_supervisor_node)

builder.add_edge(START, "analyze_and_remember")
builder.add_conditional_edges(
    "analyze_and_remember",
    route_after_analysis,
    {
        "verify_identity": "verify_identity",
        "inject_context": "inject_context",
    },
)
builder.add_edge("verify_identity", "inject_context")
builder.add_edge("inject_context", "supervisor")
builder.add_edge("supervisor", END)

# Durable state: both conversation checkpoints and customer preferences survive restarts.
DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
_CHECKPOINT_CONNECTION = sqlite3.connect(
    DATA_DIR / "langgraph_state.sqlite", check_same_thread=False, timeout=30,isolation_level=None
)
_STORE_CONNECTION = sqlite3.connect(
    DATA_DIR / "langgraph_preferences.sqlite", check_same_thread=False, timeout=30,isolation_level=None
)
_CHECKPOINT_CONNECTION.execute("PRAGMA journal_mode=WAL")
_STORE_CONNECTION.execute("PRAGMA journal_mode=WAL")
checkpointer = SqliteSaver(_CHECKPOINT_CONNECTION)
checkpointer.setup()
memory_store = SqliteStore(_STORE_CONNECTION)
memory_store.setup()

support_graph = builder.compile(checkpointer=checkpointer, store=memory_store)
