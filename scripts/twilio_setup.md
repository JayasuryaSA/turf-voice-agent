# Twilio alternative (not used; a stub for later)

Day 18 uses Exotel's trial number because Twilio's trial locks phone numbers behind an upgrade.
If you ever upgrade, the LiveKit side is the same:

1. Buy a Twilio number and make an Elastic SIP trunk whose **Origination URI** is
   `sip:<LiveKit SIP URL>`.
2. Reuse `uv run python -m app.telephony.livekit_sip` and its dispatch rule (agent `turf-echo`).
3. LiveKit's docs say Twilio Elastic SIP Trunking does not support the username/password login
   on an inbound trunk. The script refuses a blank login, so for Twilio you would restrict the
   trunk by `allowed_addresses` instead. That is a small change to `ensure_sip`, not made today.

See LiveKit's "Inbound calls with Twilio" guide for the exact screens.
