#!/usr/bin/env python3
"""
Pehla Kadam support inbox workflow.

Modes:
  rules  - reproducible local classifier; no API key or third-party dependency.
  openai - GPT-6 Luna batch classification + policy-constrained drafts.

Usage:
  python beep_workflow.py --input support_messages_200.csv --policy reply_policy.txt --output beep_output.csv --mode rules
  pip install openai
  # PowerShell: $env:OPENAI_API_KEY="your-key"
  python beep_workflow.py --input support_messages_200.csv --policy reply_policy.txt --output beep_output.csv --mode openai

Output columns are exactly: message_id,intent,draft_reply
"""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

ALLOWED = {
    "payment_failed", "refund_request", "certificate_not_received",
    "login_issue", "course_access", "price_question",
    "job_guarantee_question", "stop_messages"
}
DEFAULT_DRAFT_IDS = ["M010", "M012", "M005", "M006", "M031", "M001", "M002", "M004", "M098", "M024"]

# Reusable prompt text. Keep categories and precedence explicit.
CLASSIFICATION_PROMPT = """
You are a support-inbox triage classifier for the fictional company Pehla Kadam.
For EACH supplied message, assign exactly ONE of these labels:
payment_failed, refund_request, certificate_not_received, login_issue,
course_access, price_question, job_guarantee_question, stop_messages.

Use the customer's primary request, not urgency words or greetings.
Routing guidance:
- stop_messages: STOP, unsubscribe, remove my number, or requests not to message again.
- job_guarantee_question: asks whether a course guarantees a job/placement/internship, or whether companies will call after a certificate.
- refund_request: asks to cancel/return money, requests a refund, or says bought by mistake/course not useful.
- certificate_not_received: certificate missing, late, or certificate download link failing.
- login_issue: OTP, password reset, user not found, login loop, or login/logout problem.
- payment_failed: payment/transaction failed or pending, money/UPI amount debited, or money deducted but course access not granted.
- price_question: asks course price, discount, discount code, or EMI.
- course_access: purchased course/module/video/lesson/audio cannot be found, opened, loaded, or is locked AFTER payment is otherwise confirmed.
Important boundary: money deducted but access missing = payment_failed; an ordinary module/video/audio/access issue = course_access.
Return ONLY a JSON object with this shape:
{"labels":[{"message_id":"M001","intent":"price_question"}]}
Every input ID must appear once. Do not add explanations or other fields.
"""

DRAFT_PROMPT_TEMPLATE = """
You draft first-pass customer support replies for fictional company Pehla Kadam.
Follow this policy exactly:
{policy}

Rules:
- Use the customer's language: Hinglish for Hinglish, English for English.
- Be polite, no emojis, under 60 words.
- Never promise a job, placement, or internship.
- For money debited after payment failure: say auto-reversal takes 5-7 working days, ask for UPI transaction ID, and never promise instant refund.
- Refund: full refund only if purchase was within 7 days AND less than 30% watched; otherwise say no refund and offer a course switch. Ask for watch progress if unknown.
- Certificate: issue within 24 hours of passing final test; name corrections take 48 hours.
- Price: Rs 249 per course; Data Analytics Pro Rs 1,499; no discount codes right now; EMI not available.
- STOP/unsubscribe: one line confirming unsubscribe and nothing else.
- For topics without a specific policy rule, acknowledge and request the minimum detail support needs. Do not invent troubleshooting steps or guarantees.
Return ONLY a JSON object: {"draft_reply":"..."}.
Customer message: {message}
"""

# Exact draft examples used for this provided 200-row file.
EXAMPLE_DRAFTS = {
    "M010": "Samajh gaye. Amount auto-reverse hone mein 5–7 working days lag sakte hain; instant refund promise nahi kar sakte. Please apna UPI transaction ID share karein.",
    "M012": "Agar purchase ko 7 din se kam hue hain aur course ka 30% se kam dekha hai, toh full refund eligible hai. Please watch progress confirm karein. 30% ya zyada watched hai toh refund nahi milega, lekin course switch mein help kar sakte hain.",
    "M005": "Final test pass karne ke baad certificate 24 hours ke andar issue hota hai. Agar 24 hours se zyada ho gaye hain, please registered email/phone share karein so we can check.",
    "M006": "Aapka login issue samajh gaya. Kripya registered mobile number ya email share karein, taaki support team aapke account ko check kar sake.",
    "M031": "Sorry you're unable to find the purchased course. Please share your registered email/phone and the course name so the support team can check your course access.",
    "M001": "Spoken English course Rs 249 ka hai. Abhi discount codes available nahi hain aur EMI option bhi available nahi hai.",
    "M002": "We do not guarantee jobs, placements, or internships. The course helps build skills through practice and includes a certificate after you pass the final test.",
    "M004": "Aapko unsubscribe kar diya gaya hai.",
    "M098": "A full refund is available within 7 days of purchase only when less than 30% of the course has been watched. Please confirm your watch progress. If 30% or more has been watched, a refund is not available, but we can help with a course switch.",
    "M024": "Data Analytics Pro Rs 1,499 ka hai. EMI option available nahi hai.",
}

