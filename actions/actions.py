"""Custom actions for the AI coworker.

Principle (from the Rasa playbook): flows own the *conversation logic*; actions do
the *raw work* and hand results back as slots for the flow to branch on.

All actions read/write to the persistent SQLite work-item store so state survives
Rasa + action-server restarts.
"""

from typing import Any, Dict, List, Text

from rasa_sdk import Action, Tracker
from rasa_sdk.events import SlotSet
from rasa_sdk.executor import CollectingDispatcher

from actions.work_items import (
    create_item,
    get_item,
    list_items,
    update_item,
    utc_now,
)
from actions.tickets import normalise_ticket_id, append_compact_summary, get_session_context
import logging

logger = logging.getLogger(__name__)


# ── Create Ticket ───────────────────────────────────────────────────────────

class ActionCreateTicket(Action):
    def name(self) -> Text:
        return "action_create_ticket"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_create_ticket fired")
        summary = tracker.get_slot("issue_summary")
        category = tracker.get_slot("issue_category")
        priority = tracker.get_slot("issue_priority")
        email = tracker.get_slot("contact_email")
        
        print(f"ActionCreateTicket called: summary={summary}, category={category}, priority={priority}, email={email}")

        # Clean and normalize priority
        if isinstance(priority, str):
            priority_lower = priority.lower().strip()
            if "urgent" in priority_lower:
                priority = "urgent"
            elif "high" in priority_lower:
                priority = "high"
            elif "med" in priority_lower:
                priority = "medium"
            elif "low" in priority_lower:
                priority = "low"

        # Clean and normalize category
        if isinstance(category, str):
            category_lower = category.lower().strip()
            if "bug" in category_lower:
                category = "bug"
            elif "bill" in category_lower or "pay" in category_lower:
                category = "billing"
            elif "access" in category_lower or "login" in category_lower or "auth" in category_lower:
                category = "access"
            elif "other" in category_lower or "something else" in category_lower:
                category = "other"

        print(f"ActionCreateTicket normalized: summary={summary}, category={category}, priority={priority}, email={email}")

        # Validate inputs
        inputs_valid = True
        if not email or not isinstance(email, str) or "@" not in email or "." not in email.split("@")[-1]:
            inputs_valid = False
        if category not in ["bug", "billing", "access", "other"]:
            inputs_valid = False
        if priority not in ["low", "medium", "high", "urgent"]:
            inputs_valid = False
        if not summary or not isinstance(summary, str) or not summary.strip():
            inputs_valid = False

        print(f"ActionCreateTicket validation: inputs_valid={inputs_valid}")

        if not inputs_valid:
            return [
                SlotSet("inputs_valid", False),
                SlotSet("ticket_id", None),
            ]

        # Persist to SQLite via the work_items store
        item = create_item(
            kind="ticket",
            summary=summary,
            category=category,
            priority=priority,
            reporter_email=email,
            owner="unassigned",
            status="open",
            board_column="backlog",
        )
        ticket_id = item["id"]

        print(f"ActionCreateTicket created ticket: {ticket_id}")
        return [
            SlotSet("inputs_valid", True),
            SlotSet("ticket_id", ticket_id),
            SlotSet("issue_category", category),
            SlotSet("issue_priority", priority),
        ]


# ── Lookup Ticket ──────────────────────────────────────────────────────────

class ActionLookupTicket(Action):
    def name(self) -> Text:
        return "action_lookup_ticket"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_lookup_ticket fired")
        raw_ticket_id = tracker.get_slot("lookup_ticket_id")
        print(f"ActionLookupTicket called: raw_ticket_id={raw_ticket_id}")
        if not raw_ticket_id or not isinstance(raw_ticket_id, str):
            return [
                SlotSet("ticket_found", False),
                SlotSet("lookup_ticket_id", None),
                SlotSet("ticket_status", "unknown"),
                SlotSet("ticket_summary", "None"),
            ]

        ticket_id = normalise_ticket_id(raw_ticket_id)
        # Read directly from persistent SQLite store
        item = get_item(ticket_id)
        print(f"ActionLookupTicket lookup: ticket_id={ticket_id}, found={item is not None}")
        if not item:
            return [
                SlotSet("ticket_found", False),
                SlotSet("lookup_ticket_id", ticket_id),
                SlotSet("ticket_status", "unknown"),
                SlotSet("ticket_summary", "None"),
            ]
        return [
            SlotSet("ticket_found", True),
            SlotSet("lookup_ticket_id", ticket_id),
            SlotSet("ticket_status", item.get("status", "open")),
            SlotSet("ticket_summary", item.get("summary", "")),
            SlotSet("ticket_priority", item.get("priority", "")),
            SlotSet("ticket_owner", item.get("owner", "unassigned")),
        ]


