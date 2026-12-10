# Beep — Gen AI Tools & Automation task

## Included files
- `beep_support_triage.xlsx` — workbook with the required `Output` sheet (exact columns: `message_id`, `intent`, `draft_reply`), plus `Summary` and `Cost`.
- `beep_support_output.csv` — same three-column output as a flat CSV.
- `beep_workflow.py` — rerunnable workflow; local rules mode or optional OpenAI API mode.
- `beep_prompts.txt` — exact classifier and reply-drafting prompts.
- `support_messages_200.csv`, `reply_policy.txt` — original task inputs.

## Results
- 200 messages classified; each has exactly one of the eight allowed intents.
- 10 replies drafted across all eight intents (two extra examples for refund and price).
- The 190 other `draft_reply` cells are intentionally blank.
- All drafted replies are under 60 words. STOP reply is a one-line unsubscribe confirmation only.

## Run locally (no API key; deterministic rules baseline)
```bash
python beep_workflow.py --input support_messages_200.csv --policy reply_policy.txt --output beep_support_output.csv --mode rules
```
This baseline uses transparent keyword/phrase routing and fails loudly on unmatched messages. It is useful for reproducing this sample, but would need rule updates for new wording and a manual review queue for ambiguous/new intents.

## Run as a GenAI workflow (API mode)
Install the SDK:
```bash
pip install openai
```
Windows PowerShell:
```powershell
$env:OPENAI_API_KEY="your-api-key"
python beep_workflow.py --input support_messages_200.csv --policy reply_policy.txt --output beep_support_output.csv --mode openai --model gpt-6-luna --batch-size 20
```
The API mode sends 20 messages per classification request, validates that every ID is returned once with an allowed label, and then generates drafts for the 10 configured IDs. It fails rather than silently accepting missing/invalid labels or replies of 60+ words.

## Cost estimate per 1,000 messages
Using OpenAI GPT-6 Luna standard rates, estimate:
- 50,000 input tokens × $0.10 / 1,000,000 = $0.005
- 20,000 output tokens × $0.50 / 1,000,000 = $0.010
- Raw estimate = $0.015
- 25% buffer = $0.01875, rounded to **about $0.02 per 1,000 messages**.

The estimate covers tagging 1,000 messages and drafting 10 sample replies, as requested in this task. Token volumes are assumptions, not measured usage; actual billing depends on real token counts. Taxes, retries, hosting and human review are excluded. I did not make an external API call for this submission, so this is an estimate rather than a measured invoice. The local rules mode has no model-token cost.

Pricing references (checked 10 Dec 2026):
- https://developers.openai.com/api/docs/models/gpt-6-luna
- https://developers.openai.com/api/docs/pricing

## What broke / limitations / review notes
- No unmatched messages occurred in this sample, but phrase-based rules are brittle on new wording; the OpenAI mode is the rerunnable generative option.
- The policy has no detailed login troubleshooting or course-access troubleshooting instructions. Those replies therefore acknowledge the issue and request the minimum details rather than inventing steps.
- Refund eligibility requires both purchase date within 7 days and less than 30% watched. Several source messages do not state watch progress, so the replies ask the customer to confirm it instead of promising a refund.
- "Money deducted but access missing" is routed to `payment_failed`; a locked module after payment is confirmed is `course_access`.
- The live Google Sheet was not created from this workspace. Import the `.xlsx` into Google Sheets, then use Share → General access → Anyone with the link → Viewer before submitting the public link.
