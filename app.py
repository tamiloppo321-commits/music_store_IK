import traceback
import uuid
import gradio as gr
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

load_dotenv()

from graph import support_graph  # noqa: E402


def create_session():
    return str(uuid.uuid4()), False, []


def chat_step(user_message: str, history: list, thread_id: str, awaiting_interrupt: bool):
    if not user_message.strip():
        return "", history, awaiting_interrupt

    config = {"configurable": {"thread_id": thread_id}}
    history = history + [{"role": "user", "content": user_message}]

    try:
        if awaiting_interrupt:
            result = support_graph.invoke(Command(resume=user_message), config=config)
        else:
            result = support_graph.invoke(
                {"messages": [HumanMessage(content=user_message)]},
                config=config,
            )
        snapshot = support_graph.get_state(config)
    except Exception:
        # Keep internal exception details out of the customer-facing interface.
        # traceback.print_exc()  
        history.append({
            "role": "assistant",
            "content": "Sorry, the support service encountered an error. Please try again shortly.",
        })
        return "", history, awaiting_interrupt

    
    if snapshot.tasks and snapshot.tasks[0].interrupts:
        interrupt_prompt = snapshot.tasks[0].interrupts[0].value
        history.append({"role": "assistant", "content": interrupt_prompt})
        return "", history, True

    ai_messages = [m for m in result["messages"] if isinstance(m, AIMessage) and m.content]
    reply = ai_messages[-1].content if ai_messages else "How else can I help you today?"
    history.append({"role": "assistant", "content": reply})
    return "", history, False


with gr.Blocks(title="Digital Music Store Support") as demo:
    gr.Markdown("# Digital Music Store — Multi-Agent Customer Support")
    gr.Markdown(
        "Ask about albums, artists, or genres—or check your invoices and past purchases. "
        "For account details, verify with two matching details: Customer ID + registered email, "
        "or registered email + phone number."
    )

    thread_state = gr.State(lambda: str(uuid.uuid4()))
    interrupt_state = gr.State(False)

    chatbot = gr.Chatbot(type="messages", height=480)
    with gr.Row():
        msg_box = gr.Textbox(
            placeholder="Ask a question (e.g., 'What AC/DC albums do you have?' or 'Show my last invoice')...",
            scale=5,
            show_label=False,
        )
        send_btn = gr.Button("Send", variant="primary", scale=1)
        clear_btn = gr.Button("New Session", scale=1)

    msg_box.submit(
        chat_step,
        inputs=[msg_box, chatbot, thread_state, interrupt_state],
        outputs=[msg_box, chatbot, interrupt_state],
    )
    send_btn.click(
        chat_step,
        inputs=[msg_box, chatbot, thread_state, interrupt_state],
        outputs=[msg_box, chatbot, interrupt_state],
    )
    clear_btn.click(
        create_session,
        outputs=[thread_state, interrupt_state, chatbot],
    )

if __name__ == "__main__":
    demo.launch()