# ── List Tickets ───────────────────────────────────────────────────────────

class ActionListTickets(Action):
    """Return a formatted list of recent tickets/incidents from the persistent store."""

    def name(self) -> Text:
        return "action_list_tickets"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_list_tickets fired")
        status_filter = tracker.get_slot("list_status_filter")
        items = list_items(kind="ticket", status=status_filter, limit=10)
        print(f"ActionListTickets called: status_filter={status_filter}, found={len(items)} items")

        if not items:
            msg = "No tickets found."
            if status_filter:
                msg = f"No {status_filter} tickets found."
            dispatcher.utter_message(text=msg)
            return [
                SlotSet("tickets_found", False),
                SlotSet("ticket_list_text", msg),
            ]

        lines = []
        for item in items:
            owner = item.get("owner") or "unassigned"
            lines.append(
                f"• **{item['id']}** [{item['status']}] {item['priority']} — "
                f"{item['summary'][:60]}{'…' if len(item['summary']) > 60 else ''} "
                f"(owner: {owner})"
            )
        text = "\n".join(lines)
        dispatcher.utter_message(text=f"Here are your tickets:\n{text}")
        return [
            SlotSet("tickets_found", True),
            SlotSet("ticket_list_text", text),
        ]


# ── Update Ticket Status ──────────────────────────────────────────────────

class ActionUpdateTicketStatus(Action):
    """Update the status of an existing ticket in the persistent store."""

    def name(self) -> Text:
        return "action_update_ticket_status"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_update_ticket_status fired")
        raw_ticket_id = tracker.get_slot("update_ticket_id")
        new_status = tracker.get_slot("new_ticket_status")

        print(f"ActionUpdateTicketStatus called: raw_id={raw_ticket_id}, new_status={new_status}")

        if not raw_ticket_id or not isinstance(raw_ticket_id, str):
            return [SlotSet("update_success", False)]

        ticket_id = normalise_ticket_id(raw_ticket_id)

        # Normalize status
        if isinstance(new_status, str):
            status_lower = new_status.lower().strip().replace(" ", "_")
            valid_statuses = {"open", "in_progress", "resolved", "closed"}
            # Fuzzy match
            if "progress" in status_lower or "work" in status_lower:
                new_status = "in_progress"
            elif "resolve" in status_lower or "fix" in status_lower:
                new_status = "resolved"
            elif "close" in status_lower or "done" in status_lower:
                new_status = "closed"
            elif "open" in status_lower or "reopen" in status_lower:
                new_status = "open"
            elif status_lower not in valid_statuses:
                return [SlotSet("update_success", False)]

        updated = update_item(ticket_id, status=new_status)
        if not updated:
            print(f"ActionUpdateTicketStatus: ticket {ticket_id} not found")
            return [SlotSet("update_success", False)]

        print(f"ActionUpdateTicketStatus: {ticket_id} → {new_status}")
        return [
            SlotSet("update_success", True),
            SlotSet("update_ticket_id", ticket_id),
            SlotSet("new_ticket_status", new_status),
        ]


# ── Agent-Internal Scratchpad ──────────────────────────────────────────────
# The agent's own planning and progress-tracking memory.  NOT user-facing.
# Inspired by Claude Code's task tracking, LangGraph agent state, and
# ReAct plan-and-execute loops.  Prevents drift in long conversations by
# keeping the agent's plan visible in every LLM turn.

from actions.scratchpad import (  # noqa: E402
    PLAN_TEMPLATES,
    abandon_stale_objectives,
    advance_step,
    complete_objective,
    create_objective,
    get_active_objective,
    get_progress_summary,
    render_plan,
    start_step,
)


