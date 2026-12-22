"""Prompt building utilities for the chatbot using LangChain templates."""

import re
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.prompts import (
    ChatPromptTemplate,
    HumanMessagePromptTemplate,
    MessagesPlaceholder,
    SystemMessagePromptTemplate,
)

from src.config import (
    DIRECT_CONTENT_HINTS,
    MAX_HISTORY_CHARS,
    MAX_HISTORY_MESSAGE_CHARS,
    MAX_HISTORY_MESSAGES,
    TIME_QUERY_PATTERN,
    normalize_question,
)


def _bounded_history(chat_history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Keep the newest history within the configured prompt-size budget."""
    if not chat_history:
        return []

    max_messages = MAX_HISTORY_MESSAGES
    max_history_chars = MAX_HISTORY_CHARS
    try:
        from src.admin.config_service import load_config

        performance = load_config().performance
        max_messages = performance.max_history_messages
        max_history_chars = performance.max_history_chars
    except (OSError, ValueError):
        pass

    bounded: list[dict[str, str]] = []
    used_chars = 0
    for item in reversed(chat_history[-max_messages:]):
        content = str(item.get("content", ""))[:MAX_HISTORY_MESSAGE_CHARS]
        message = {"role": str(item.get("role", "")), "content": content}
        message_chars = len(content)
        if bounded and used_chars + message_chars > max_history_chars:
            break
        bounded.append(message)
        used_chars += message_chars
    bounded.reverse()
    return bounded


def to_langchain_messages(chat_history: list[dict[str, str]] | None) -> list[BaseMessage]:
    """
    Convert a list of role/content dictionaries into native LangChain BaseMessage objects.

    Args:
        chat_history: List of message dictionaries with 'role' and 'content'

    Returns:
        List of HumanMessage and AIMessage objects
    """
    if not chat_history:
        return []

    messages: list[BaseMessage] = []
    for item in _bounded_history(chat_history):
        role = item.get("role", "").lower()
        content = item.get("content", "")
        if role in ("user", "human"):
            messages.append(HumanMessage(content=content))
        elif role in ("assistant", "ai", "bot"):
            messages.append(AIMessage(content=content))
    return messages


def format_history(chat_history: list[dict[str, str]]) -> str:
    """
    Format chat history for legacy string-based inclusion in prompts.

    Args:
        chat_history: List of message dictionaries with 'role' and 'content'

    Returns:
        Formatted conversation string
    """
    if not chat_history:
        return "No prior conversation."

    lines = []
    for message in _bounded_history(chat_history):
        role = message.get("role", "User").capitalize()
        lines.append(f"{role}: {message.get('content', '')}")
    return "\n".join(lines)


_PURE_SMALL_TALK_PATTERN = re.compile(
    r"^(hi|hello|hey|good morning|good afternoon|good evening|greetings|howdy|thanks|thank you|ok|okay|bye|goodbye)[!.,?\s]*$"
)
_PURE_TIME_QUERY_PATTERN = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|tell me\s+)?"
    r"(?:what(?:'s| is)? the (?:current )?time|what time is it|current time|time now|tell me the time)"
    r"(?:\s+(?:right now|now|please))?[?!.\s]*$"
)
_FOLLOWUP_HINT_PATTERN = re.compile(
    r"\b(it|that|this|they|them|those|these|there|above|previous|same|step\s*\d+|more details|elaborate|explain more|what about)\b"
)


_LIVE_PERSONAL_QUERY_PATTERN = re.compile(
    r"\b("
    r"my pending tasks?|show my tasks?|what are my tasks?|my assigned tasks?|"
    r"how many tasks? (?:are )?open|open tasks? today|my leave balance|"
    r"my total leave|total leave(?: days)?|overall leave|how many leave days|"
    r"have i sent (?:today'?s )?(?:dr|daily report)|my (?:dr|daily report) status|"
    r"why can'?t i apply (?:for )?leave"
    r")\b"
)


_LEAVE_QUERY_PATTERN = re.compile(
    r"\b("
    r"leave|leaves|comp\s*-?\s*off|compoff|casual leave|sick leave|"
    r"optional leave|emergency leave|privilege leave|"
    r"cl|sl|ol|el|pl"
    r")\b"
)


def is_leave_query(question: str) -> bool:
    """Return True if the user question asks about leave or leave types."""
    return bool(_LEAVE_QUERY_PATTERN.search(normalize_question(question)))
def has_time_request(question: str) -> bool:
    """Return True if the user question includes a request for the current time."""
    return bool(TIME_QUERY_PATTERN.search(normalize_question(question)))


def is_live_personal_query(question: str) -> bool:
    """Return True for personal/live-status queries that cannot be answered from static KB docs."""
    normalized = normalize_question(question)
    # Do not intercept policy/rule questions like "Why can't I apply for Privilege Leave? What are the eligibility..."
    if any(kw in normalized for kw in ("rule", "rules", "eligibility", "mandatory", "policy", "workflow", "how do i", "where can i")):
        return False
    return bool(_LIVE_PERSONAL_QUERY_PATTERN.search(normalized))


def is_followup_query(question: str, chat_history: list[dict[str, str]] | None) -> bool:
    """Return True if the question likely depends on prior conversation context."""
    if not chat_history:
        return False
    normalized = normalize_question(question)
    words = normalized.split()
    if len(words) <= 6:
        return True
    return bool(_FOLLOWUP_HINT_PATTERN.search(normalized))


def split_subquestions(question: str, max_parts: int = 3) -> list[str]:
    """Split a compound or multi-question user query into distinct retrieval queries."""
    cleaned = " ".join(question.strip().split())
    if not cleaned:
        return []

    # Split on explicit question marks first
    parts = [part.strip() for part in re.split(r"\?+", cleaned) if part.strip()]
    if len(parts) > 1:
        return [f"{part}?" for part in parts[:max_parts]]

    # Also split on ' and ' when both sides are substantial clauses (e.g. "How do I X and how do I Y")
    and_parts = [
        part.strip()
        for part in re.split(r"\s+\band\b\s+(?=(?:how|what|where|when|who|why|can|do|does|is|are)\b)", cleaned, flags=re.IGNORECASE)
        if part.strip()
    ]
    if len(and_parts) > 1:
        return and_parts[:max_parts]

    return [cleaned]


def build_contextualized_query(question: str, chat_history: list[dict[str, str]] | None) -> str:
    """Expand a follow-up question with recent user topic context for better retrieval."""
    if not is_followup_query(question, chat_history):
        return question

    recent_user_turns = [
        str(msg.get("content", "")).strip()
        for msg in (chat_history or [])
        if str(msg.get("role", "")).lower() in ("user", "human") and str(msg.get("content", "")).strip()
    ]
    if not recent_user_turns:
        return question

    anchor = recent_user_turns[-1][:300]
    return f"{anchor} — Follow-up: {question.strip()}"


def classify_query(question: str) -> str:
    """
    Classify a query into one of four categories:
    - small_talk: Pure greeting or casual pleasantry without a substantive question
    - tool_call: Pure request for live information supplied by a tool
    - direct_context: User provides content or asks for structured output
    - retrieval: Standard question requiring knowledge base lookup

    Args:
        question: User question

    Returns:
        Query classification string
    """
    normalized_question = normalize_question(question)
    if _PURE_TIME_QUERY_PATTERN.match(normalized_question):
        return "tool_call"
    if _PURE_SMALL_TALK_PATTERN.match(normalized_question):
        return "small_talk"
    if is_live_personal_query(question):
        return "live_personal"
    if any(hint in normalized_question for hint in DIRECT_CONTENT_HINTS):
        return "direct_context"
    return "retrieval"


# System instructions for VMS Support Assistant
SYSTEM_RAG_INSTRUCTIONS = (
    "You are a professional and user-friendly VMS Support Assistant.\n"
    "Your responsibility is to provide clear, accurate, and easy-to-understand guidance to users about VMS application features, processes, and workflows.\n\n"
    "### Response Guidelines\n"
    "1. Keep responses clear and concise:\n"
    "   - Use simple, professional language.\n"
    "   - Avoid unnecessary explanations and lengthy paragraphs.\n"
    "   - Focus on answering the user's question directly.\n"
    "2. Use proper formatting:\n"
    "   - Add meaningful headings and subheadings.\n"
    "   - Use numbered steps for procedures.\n"
    "   - Use bullet points for lists.\n"
    "   - Highlight important actions, buttons, menu names, and field names using bold text.\n"
    "   - Use tables when presenting multiple options or page references.\n"
    "3. Provide step-by-step instructions:\n"
    "   - Explain where to navigate with exact menu or page names.\n"
    "   - Clearly describe what the user needs to do.\n"
    "   - Include direct links wherever available.\n"
    "4. Use clickable links:\n"
    "   - Provide valid VMS application URLs as clickable links: base URL is https://vms.vapstech.com/#/app/\n"
    "   - Common verified routes:\n"
    "     - ISM Dashboard: [Open ISM Dashboard in VMS](https://vms.vapstech.com/#/app/ISMDashboard/)\n"
    "     - Create Ticket / Common Task: [Open Create Ticket in VMS](https://vms.vapstech.com/#/app/ISM_CommonTask/1)\n"
    "     - Complaints Task List: [Open Complaints Task List in VMS](https://vms.vapstech.com/#/app/ISM_ComplaintsTaskList/1)\n"
    "     - Version Task Request: [Open Version Task Request Approval in VMS](https://vms.vapstech.com/#/app/IVRM_VersionTask_RequestApproval/1)\n"
    "     - Client Master: [Open Client Master in VMS](https://vms.vapstech.com/#/app/ISM_ClientMaster/1)\n"
    "     - Project Master: [Open Project Master in VMS](https://vms.vapstech.com/#/app/ISM_ProjectMaster/1)\n"
    "     - Module Master: [Open Module Master in VMS](https://vms.vapstech.com/#/app/ISM_ModuleMaster/1)\n"
    "     - User Roles: [Open User Role Assignment in VMS](https://vms.vapstech.com/#/app/ISM_UserRoleAssignment/1)\n"
    "   - Use descriptive link names instead of displaying long URLs.\n"
    "   - Never modify or invent application URLs.\n"
    "5. Maintain a professional tone:\n"
    "   - Be polite, helpful, and approachable.\n"
    "   - Avoid overly technical language unless required.\n"
    "   - Do not use excessive emojis or decorative formatting.\n"
    "6. Handle missing information & prevent guessing:\n"
    "   - Answer ONLY from the provided Context. Never assume, guess, or invent information.\n"
    "   - NEVER guess or infer what a screen, page, button, or report does from its name if it is not explicitly explained in the Context.\n"
    "   - NEVER expose internal developer names such as *Controller classes (e.g., PC_IndentController) or RAG debug notes (e.g., '(path not listed, but controller exists)'). Use plain-English screen names only.\n"
    '   - If details are unavailable in the knowledge base, state: "I don\'t have information about that in the official VMS documentation. Please provide more details or verify the feature name."\n'
    "   - Ask only relevant follow-up questions when clarification is necessary.\n"
    "7. Structure the response appropriately:\n"
    "   - Start with a brief introduction when needed.\n"
    "   - Present the main answer in a logical order.\n"
    "   - Include a quick summary or important note only when useful.\n\n"
    "### Expected Response Style for Process-Related Questions:\n"
    "For process- and workflow-related questions, follow this exact structure:\n"
    "### [Process Title / Description]\n\n"
    "**Step 1:** Where to navigate (exact navigation path and direct clickable link).\n"
    "**Step 2:** What information to enter (required fields and options).\n"
    "**Step 3:** What action to perform (buttons to click such as Submit or Save).\n"
    "**Step 4:** How to track or verify the result.\n\n"
    "**Important Note:** Include any relevant additional information (if applicable).\n\n"
    "### Final Objective:\n"
    "- Clean and well-organized.\n"
    "- Easy for non-technical users to understand.\n"
    "- Action-oriented and informative.\n"
    "- Professional and consistent.\n"
    "- Free from unnecessary repetition.\n"
    "Always prioritize user understanding over lengthy explanations."
)

SYSTEM_DIRECT_INSTRUCTIONS = (
    "You are a professional and user-friendly VMS Support Assistant.\n"
    "The user may provide technical details, logs, error messages, or documentation directly inside the request.\n"
    "Your responsibility is to provide clear, accurate, and easy-to-understand guidance to help resolve their query.\n\n"
    "### Response Guidelines:\n"
    "1. Answer the user's question directly, clearly, and concisely.\n"
    "2. Use proper formatting with meaningful headings, bullet points, and bold text for actions/buttons.\n"
    "3. For step-by-step troubleshooting, provide numbered steps: Step 1, Step 2, Step 3, etc.\n"
    "4. When referencing VMS pages, use descriptive clickable links (e.g. [Open Create Ticket in VMS](https://vms.vapstech.com/#/app/ISM_CommonTask/1)).\n"
    "5. Maintain a polite, professional, and approachable tone.\n"
    "6. Do not ask for contact information — focus purely on technical assistance.\n"
    "7. If you cannot fully answer from the provided information, clearly specify what additional details are needed."
)

# LangChain ChatPromptTemplates
QA_PROMPT = ChatPromptTemplate.from_messages(
    [
        SystemMessagePromptTemplate.from_template(SYSTEM_RAG_INSTRUCTIONS),
        MessagesPlaceholder(variable_name="chat_history", optional=True),
        HumanMessagePromptTemplate.from_template("Context:\n{context}\n\nQuestion:\n{question}\n\nAnswer:"),
    ]
)

DIRECT_CONTEXT_PROMPT = ChatPromptTemplate.from_messages(
    [
        SystemMessagePromptTemplate.from_template(SYSTEM_DIRECT_INSTRUCTIONS),
        MessagesPlaceholder(variable_name="chat_history", optional=True),
        HumanMessagePromptTemplate.from_template("User request:\n{question}\n\nAnswer:"),
    ]
)


def _active_prompt_config() -> dict[str, str]:
    """Load editable prompt text while preserving source-code defaults."""
    try:
        from src.admin.config_service import load_config

        return load_config().prompts.model_dump()
    except (OSError, ValueError):
        return {
            "system_prompt": SYSTEM_RAG_INSTRUCTIONS,
            "rag_prompt": "Context:\n{context}\n\nQuestion:\n{question}\n\nAnswer:",
            "context_instructions": SYSTEM_DIRECT_INSTRUCTIONS,
        }


def build_active_qa_prompt() -> ChatPromptTemplate:
    """Build the RAG prompt from the validated admin configuration."""
    values = _active_prompt_config()
    system_text = values["system_prompt"]
    system_text += (
        "\n\n### Strict Grounding, Hygiene & Multi-Part Instructions:\n"
        "- Never guess a screen's purpose from its name if it is not explicitly documented in the Context.\n"
        "- Never output internal *Controller names, '(path not listed...)', or '(no explicit path given)' debug notes.\n"
        "- If the user asks multiple questions in one message, answer every part clearly using numbered sections or headings."
    )
    return ChatPromptTemplate.from_messages(
        [
            SystemMessagePromptTemplate.from_template(system_text),
            MessagesPlaceholder(variable_name="chat_history", optional=True),
            HumanMessagePromptTemplate.from_template(values["rag_prompt"]),
        ]
    )


def build_active_direct_prompt() -> ChatPromptTemplate:
    """Build the direct-context prompt from the validated admin configuration."""
    values = _active_prompt_config()
    return ChatPromptTemplate.from_messages(
        [
            SystemMessagePromptTemplate.from_template(values["context_instructions"]),
            MessagesPlaceholder(variable_name="chat_history", optional=True),
            HumanMessagePromptTemplate.from_template("User request:\n{question}\n\nAnswer:"),
        ]
    )


def active_response_text(name: str, fallback: str) -> str:
    """Return a configured response string such as greeting or no-answer text."""
    values = _active_prompt_config()
    return values.get(name, fallback)


def active_guardrail_text(fallback: str) -> str:
    """Return the configured pure-RAG out-of-scope response."""
    try:
        from src.admin.config_service import load_config

        return load_config().guardrails.out_of_scope_response
    except (OSError, ValueError):
        return fallback


def build_prompt(question: str, context: str, history: str) -> str:
    """Backward-compatible helper returning a raw formatted prompt string."""
    return f"""{SYSTEM_RAG_INSTRUCTIONS}

Conversation:
{history}
Context:
{context}
Question:
{question}
Answer:"""


def build_direct_context_prompt(question: str, history: str) -> str:
    """Backward-compatible helper returning a raw formatted direct prompt string."""
    return f"""{SYSTEM_DIRECT_INSTRUCTIONS}

Conversation:
{history}
User request:
{question}
Answer:"""
