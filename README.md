# Shipment Tracking Alerts: n8n + Supabase + Claude + Telegram

An n8n workflow that watches open air cargo shipments every 30 minutes. It finds the ones that need attention (customs hold, damage, offload, delay, no movement, wrong AWB) and sends the team **one short Telegram message with the next step for each problem**. The same alert is never sent twice. All shipments, airlines and events in this repository are fictional.

## Demo video (1:39)

https://github.com/user-attachments/assets/d90964e1-43fc-493c-a48f-2522ea98bb4d

Every 30 minutes, n8n checks open shipments, rules flag problems,
and Claude writes one Telegram alert.
Automation developed by Teymur Adigozalov. Fake data, AI voice.

## The problem

In a cargo and parts shipping team, someone has to check the airline tracking pages for every open shipment, many times a day. Most checks show "all fine", so people check less often, and real problems are found late: a shipment held by customs for a missing document, a box offloaded from its flight, a package that has not moved since it was received. When this happens, the customer usually finds out first.

## The solution

![Workflow](docs/n8n_workflow_canvas.png)

1. **Every 30 minutes** (or from a "check now" link), n8n reads the open shipments from **Supabase**.
2. For each AWB it asks the **carrier tracking API** for events and the ETA. In this demo, the carrier is a small mock API built in n8n (`Mock_Carrier_API_workflow.json`), because real airline APIs need a contract and keys.
3. **Code rules** compare the events with what we promised the customer:

   | Rule | Severity |
   |---|---|
   | Held by customs (CUS) | critical |
   | Damage or discrepancy (DIS) | critical |
   | Offloaded from the planned flight (OFLD) | warning |
   | New ETA more than 2 h later than the promised delivery | warning |
   | No new event for more than 24 h | warning |
   | The carrier does not know the AWB (typo?) | warning |
   | Delivered (DLV): the shipment is closed and no longer checked | info |

4. The shipment status, last event and ETA are saved in Supabase.
5. Alerts are saved in `tracking_alerts` with a **unique key** (for example customs hold + place). The database ignores an alert it already has, so only **new** alerts continue. If nothing is new, the workflow stops quietly.
6. **Claude** (Haiku) turns the new alerts into one clear Telegram message, most urgent first, with a next step for each. It may use only the facts it is given.
7. **Telegram** sends the message to the team.

Example message from a real run:

```
Shipment tracking: 7 new alerts

🔴 999-48100345 | GYD-LHR | CDA-EXP-2403
Held by customs at LHR on 2026-12-08 22:53 UTC: commercial invoice value missing.
Next step: Send the missing document to the customs broker today and confirm when it is filed.

🔴 999-48100603 | GYD-AMS | CDA-EXP-2406
Discrepancy at AMS on 2026-12-08 10:53 UTC: 1 of 3 pieces damaged (crushed corner), contents not checked yet.
Next step: Ask the handler for the damage report and photos, then inform the customer and the insurer.

🟠 999-48100452 | GYD-FRA | CDA-EXP-2404
Offloaded at GYD on flight CD101 on 2026-12-08 10:53 UTC due to an aircraft weight restriction and rebooked
on CD103. The new ETA of 2026-12-11 10:53 UTC is 28 h later than promised (2026-12-10 06:53 UTC).
Next step: Confirm the new flight with the airline and tell the customer the new delivery time.

🟠 999-48100566 | GYD-CDG | CDA-EXP-2405
No movement for 31 h. Last event: received from shipper at GYD on 2026-12-07 23:53 UTC.
Next step: Call the handler at GYD and ask why the shipment has not moved.

🟠 999-48100710 | GYD-IST | CDA-EXP-2407
The carrier has no tracking data for this AWB.
Next step: Check the AWB number with the booking team; it may be a typo.

🟢 999-48100231 | GYD-DXB | CDA-EXP-2402
Delivered at DXB on 2026-12-09 03:53 UTC, signed by A. Demo.
Next step: No action needed; the shipment is closed.
```

## Design choices

- **Rules decide, AI writes.** Code decides *whether* something is a problem, so the result is predictable and testable. Claude only makes the message easy to read.
- **No alert spam.** Alert keys contain no timestamps, so the next run builds the same key and the database refuses the duplicate. A quiet run sends nothing.
- **Never silent.** If Claude is not available, the message is sent with the plain rule-based text instead. If the carrier API fails for one AWB, the others are still checked, and that AWB is tried again on the next run.
- **Closed means closed.** Delivered shipments are marked closed and are not checked again.
- **Easy to change.** Times and limits (24 h without movement, 2 h delay tolerance) are in the **Config (edit me)** node.

## Try it

1. Run `sql/01_tracking.sql` in the Supabase SQL Editor (creates `tracked_shipments` and `tracking_alerts` with 7 demo shipments).
2. Import both workflows from `n8n/` and publish **Mock Carrier API (demo)**.
3. In **Shipment Tracking Alerts**, connect the Supabase, Anthropic and Telegram credentials and fill in **Config (edit me)** (Supabase URL, Telegram chat ID).
4. Publish it, then open `http://localhost:5678/webhook/tracking-check-now` to run a check at once (or wait for the 30-minute schedule).

Offline test (no n8n, Supabase or Claude needed): `node tests/run_rules.js`.

## Results

| Check | Result |
|---|---|
| Offline rule tests (`tests/run_rules.js`) on 7 demo shipments | **9 / 9 passed** (7 shipments + same keys on the next run + only delivered shipment closed) |
| First live run: alerts found and sent | **7 / 7 correct** (2 critical, 4 warning, 1 info; the on-time shipment gave no alert) |
| Second live run, nothing new happened | **0 alerts, no message** (duplicates blocked by the database) |
| Run time | **8.2 s** with alerts, **1.8 s** when nothing is new |
| Claude cost per message | **~$0.0009** (~1,260 input / 1,600 output tokens, Haiku) |

The workflow runs about 48 times a day. Claude is called only when there is something new, so a quiet day costs almost nothing.

## What I would add next

- Connect a real carrier or a tracking aggregator API instead of the mock.
- Send critical alerts to a separate channel, or call the duty phone at night.
- A daily summary at 09:00 with every open shipment and its status.
- Let the team reply "done" in Telegram to mark an alert as handled.

---

Developed by **Teymur Adigozalov** · [GitHub profile](https://github.com/TimMerlo)