class ActionInitPlan(Action):
    """Create an objective with planned steps when the agent starts a complex flow.

    Called at the beginning of multi-step flows.  Reads `plan_template` slot to
    pick a pre-built plan, or accepts a custom plan via `plan_steps` slot.
    """

    def name(self) -> Text:
        return "action_init_plan"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_init_plan fired")
        sender_id = tracker.sender_id or "default"
        template_name = tracker.get_slot("plan_template") or ""
        linked_item = tracker.get_slot("plan_linked_item") or ""

        if not template_name or template_name not in PLAN_TEMPLATES:
            dispatcher.utter_message(
                text="[Internal: plan_template not set or unknown. Skipping plan init.]"
            )
            return []

        # Abandon all stale active objectives for this sender before creating a new one
        abandoned = abandon_stale_objectives(sender_id)
        if abandoned:
            print(f"ActionInitPlan: abandoned {abandoned} stale objective(s)")

        # Resolve the template
        template = PLAN_TEMPLATES.get(template_name, {})
        title = template.get("title", f"Handle user request ({template_name})")
        steps = template.get("steps", ["Understand the request", "Execute", "Confirm with user"])

        obj = create_objective(
            sender_id=sender_id,
            title=title,
            steps=steps,
            linked_item=linked_item,
        )
        print(f"ActionInitPlan created: {obj['id']} — {title} ({len(steps)} steps)")

        # Mark step 1 as in_progress
        start_step(obj["id"], 1)

        plan_text = render_plan(sender_id)
        return [
            SlotSet("agent_plan", plan_text),
            SlotSet("agent_objective_id", obj["id"]),
        ]


class ActionAdvanceStep(Action):
    """Mark the current step as done and advance to the next one.

    Called between steps in a flow.  Reads `advance_step_number` to know which
    step just finished, and `advance_step_notes` for any agent observations.
    """

    def name(self) -> Text:
        return "action_advance_step"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_advance_step fired")
        sender_id = tracker.sender_id or "default"
        obj = get_active_objective(sender_id)
        if not obj:
            print("ActionAdvanceStep: no active plan")
            return [SlotSet("agent_plan", "")]

        notes = tracker.get_slot("advance_step_notes") or ""

        in_progress = next(
            (s for s in obj.get("steps", []) if s["status"] == "in_progress"), None
        )
        if not in_progress:
            # nothing to advance — return unchanged plan
            return [SlotSet("agent_plan", render_plan(sender_id))]
            
        step_number = in_progress["step_number"]

        advance_step(obj["id"], step_number, notes)
        print(f"ActionAdvanceStep: {obj['id']} step {step_number} → done ({notes})")

        plan_text = render_plan(sender_id)

        return [
            SlotSet("agent_plan", plan_text),
            SlotSet("advance_step_number", None),
            SlotSet("advance_step_notes", None),
        ]


class ActionCheckPlan(Action):
    """Refresh the agent_plan slot with the current plan state.

    Can be called at any point to re-inject the plan into the LLM's context.
    Useful at the start of each turn or when the agent needs to re-orient.
    """

    def name(self) -> Text:
        return "action_check_plan"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_check_plan fired")
        sender_id = tracker.sender_id or "default"
        progress = get_progress_summary(sender_id)

        plan_text = progress.get("summary", "")
        print(f"ActionCheckPlan: has_plan={progress['has_plan']}, "
              f"progress={progress.get('done', 0)}/{progress.get('total', 0)}")

        events: List[Dict[Text, Any]] = [SlotSet("agent_plan", plan_text)]

        if progress["has_plan"]:
            dispatcher.utter_message(text=f"Here's where we are:\n\n{plan_text}")
            events.append(SlotSet("agent_objective_id", progress["objective_id"]))
        else:
            dispatcher.utter_message(text="No active plan right now.")

        return events