def classify_rules(message):
    s = message.lower().strip()
    if re.search(r"\b(stop|unsubscribe)\b|remove my number|mat bhejo message|please stop sending|don't send|do not send|dont send", s):
        return "stop_messages"
    if re.search(r"job guarantee|placement guarantee|internship dilwa|course ke baad job|after certificate.*companies|companies call me|job milegi", s):
        return "job_guarantee_question"
    if re.search(r"\brefund\b|cancel my order|return my money|bought by mistake|galti se buy|course not useful", s):
        return "refund_request"
    if re.search(r"certificate|final test", s):
        return "certificate_not_received"
    if re.search(r"\botp\b|\blogin\b|cannot login|can't login|forgot password|reset email|user not found|login loop|logout", s):
        return "login_issue"
    if re.search(r"payment failed|transaction failed|amount gone|money debited|amount deducted|paisa kat gaya|upi se pay|paid 249.*pending|payment pending", s):
        return "payment_failed"
    if re.search(r"price kya|discount|emi option|mehenga|price.*course|course.*price", s):
        return "price_question"
    if re.search(r"course.*(not open|khul nahi|access|locked)|module .*locked|videos are not loading|video.*not loading|audio missing|where do i find my purchased course|where do i find", s):
        return "course_access"
    raise ValueError("Unmatched message; manual review required: " + message)

def read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def openai_run(rows, policy, model, batch_size, draft_ids):
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError("Install the SDK first: pip install openai") from exc
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set.")
    client = OpenAI()
    labels = {}
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        user_content = json.dumps(
            [{"message_id": r["message_id"], "message": r["message"]} for r in batch],
            ensure_ascii=False
        )
        response = client.chat.completions.create(
            model=model,
            reasoning_effort="none",
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": CLASSIFICATION_PROMPT},
                {"role": "user", "content": user_content}
            ],
        )
        payload = json.loads(response.choices[0].message.content)
        for item in payload.get("labels", []):
            mid, intent = item.get("message_id"), item.get("intent")
            if mid in labels or intent not in ALLOWED:
                raise ValueError(f"Duplicate ID or invalid intent in API response: {item}")
            labels[mid] = intent
        expected = {r["message_id"] for r in batch}
        returned = {r["message_id"] for r in payload.get("labels", [])}
        if expected != returned:
            raise ValueError(f"Batch mismatch. Missing={sorted(expected-returned)} extra={sorted(returned-expected)}")

    drafts = {}
    by_id = {r["message_id"]: r for r in rows}
    for mid in draft_ids:
        if mid not in by_id:
            raise ValueError(f"Draft ID not found: {mid}")
        prompt = DRAFT_PROMPT_TEMPLATE.replace("{policy}", policy).replace("{message}", by_id[mid]["message"])
        response = client.chat.completions.create(
            model=model,
            reasoning_effort="none",
            response_format={"type": "json_object"},
            messages=[{"role": "user", "content": prompt}],
        )
        draft = json.loads(response.choices[0].message.content).get("draft_reply", "").strip()
        if not draft or len(draft.split()) >= 60:
            raise ValueError(f"Empty or 60+ word draft returned for {mid}")
        if labels[mid] == "stop_messages" and ("\n" in draft or len(draft.split()) > 12):
            raise ValueError(f"STOP reply must be a brief one-line confirmation: {mid}")
        drafts[mid] = draft
    return labels, drafts

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="support_messages_200.csv")
    parser.add_argument("--policy", default="reply_policy.txt")
    parser.add_argument("--output", default="beep_support_output.csv")
    parser.add_argument("--mode", choices=["rules", "openai"], default="rules")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--draft-ids", default=",".join(DEFAULT_DRAFT_IDS))
    args = parser.parse_args()

    rows = read_csv(args.input)
    policy = Path(args.policy).read_text(encoding="utf-8")
    draft_ids = [x.strip() for x in args.draft_ids.split(",") if x.strip()]

    if args.mode == "rules":
        labels = {r["message_id"]: classify_rules(r["message"]) for r in rows}
        drafts = {mid: EXAMPLE_DRAFTS[mid] for mid in draft_ids if mid in EXAMPLE_DRAFTS}
    else:
        labels, drafts = openai_run(rows, policy, args.model, args.batch_size, draft_ids)

    if set(labels) != {r["message_id"] for r in rows}:
        raise ValueError("The output must contain exactly one label for every source message.")
    with open(args.output, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["message_id", "intent", "draft_reply"])
        writer.writeheader()
        for row in rows:
            intent = labels[row["message_id"]]
            if intent not in ALLOWED:
                raise ValueError(f"Invalid label: {intent}")
            writer.writerow({
                "message_id": row["message_id"],
                "intent": intent,
                "draft_reply": drafts.get(row["message_id"], "")
            })
    print(f"Processed {len(rows)} messages; {len(drafts)} drafts written to {args.output}")

if __name__ == "__main__":
    main()
