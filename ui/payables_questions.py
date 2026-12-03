from collections import Counter
import json
from os import getenv

import streamlit as st

import database
import payments
from extract import GROQ_DEFAULT_MODEL


def questions(pending, vendors):
    topic = st.selectbox("Payables question", ("What needs attention?", "What is ready to pay?",
                                             "Which checks cause the most reviews?", "Ask Groq about these totals"))
    open_count = sum(row["review_status"] == "open" for row in pending)
    ready = []
    if topic in {"What is ready to pay?", "Ask Groq about these totals"}:
        with database.connect() as conn:
            ready = payments.ready_invoices(conn, {row["vendor_id"]: row for row in vendors})
    flag_counts = Counter(rule["rule"] for row in pending for rule in json.loads(row["rules_json"])
                          if rule["status"] == "review")
    ready_total = payments.money(sum(invoice["gross_cents"] for invoice in ready))
    if topic == "What needs attention?":
        st.write(f"{open_count} open review cases and {len(pending) - open_count} waiting for vendor information.")
    elif topic == "What is ready to pay?":
        st.write(f"{len(ready)} eligible unbatched invoices, totaling {ready_total}.")
    elif topic == "Which checks cause the most reviews?":
        if not flag_counts:
            st.caption("No checks are flagged in the current review queue.")
        for name, count in flag_counts.most_common(5):
            st.write(f"{name.replace('_', ' ').title()} · {count}")
    else:
        key = getenv("GROQ_API_KEY", "").strip()
        if not key:
            st.caption("Groq is unavailable. Choose one of the local questions for live answers.")
            return
        st.caption("Groq receives your question and aggregate queue counts and totals.")
        with st.form("ask-payables-groq"):
            prompt = st.text_input("Question about the queue", max_chars=400)
            submit = st.form_submit_button("Ask Groq")
        if submit and prompt.strip():
            from groq import Groq, GroqError

            facts = {"open_reviews": open_count, "waiting_reviews": len(pending) - open_count,
                     "ready_invoices": len(ready), "ready_total": ready_total, "review_checks": dict(flag_counts)}
            try:
                response = Groq(api_key=key, timeout=15, max_retries=0).chat.completions.create(
                    model=getenv("GROQ_QUESTIONS_MODEL") or getenv("GROQ_MODEL") or GROQ_DEFAULT_MODEL,
                    messages=[{"role": "system", "content": "Answer from the aggregate JSON only. Say when details are unavailable. You cannot make changes or payments."},
                              {"role": "user", "content": json.dumps({"question": prompt.strip(), "aggregates": facts})}],
                    max_completion_tokens=240,
                )
                st.session_state["payables-ai-answer"] = response.choices[0].message.content
            except GroqError:
                st.session_state.pop("payables-ai-answer", None)
                st.error("Groq could not answer. The local questions are available.")
        if answer := st.session_state.get("payables-ai-answer"):
            st.text(answer)