class ActionCompletePlan(Action):
    """Explicitly mark the current objective as completed and compact context.

    Called at the end of a flow to close out the plan and save a snapshot.
    """

    def name(self) -> Text:
        return "action_complete_plan"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_complete_plan fired")
        sender_id = tracker.sender_id or "default"
        obj = get_active_objective(sender_id)

        if not obj:
            print("ActionCompletePlan: no active plan to complete")
            return [SlotSet("agent_plan", ""), SlotSet("agent_objective_id", None)]

        # Collect all non-null, non-internal slot values
        INTERNAL_SLOTS = {
            "return_value", "agent_context_summary", "session_started_metadata",
            "agent_plan", "agent_objective_id", "plan_template", "plan_linked_item",
            "advance_step_number", "advance_step_notes", "inputs_valid",
            "tickets_found", "ticket_list_text", "list_status_filter",
            "update_success", "flow_hashes",
        }
        data_slots = {
            k: v for k, v in tracker.current_slot_values().items()
            if v is not None and k not in INTERNAL_SLOTS
        }

        # Build compact summary
        lines = [
            "=== COMPLETED TASK SNAPSHOT ===",
            f"Completed at: {utc_now()}",
            "",
            "Data collected this task:",
        ]
        for k, v in data_slots.items():
            lines.append(f"  • {k}: {v}")
        lines.append("=== END SNAPSHOT ===")
        summary = "\n".join(lines)

        # Persist to session memory store
        append_compact_summary(sender_id, summary)

        # Complete the objective
        complete_objective(obj["id"])
        print(f"ActionCompletePlan: {obj['id']} → completed")

        # Load ALL prior summaries for this session and inject into slot
        full_context = get_session_context(sender_id)

        return [
            SlotSet("agent_plan", ""),
            SlotSet("agent_objective_id", None),
            SlotSet("agent_context_summary", full_context),
        ]


class ActionRecallSession(Action):
    def name(self):
        return "action_recall_session"

    def run(self, dispatcher, tracker, domain):
        logger.info("[CALM] action_recall_session fired")
        sender_id = tracker.sender_id or "default"
        context = get_session_context(sender_id)
        if not context:
            dispatcher.utter_message(
                text="I don't have any notes from previous sessions yet."
            )
        else:
            dispatcher.utter_message(
                text=f"Here's what I remember from our previous sessions:\n\n{context}"
            )
        return [SlotSet("agent_context_summary", context)]


class ActionCompactMemory(Action):
    def name(self) -> Text:
        return "action_compact_memory"

    def run(self, dispatcher, tracker, domain):
        logger.info("[CALM] action_compact_memory fired")
        import json
        import os
        from pathlib import Path
        from openai import OpenAI

        # Gather last N turns from tracker
        events = list(tracker.events)
        turns = []
        for e in events:
            if e.get("event") == "user":
                turns.append(f"User: {e.get('text', '')}")
            elif e.get("event") == "bot":
                turns.append(f"Wally: {e.get('text', '')}")

        if len(turns) < 4:
            return []  # Not enough to compact

        transcript = "\n".join(turns[-20:])  # Last 20 turns max

        # Call Nebius LLM for compaction
        client = OpenAI(
            base_url="https://api.studio.nebius.com/v1/",
            api_key=os.environ.get("NEBIUS_API_KEY"),
        )
        try:
            resp = client.chat.completions.create(
                model="meta-llama/Meta-Llama-3.1-70B-Instruct",
                messages=[
                    {"role": "system", "content": (
                        "Summarize this ops session in 3-5 bullet points. "
                        "Include: service affected, symptoms, actions taken, outcome, open items."
                    )},
                    {"role": "user", "content": transcript},
                ],
                max_tokens=300,
            )
            summary = resp.choices[0].message.content.strip()
        except Exception as e:
            summary = f"Session summary unavailable ({e})"

        # Write to session_memory.json
        mem_path = Path(".data/session_memory.json")
        mem_path.parent.mkdir(exist_ok=True)
        memory = {}
        if mem_path.exists():
            try:
                memory = json.loads(mem_path.read_text())
            except json.JSONDecodeError:
                memory = {}

        sender = tracker.sender_id
        if sender not in memory:
            memory[sender] = []

        memory[sender].append({
            "saved_at": utc_now(),
            "summary": summary,
            "turn_count": len(turns),
        })
        # Keep last 10 summaries per sender
        memory[sender] = memory[sender][-10:]
        mem_path.write_text(json.dumps(memory, indent=2))

        return []


class ActionEscalateStaleIncident(Action):
    """Handle automatic escalation from the heartbeat monitor."""

    def name(self) -> Text:
        return "action_escalate_stale_incident"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        logger.info("[CALM] action_escalate_stale_incident fired")
        incident_id = tracker.get_slot("incident_id")
        
        if incident_id:
            # Mark it as escalated on the timeline or board
            from actions.work_items import add_timeline_event
            try:
                add_timeline_event(incident_id, "escalated", "Escalated by heartbeat monitor due to inactivity")
                print(f"ActionEscalateStaleIncident: Escalated {incident_id}")
            except Exception as e:
                print(f"ActionEscalateStaleIncident Error: {e}")
                
        return []


